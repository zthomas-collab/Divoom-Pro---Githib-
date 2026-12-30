"""Taskbar app for a Divoom Ditoo Pro: Claude usage meter, Jarvis or clock over Bluetooth LE.

Frame formats follow github.com/alikendir0/divoom-ble-web and github.com/ismkdc/ditoo-clawdmeter (both MIT).
"""
import asyncio
import ctypes
import itertools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import winreg
from pathlib import Path

import pystray
from bleak import BleakClient, BleakScanner
from PIL import Image

DATA = Path(os.environ["LOCALAPPDATA"]) / "DitooTray"  # survives upgrades of the installed app
SETTINGS = DATA / "settings.json"
STATE = DATA / "state.txt"  # written by Claude Code hooks, read by the running app
CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"
# event -> Jarvis state
HOOKS = {"UserPromptSubmit": "working", "PostToolUse": "working", "Notification": "waiting", "Stop": "done"}
WRITE = "49535343-8841-43f4-a8d4-ecbe34729bb3"
NOTIFY = "49535343-1e4d-4bd9-ba61-23c647249616"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
REFRESH_S = 300

LOGO = [
    "....#..#..", ".#..#..#..", "..#.#.#..#", "...####.#.", "########..",
    "..########", ".#.####...", "#..#.#.#..", "..#..#..#.", "..#..#....",
]
# 60 edge pixels, clockwise from top centre
EDGE = ([(x, 0) for x in range(8, 16)] + [(15, y) for y in range(1, 16)]
        + [(x, 15) for x in range(14, -1, -1)] + [(0, y) for y in range(14, 0, -1)]
        + [(x, 0) for x in range(8)])
JARVIS = [  # his ASCII portrait: (___) hat, n______n ears, dot eyes, oo nose
    "................",
    ".....b....b.....",
    ".....bbbbbb.....",
    "..bbb......bbb..",
    "..b.bbbbbbbb.b..",
    ".b............b.",
    ".b.bb......bb.b.",
    ".b.bb......bb.b.",
    ".b............b.",
    ".b..bbb..bbb..b.",
    ".b..b.b..b.b..b.",
    ".b..bbb..bbb..b.",
    ".b............b.",
    "..b..........b..",
    "...bbbbbbbbbb...",
    "................",
]
COLORS = {".": (0, 0, 0), "b": (199, 131, 74), "y": (255, 220, 0)}
# rows that differ from JARVIS in each pose
POSES = {
    "idle": {},
    "look_left": {6: ".bbb......bb..b.", 7: ".bbb......bb..b."},
    "look_right": {6: ".b..bb......bbb.", 7: ".b..bb......bbb."},
    "happy": {6: ".b..b......b..b.", 7: ".b.b.b....b.b.b."},
    "alert": {0: "...............y", 1: ".....b....b....y", 3: "..bbb......bbb.y"},
}


def meter(pct):
    px = [(0, 0, 0)] * 256
    for y, row in enumerate(LOGO):
        for x, c in enumerate(row):
            if c == "#":
                px[(y + 3) * 16 + x + 3] = (217, 100, 60)
    lit = round(max(0, min(pct, 100)) * 60 / 100)
    color = (0, 200, 60) if pct < 60 else (255, 160, 0) if pct < 85 else (255, 0, 0)
    for i, (x, y) in enumerate(EDGE):
        px[y * 16 + x] = color if i < lit else (25, 25, 25)
    return px


def jarvis(pose="idle"):
    rows = [POSES[pose].get(n, row) for n, row in enumerate(JARVIS)]
    return [COLORS[c] for row in rows for c in row]


def pose_for(state, age, now):
    """Which pose to show, given the last hook state, its age and the clock."""
    if state == "working" and age < 600:  # a stale state means the session was interrupted
        return ("look_left", "look_right")[int(now) % 2]
    if state == "waiting" and age < 600:
        return ("alert", "idle")[int(now) % 2]
    if state == "done" and age < 8:
        return "happy"
    return "idle"


def read_state():
    try:
        return STATE.read_text(), time.time() - STATE.stat().st_mtime
    except OSError:
        return "", 0.0


def image_payload(pixels):
    """Payload of command 0x44: palette, then palette indices bit-packed LSB-first."""
    palette = {}
    indices = [palette.setdefault(p, len(palette)) for p in pixels]
    bits = max(1, (len(palette) - 1).bit_length())
    packed = sum(i << (n * bits) for n, i in enumerate(indices)).to_bytes((256 * bits + 7) // 8, "little")
    body = b"\x00\x00\x00" + bytes([len(palette) & 255]) + bytes(itertools.chain(*palette)) + packed
    return b"\x00\x0a\x0a\x04\xaa" + (len(body) + 3).to_bytes(2, "little") + body


def envelope(number, cmd, payload):
    body = b"\x01" + number.to_bytes(4, "little") + bytes([cmd]) + payload
    core = (len(body) + 2).to_bytes(2, "little") + body
    return b"\xfe\xef\xaa\x55" + core + (sum(core) & 0xFFFF).to_bytes(2, "little")


def parse_usage(text):
    found = {}
    for key, label in (("session", r"Current session"), ("week", r"Current week \(all models\)")):
        m = re.search(label + r":\s*(\d+(?:\.\d+)?)% used", text)
        if m:
            found[key] = float(m.group(1))
    return found


def read_usage():
    # shortcut: parses the human-readable /usage report; revisit if Claude Code rewords it.
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("claude command not found")
    out = subprocess.run([exe, "-p", "/usage", "--no-session-persistence"], capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=120,
                         cwd=Path.home(), stdin=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW,
                         env={**os.environ, "DITOO_TRAY_QUIET": "1"}).stdout
    found = parse_usage(out)
    if not found:
        raise RuntimeError(f"no usage figures in: {out[:200]!r}")
    return found


class App:
    def __init__(self):
        self.settings = {"mode": "meter", "window": "session"}
        try:
            self.settings.update(json.loads(SETTINGS.read_text()))
        except (OSError, ValueError):
            pass
        self.status = "Searching for Ditoo"
        self.usage = {}
        self.usage_at = 0.0
        self.number = int(time.time())  # packet numbers must not repeat across restarts
        self.acks = {}
        self.loop = self.icon = None

    # ---- Bluetooth (runs in its own thread) ----
    def set_status(self, text):
        self.status = text
        if self.icon:
            self.icon.title = f"Ditoo: {text}"[:120]
            self.icon.update_menu()

    def on_notify(self, _char, data):
        # reply: 01 LEN 04 33 55 NUMBER(4) ...  is the acknowledgement
        for m in re.finditer(rb"\x04\x33\x55(.{4})", bytes(data), re.S):
            future = self.acks.pop(int.from_bytes(m[1], "little"), None)
            if future and not future.done():
                future.set_result(None)

    async def send(self, client, cmd, payload):
        self.number = (self.number + 1) & 0xFFFFFFFF
        future = self.acks[self.number] = self.loop.create_future()
        data = envelope(self.number, cmd, payload)
        size = max(20, min(client.mtu_size - 3, 244))
        for i in range(0, len(data), size):
            await client.write_gatt_char(WRITE, data[i:i + size], response=False)
        await asyncio.wait_for(future, 3)

    async def screen(self):
        """What should be on the panel now: (command, payload, menu label)."""
        mode = self.settings["mode"]
        if mode == "clock":
            return 0x45, bytes([0, 1, 0, 1, 0, 0, 0, 255, 255, 255]), "Clock"
        if mode == "jarvis":
            state, age = read_state()
            return 0x44, image_payload(jarvis(pose_for(state, age, time.time()))), "Jarvis"
        if time.monotonic() - self.usage_at >= REFRESH_S:
            self.usage_at = time.monotonic()  # also spaces out retries after a failure
            try:
                self.usage = await asyncio.to_thread(read_usage)
            except Exception:
                logging.exception("could not read usage")
        window = self.settings["window"]
        if window not in self.usage:
            return None, b"", "Connected, usage unavailable"
        label = "5-hour" if window == "session" else "Weekly"
        return 0x44, image_payload(meter(self.usage[window])), f"{label} {self.usage[window]:.0f}%"

    async def run(self):
        self.loop = asyncio.get_running_loop()
        while True:
            try:
                self.set_status("Searching for Ditoo")
                device = await BleakScanner.find_device_by_filter(
                    lambda d, a: "ditoo" in (a.local_name or d.name or "").lower()
                    and "audio" not in (a.local_name or d.name or "").lower(), timeout=10)
                if device:
                    async with BleakClient(device, timeout=20) as client:
                        await client.start_notify(NOTIFY, self.on_notify)
                        shown, sent_at = None, 0.0
                        while client.is_connected:
                            cmd, payload, label = await self.screen()
                            # resend now and then in case the device's own buttons changed the screen
                            if cmd and ((cmd, payload) != shown or time.monotonic() - sent_at >= REFRESH_S):
                                await self.send(client, cmd, payload)
                                shown, sent_at = (cmd, payload), time.monotonic()
                            if label != self.status:
                                self.set_status(label)
                            await asyncio.sleep(0.5)
            except Exception:
                logging.exception("Bluetooth link failed")
            self.acks.clear()
            await asyncio.sleep(5)

    # ---- tray menu ----
    def choose(self, key, value):
        def action(*_):
            self.settings[key] = value
            SETTINGS.write_text(json.dumps(self.settings))
        return action

    def item(self, text, key, value):
        return pystray.MenuItem(text, self.choose(key, value), radio=True,
                                checked=lambda _: self.settings[key] == value)

    def menu(self):
        return pystray.Menu(
            pystray.MenuItem(lambda _: self.status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            self.item("Claude usage meter", "mode", "meter"),
            self.item("Jarvis", "mode", "jarvis"),
            self.item("Clock", "mode", "clock"),
            pystray.Menu.SEPARATOR,
            self.item("Meter shows 5-hour", "window", "session"),
            self.item("Meter shows weekly", "window", "week"),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Jarvis reacts to Claude Code", toggle_hooks, checked=lambda _: hooks_installed()),
            pystray.MenuItem("Start with Windows", toggle_startup, checked=lambda _: starts_with_windows()),
            pystray.MenuItem("Quit", lambda icon, _: icon.stop()),
        )


def starts_with_windows():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, "DitooTray")
        return True
    except FileNotFoundError:
        return False


def self_command():
    """How to launch this app again, packaged or from source (forward slashes suit Git Bash)."""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).as_posix()}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw.as_posix()}" "{Path(__file__).resolve().as_posix()}"'


def toggle_startup(*_):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_ALL_ACCESS) as key:
        if starts_with_windows():
            winreg.DeleteValue(key, "DitooTray")
        else:
            winreg.SetValueEx(key, "DitooTray", 0, winreg.REG_SZ, self_command())


def with_hooks(settings, command):
    """Return settings with our hooks replaced by ones running `command` (None removes them)."""
    hooks = dict(settings.get("hooks", {}))
    for event, state in HOOKS.items():
        groups = []
        for group in hooks.get(event, []):
            kept = [h for h in group.get("hooks", []) if not re.search(r"(?i)ditoo_?tray", h.get("command", ""))]
            if kept:
                groups.append({**group, "hooks": kept})
        if command:
            groups.append({"hooks": [{"type": "command", "command": f"{command} --state {state}", "async": True}]})
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    result = {**settings, "hooks": hooks}
    if not hooks:
        del result["hooks"]
    return result


def set_hooks(command):
    # An unreadable settings file raises here, so it is never overwritten.
    text = CLAUDE_SETTINGS.read_text(encoding="utf-8-sig") if CLAUDE_SETTINGS.exists() else "{}"
    updated = with_hooks(json.loads(text), command)
    CLAUDE_SETTINGS.parent.mkdir(exist_ok=True)
    if CLAUDE_SETTINGS.exists():
        shutil.copy2(CLAUDE_SETTINGS, CLAUDE_SETTINGS.with_name("settings.json.ditoo-backup"))
    temp = CLAUDE_SETTINGS.with_name("settings.json.tmp")
    temp.write_text(json.dumps(updated, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(CLAUDE_SETTINGS)


def hooks_installed():
    try:
        return "--state done" in CLAUDE_SETTINGS.read_text(encoding="utf-8-sig")
    except OSError:
        return False


def toggle_hooks(*_):
    try:
        set_hooks(None if hooks_installed() else self_command())
    except (OSError, ValueError):
        logging.exception("could not update Claude Code settings")


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    args = sys.argv[1:]
    if args[:1] == ["--state"]:  # called by a Claude Code hook: record and leave
        if not os.environ.get("DITOO_TRAY_QUIET"):
            STATE.write_text(args[1])
        return
    if args == ["--install-hooks"]:
        set_hooks(self_command())
        return
    if args == ["--cleanup"]:  # run by the uninstaller
        set_hooks(None)
        if starts_with_windows():
            toggle_startup()
        return
    # A second copy would fight the first for the single Bluetooth link.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "DitooTray")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return
    logging.basicConfig(filename=DATA / "ditoo_tray.log", filemode="w", level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")
    app = App()
    app.icon = pystray.Icon("DitooTray", Image.frombytes(
        "RGB", (16, 16), bytes(itertools.chain(*meter(75)))).resize((64, 64), Image.NEAREST),
        "Ditoo", app.menu())
    threading.Thread(target=lambda: asyncio.run(app.run()), daemon=True).start()
    app.icon.run()


if __name__ == "__main__":
    main()
