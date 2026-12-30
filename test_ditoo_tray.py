"""Run: .venv\\Scripts\\python test_ditoo_tray.py"""
import asyncio
import time
from types import SimpleNamespace

import ditoo_tray as t

# the header the Ditoo acknowledges: 01, then a 4-byte packet number
assert t.envelope(1, 0x74, b"\x64").hex(" ") == "fe ef aa 55 09 00 01 01 00 00 00 74 64 e3 00"

# one colour: 1 palette entry, 1 bit per pixel
red = t.image_payload([(255, 0, 0)] * 256)
assert red == bytes.fromhex("000a0a04aa2a0000000001ff0000") + bytes(32)

assert len(t.EDGE) == len(set(t.EDGE)) == 60
assert sum(c == (0, 200, 60) for c in t.meter(53)) == 32

report = "Current session: 6% used · resets 12:30pm\nCurrent week (all models): 53% used · day 4 of 7"
assert t.parse_usage(report) == {"session": 6.0, "week": 53.0}
assert t.parse_usage("error") == {}
assert [t.mood_for(*x) for x in (("working", 1), ("waiting", 1), ("done", 2), ("done", 20), ("working", 700), ("done", 9999),
                                 ("", 0.0))] == ["busy", "attention", "celebrate", "idle", "idle", "sleep", "idle"]

# hooks: added once, other people's hooks kept, fully removable
mine = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}}
on = t.with_hooks(t.with_hooks(mine, '"C:/a/DitooTray.exe"'), '"C:/a/DitooTray.exe"')
assert len(on["hooks"]["Stop"]) == 2 and len(on["hooks"]["UserPromptSubmit"]) == 1
assert t.with_hooks(on, None) == mine

# the conversation's mood wins over the chosen screen, and only while it needs it
def talking(state, moment=("", 0.0)):
    return SimpleNamespace(state=state, moment=moment)


assert t.voice_mood(talking("idle"), 100) is None and t.voice_mood(talking("listening"), 100) == "listen"
assert t.voice_mood(talking("idle", ("dizzy", 99)), 100) == "dizzy" and t.voice_mood(talking("idle", ("dizzy", 9)), 100) is None
assert t.voice_mood(talking("opening"), 100) == "busy"  # blue sides must mean "speak now"
assert t.voice_mood(talking("listening", ("dizzy", 99)), 100) == "listen"
assert len(t.test_pattern()) == 256 and len(set(t.test_pattern())) == 4
assert "Bluetooth is off" in t.explain(OSError("The device is not ready for use"))
assert "stopped answering" in t.explain(asyncio.TimeoutError())


async def screens():
    app = t.App()
    app.settings = dict(t.DEFAULTS, mode="clock")
    assert (await app.screen())[2] == "Clock" and app.pixels is None
    app.assistant = talking("listening")
    assert (await app.screen())[2] == "Voice: listening" and app.pixels != t.meter(0)
    app.test_screen()
    assert app.test_result == "Connect the Ditoo first."
    assert (await app.screen())[2] == "Testing the screen"

    # reading usage takes seconds: the screen must not wait for it
    app = t.App()
    app.settings = dict(t.DEFAULTS)
    t.read_usage = lambda: time.sleep(0.3) or {"session": 42.0}
    before = time.monotonic()
    app.usage_at = -t.REFRESH_S
    assert (await app.screen())[2] == "Reading usage" and time.monotonic() - before < 0.2
    await app.reading
    assert (await app.screen())[2] == "5-hour 42%"

    # messages from the Ditoo reach the button, except its replies to our own pictures
    got = []
    app.button = SimpleNamespace(event=lambda *e: got.append(e), report=lambda r: got.append(r))
    app.on_notify(None, bytearray(b"\x01\x08\x00\x04\x33\x55\x01\x00\x00\x00"))
    app.on_notify(None, bytearray(b"\x01\x05\x00\x99"))
    assert got == [("ble", b"\x01\x05\x00\x99")]
    app.on_notify(None, bytearray(b"\x01\x1a\x00\x04\x46\x55\x01\x00\x00\x4a\x00\x7f\x50\x7f\x01"))
    assert got[-1] == b"\x01\x00\x00\x4a\x00\x7f\x50"


class Ditoo:
    """A pretend Ditoo Pro: the sun key switches it to its light and tells nobody."""
    def __init__(self, answers):
        self.answers, self.mode, self.mtu_size, self.is_connected, self.commands = answers, 0, 247, True, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def start_notify(self, _, heard):
        self.heard = heard

    async def write_gatt_char(self, _, data, response):
        if data[:4] != b"\xfe\xef\xaa\x55":
            self.rest -= len(data)  # the rest of a long message
            if self.rest <= 0:
                self.reply(self.number)
            return
        self.number, cmd = data[7:11], data[11]
        self.commands.append(cmd)
        self.rest = int.from_bytes(data[4:6], "little") + 6 - len(data)
        if cmd == 0x46:
            if self.answers:
                self.later(b"\x01\x1a\x00\x04\x46\x55" + bytes([self.mode, 0, 0, 0x4A, 0, 0x7F, 80, 0x7F]))
            return
        if cmd == 0x45:
            self.mode = data[12]
        if self.rest <= 0:
            self.reply(self.number)

    def reply(self, number):
        self.later(b"\x01\x0b\x00\x04\x33\x55" + number)

    def later(self, data):
        asyncio.get_running_loop().call_later(0.02, self.heard, None, bytearray(data))


async def sun_key(answers):
    """The real link code against the pretend Ditoo, with an animated buddy redrawing all the time."""
    ditoo = Ditoo(answers)
    app = t.App()
    app.set = lambda *_: None
    app.settings.update(mode="jarvis", folder="x", talk_button=t.SUN)
    app.loop, app.retry, taps = asyncio.get_running_loop(), asyncio.Event(), []

    async def tap():
        taps.append(1)
    app.assistant = SimpleNamespace(state="idle", moment=("", 0.0), tap=tap)
    app.connect_button()
    link = asyncio.ensure_future(app.serve(ditoo))
    await asyncio.sleep(2.2)
    assert not taps and app.connected, "pressed by itself"
    for presses in (1, 2):
        ditoo.mode = 1
        await asyncio.sleep(2.2)
        assert len(taps) == (presses if answers else 0), taps
        assert not answers or ditoo.mode == 0, "left in light mode"
    assert not link.done(), "a Ditoo that never answers must keep working"
    assert bool(app.asked_at) != answers
    app.settings["folder"], ditoo.commands = "", []  # voice not set up: leave the key alone
    await asyncio.sleep(1.1)
    assert 0x46 not in ditoo.commands
    app.retry.set()
    await link

asyncio.run(screens())


async def both():
    t.BleakClient = lambda device, **_: device
    await asyncio.gather(sun_key(True), sun_key(False))

asyncio.run(both())
print("ok")
