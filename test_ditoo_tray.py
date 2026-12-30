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
    app.button = SimpleNamespace(event=lambda *e: got.append(e))
    app.on_notify(None, bytearray(b"\x01\x08\x00\x04\x33\x55\x01\x00\x00\x00"))
    app.on_notify(None, bytearray(b"\x01\x05\x00\x99"))
    assert got == [("ble", b"\x01\x05\x00\x99")]

asyncio.run(screens())
print("ok")
