"""Taskbar app for a Divoom Ditoo Pro: Claude usage meter, buddy or clock over Bluetooth LE,
with a dashboard and push-to-talk Claude Code.

Frame formats follow github.com/alikendir0/divoom-ble-web and github.com/ismkdc/ditoo-clawdmeter (both MIT).
"""
import asyncio
import collections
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

from buddies import Buddies
from talk_button import SUN

DATA = Path(os.environ["LOCALAPPDATA"]) / "DitooTray"  # survives upgrades of the installed app
SETTINGS = DATA / "settings.json"
STATE = DATA / "state.txt"  # written by Claude Code hooks, read by the running app
CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"
# event -> what Claude is doing
HOOKS = {"UserPromptSubmit": "working", "PostToolUse": "working", "Notification": "waiting", "Stop": "done"}
WRITE = "49535343-8841-43f4-a8d4-ecbe34729bb3"
NOTIFY = "49535343-1e4d-4bd9-ba61-23c647249616"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
REFRESH_S = 300
DEFAULTS = {"mode": "meter", "window": "session", "folder": "", "input": "", "output": "",
            "follow_up": False, "buddy": "capybara", "talk_button": SUN}
CLOCK = bytes([0, 1, 0, 1, 0, 0, 0, 255, 255, 255])

LOGO = [
    "....#..#..", ".#..#..#..", "..#.#.#..#", "...####.#.", "########..",
    "..########", ".#.####...", "#..#.#.#..", "..#..#..#.", "..#..#....",
]
# 60 edge pixels, clockwise from top centre
EDGE = ([(x, 0) for x in range(8, 16)] + [(15, y) for y in range(1, 16)]
        + [(x, 15) for x in range(14, -1, -1)] + [(0, y) for y in range(14, 0, -1)]
        + [(x, 0) for x in range(8)])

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


def mood_for(state, age):
    """The buddy's mood from the last Claude Code hook and how long ago it came."""
    if age >= 1800:
        return "sleep"
    if state == "working" and age < 600:  # a stale state means the session was interrupted
        return "busy"
    if state == "waiting" and age < 600:
        return "attention"
    return "celebrate" if state == "done" and age < 8 else "idle"


def voice_mood(assistant, now):
    """The buddy's mood while a voice conversation needs the screen; None when it doesn't."""
    passing, began = assistant.moment
    if passing == "heart" and now - began < 2 or passing == "dizzy" and now - began < 4 and assistant.state == "idle":
        return passing
    return {"opening": "busy", "listening": "listen", "transcribing": "busy", "thinking": "busy",
            "asking": "attention", "speaking": "talk"}.get(assistant.state)


def test_pattern():
    """Four solid quarters: easy to recognise, and it shows every colour channel."""
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)]
    return [colors[(y // 8) * 2 + x // 8] for y in range(16) for x in range(16)]


def explain(error):
    """What went wrong with the Bluetooth link, and what to do about it."""
    text = str(error).lower()
    if any(s in text for s in ("not ready for use", "turned off", "powered off", "no bluetooth adapter", "radio")):
        return "Bluetooth is off on this PC. Turn it on and the Ditoo will reconnect by itself."
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        return "The Ditoo stopped answering. Move it closer, or turn it off and on."
    return "The Bluetooth link dropped. Close the Divoom phone app if it's open; only one app can connect at a time."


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
        self.settings = dict(DEFAULTS)
        try:
            self.settings.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        learned = self.settings.pop("button", None)  # where 1.2.0 and earlier kept it
        if learned:
            self.settings["talk_button"] = learned
        self.status = "Searching for Ditoo"
        self.usage = {}
        self.usage_at = 0.0
        self.number = int(time.time())  # packet numbers must not repeat across restarts
        self.acks = {}
        self.loop = self.icon = None
        self.connected = False
        self.problem = ""
        self.history = collections.deque(maxlen=50)  # (time, text), newest first
        self.pixels = None  # what the panel shows, when it is a picture
        self.reading = None  # the running usage request
        self.test_until = 0.0
        self.test_result = ""
        self.retry = None  # set to reconnect now
        self.assistant = None
        self.window = None  # the dashboard
        self.buddies = Buddies(DATA / "buddies")
        self.button = None  # the Ditoo button that starts a conversation
        self.redraw_at = 0.0
        self.leave_light = False  # the sun key put the Ditoo in light mode; take it out again
        self.asked_at = 0.0  # since when the Ditoo has left our question about its screen unanswered
        self.started = threading.Event()  # the loop is running and the assistant exists

    # ---- Bluetooth (runs in its own thread) ----
    def set_status(self, text):
        self.status = text
        if self.icon:
            self.icon.title = f"Ditoo: {text}"[:120]
            self.icon.update_menu()

    def note(self, text):
        if not self.history or self.history[0][1] != text:
            self.history.appendleft((time.time(), text))

    def on_notify(self, _char, data):
        # reply: 01 LEN 04 33 55 NUMBER(4) ...  is the acknowledgement
        report = re.search(rb"\x04\x46\x55(.{1,7})", bytes(data), re.S)  # mode, 5 unknown bytes, brightness
        if report:
            self.asked_at = 0.0
            if self.button:
                self.button.report(report[1])
        elif self.button and b"\x04\x33\x55" not in bytes(data):
            self.button.event("ble", bytes(data))
        for m in re.finditer(rb"\x04\x33\x55(.{4})", bytes(data), re.S):
            future = self.acks.pop(int.from_bytes(m[1], "little"), None)
            if future and not future.done():
                future.set_result(None)

    async def ask_what_shows(self, client):
        """The answer arrives in on_notify. Not waited for: a Ditoo that never answers must still work."""
        self.asked_at = self.asked_at or time.monotonic()
        self.number = (self.number + 1) & 0xFFFFFFFF
        await client.write_gatt_char(WRITE, envelope(self.number, 0x46, b""), response=False)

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
        now = time.time()
        mood = voice_mood(self.assistant, now) if self.assistant else None
        if time.monotonic() < self.test_until:
            return self.picture(test_pattern(), "Testing the screen")
        if mood:
            return self.picture(self.buddies.frame(self.settings["buddy"], mood, now), f"Voice: {self.assistant.state}")
        if mode == "clock":
            self.pixels = None
            return 0x45, CLOCK, "Clock"
        if mode == "jarvis":
            return self.picture(self.buddies.frame(self.settings["buddy"], mood_for(*read_state()), now), "Buddy")
        if time.monotonic() - self.usage_at >= REFRESH_S and not self.reading:
            self.reading = asyncio.create_task(self.refresh_usage())
        window = self.settings["window"]
        if window not in self.usage:
            return None, b"", "Reading usage" if self.reading else "Connected, usage unavailable"
        label = "5-hour" if window == "session" else "Weekly"
        return self.picture(meter(self.usage[window]), f"{label} {self.usage[window]:.0f}%")

    def picture(self, pixels, label):
        self.pixels = pixels
        return 0x44, image_payload(pixels), label

    async def refresh_usage(self):
        """In the background, because it takes seconds and the buddy must keep moving."""
        try:
            self.usage = await asyncio.to_thread(read_usage)
        except Exception:
            logging.exception("could not read usage")
        finally:
            self.usage_at = time.monotonic()  # also spaces out retries after a failure
            self.reading = None

    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.retry = asyncio.Event()
        try:
            self.assistant = make_assistant(self.settings)
        except Exception:
            logging.exception("voice is unavailable")  # the screen must work without it
        else:
            self.connect_button()
        self.started.set()
        while True:
            self.retry.clear()
            try:
                self.set_status("Searching for Ditoo")
                device = await BleakScanner.find_device_by_filter(
                    lambda d, a: "ditoo" in (a.local_name or d.name or "").lower()
                    and "audio" not in (a.local_name or d.name or "").lower(), timeout=10)
                if device:
                    await self.serve(device)
                else:
                    self.problem = "No Ditoo found nearby. Turn it on and close the Divoom phone app."
                    self.note("Ditoo not found")
            except Exception as e:
                logging.exception("Bluetooth link failed")
                self.problem = explain(e)
                self.note(self.problem.split(".")[0])
            self.acks.clear()
            try:
                await asyncio.wait_for(self.retry.wait(), 5)
            except asyncio.TimeoutError:
                pass

    async def serve(self, device):
        """Keep the screen up to date until the link drops or a reconnect is asked for."""
        async with BleakClient(device, timeout=20) as client:
            await client.start_notify(NOTIFY, self.on_notify)
            self.connected, self.problem, self.asked_at = True, "", 0.0
            self.note("Connected")
            if self.button:
                self.button.we_changed_it()  # whatever it shows now was not a press
            try:
                shown, sent_at = None, 0.0
                while client.is_connected and not self.retry.is_set():
                    # asked just before drawing, or our next picture would hide that the sun key was pressed
                    if self.button and self.button.needs_reports and (self.settings["folder"] or self.button.learning):
                        await self.ask_what_shows(client)
                    cmd, payload, label = await self.screen()
                    if self.leave_light:
                        self.leave_light = False
                        self.button.we_changed_it()
                        await self.send(client, 0x45, CLOCK)
                        shown = None
                    if self.redraw_at and time.monotonic() >= self.redraw_at:
                        shown, self.redraw_at = None, 0.0
                    # resend now and then in case the device's own buttons changed the screen
                    if cmd and ((cmd, payload) != shown or time.monotonic() - sent_at >= REFRESH_S):
                        if self.button and (shown is None or shown[0] != cmd):
                            self.button.we_changed_it()
                        await self.send(client, cmd, payload)
                        shown, sent_at = (cmd, payload), time.monotonic()
                        if label == "Testing the screen":
                            self.test_result = "The Ditoo confirmed the test picture."
                    if label != self.status:
                        self.set_status(label)
                    await asyncio.sleep(0.5)
                if self.retry.is_set():
                    self.note("Reconnecting")
                else:
                    self.problem = explain(ConnectionError())
                    self.note("Connection lost")
            finally:
                self.connected, self.pixels = False, None

    def connect_button(self):
        from media_keys import MediaKeys
        from talk_button import TalkButton

        def restore():
            self.leave_light = True

        def pressed():
            if self.button.binding["kind"] == "state":
                restore()
            # the Ditoo also does whatever the button normally does, which can change its screen
            self.redraw_at = time.monotonic() + 1
            asyncio.ensure_future(self.assistant.tap())
        keys = MediaKeys(lambda key: self.loop.call_soon_threadsafe(self.button.event, "media", key))
        self.button = TalkButton(self.settings["talk_button"], pressed, keys.listen, restore)

    async def learn_button(self):
        if await self.button.learn():
            self.set("talk_button", self.button.binding)
        self.redraw_at = time.monotonic() + 1

    def reconnect(self):
        self.loop.call_soon_threadsafe(self.retry.set)

    def test_screen(self):
        self.test_result = "" if self.connected else "Connect the Ditoo first."
        self.test_until = time.monotonic() + 3

    # ---- tray menu ----
    def choose(self, key, value):
        return lambda *_: self.set(key, value)

    def set(self, key, value):
        self.settings[key] = value
        temp = SETTINGS.with_suffix(".tmp")
        temp.write_text(json.dumps(self.settings), encoding="utf-8")
        temp.replace(SETTINGS)

    def item(self, text, key, value):
        return pystray.MenuItem(text, self.choose(key, value), radio=True,
                                checked=lambda _: self.settings[key] == value)

    def menu(self):
        return pystray.Menu(
            pystray.MenuItem(lambda _: self.status, None, enabled=False),
            pystray.MenuItem("Open dashboard", lambda *_: self.window.show(), default=True),
            pystray.Menu.SEPARATOR,
            self.item("Claude usage meter", "mode", "meter"),
            self.item("Buddy", "mode", "jarvis"),
            self.item("Clock", "mode", "clock"),
            pystray.Menu.SEPARATOR,
            self.item("Meter shows 5-hour", "window", "session"),
            self.item("Meter shows weekly", "window", "week"),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Buddy reacts to Claude Code", toggle_hooks, checked=lambda _: hooks_installed()),
            pystray.MenuItem("Start with Windows", toggle_startup, checked=lambda _: starts_with_windows()),
            pystray.MenuItem("Quit", lambda *_: self.window.quit()),
        )


def make_assistant(settings):
    from assistant import Assistant
    from claude_session import Session
    from voice import Audio, Transcriber, synthesize
    return Assistant(settings, Audio(), Transcriber(DATA / "speech-model"), Session(None), synthesize)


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
            winreg.SetValueEx(key, "DitooTray", 0, winreg.REG_SZ, self_command() + " --background")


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


def self_test():
    """Checks speech and Claude Code without a Ditoo; results go to self-test.json in the data folder."""
    import tempfile
    import traceback
    from claude_session import Session
    from voice import RATE, Transcriber, VoiceError, synthesize
    report = {}

    def hear():
        import numpy
        samples, rate = asyncio.run(synthesize("Run the tests and tell me what failed."))
        steps = numpy.arange(0, len(samples), rate / RATE)
        heard = Transcriber(DATA / "speech-model")
        if not heard.ready:
            heard.download()
        return heard.transcribe(numpy.interp(steps, numpy.arange(len(samples)), samples).astype("float32"))

    async def claude():
        async def no(*_):
            return False
        session = Session(no)
        try:
            return (await session.send(tempfile.gettempdir(), "Reply with the word ready."))[1]
        except VoiceError as e:
            return f"VoiceError: {e}"
        finally:
            await session.close()

    def button():
        from media_keys import MediaKeys
        heard = []
        keys = MediaKeys(heard.append)
        keys.listen(True)
        for flags in (0, 2):  # play/pause down, then up
            ctypes.windll.user32.keybd_event(0xB3, 0, flags, 0)
        time.sleep(1)
        controls = keys._player is not None
        keys.listen(False)
        return {"heard": heard, "controls": controls}

    for name, check in (("speech", hear), ("button", button), ("claude", lambda: asyncio.run(claude()))):
        try:
            report[name] = check()
        except Exception:
            report[name] = traceback.format_exc()
    (DATA / "self-test.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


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
    if args == ["--self-test"]:
        self_test()
        return
    if args == ["--cleanup"]:  # run by the uninstaller
        shutil.rmtree(DATA / "speech-model", ignore_errors=True)
        set_hooks(None)
        if starts_with_windows():
            toggle_startup()
        return
    # A second copy would fight the first for the single Bluetooth link; it opens the first one's window instead.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.restype = ctypes.c_void_p
    show = ctypes.c_void_p(kernel32.CreateEventW(None, False, False, "DitooTrayShow"))
    kernel32.CreateMutexW(None, False, "DitooTray")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        if "--background" not in args:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
            kernel32.SetEvent(show)
        return
    logging.basicConfig(filename=DATA / "ditoo_tray.log", filemode="w", level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")
    from dashboard import Dashboard
    app = App()
    app.window = Dashboard(app)
    app.icon = pystray.Icon("DitooTray", Image.frombytes(
        "RGB", (16, 16), bytes(itertools.chain(*meter(75)))).resize((64, 64), Image.NEAREST),
        "Ditoo", app.menu())
    threading.Thread(target=lambda: asyncio.run(app.run()), daemon=True).start()
    app.started.wait(30)

    def watch():
        while kernel32.WaitForSingleObject(show, -1) == 0:
            app.window.show()
    threading.Thread(target=watch, daemon=True).start()
    app.icon.run_detached()
    app.window.run(hidden="--background" in args)  # needs the main thread; returns on Quit
    app.icon.stop()
    os._exit(0)  # daemon threads may be inside native audio or Bluetooth calls


if __name__ == "__main__":
    main()
