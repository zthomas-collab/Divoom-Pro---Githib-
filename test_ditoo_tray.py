"""Run: .venv\\Scripts\\python test_ditoo_tray.py"""
import ditoo_tray as t

# the header the Ditoo acknowledges: 01, then a 4-byte packet number
assert t.envelope(1, 0x74, b"\x64").hex(" ") == "fe ef aa 55 09 00 01 01 00 00 00 74 64 e3 00"

# one colour: 1 palette entry, 1 bit per pixel
red = t.image_payload([(255, 0, 0)] * 256)
assert red == bytes.fromhex("000a0a04aa2a0000000001ff0000") + bytes(32)

assert len(t.EDGE) == len(set(t.EDGE)) == 60
assert len(t.JARVIS) == 16 and all(len(r) == 16 for r in t.JARVIS)
assert sum(c == (0, 200, 60) for c in t.meter(53)) == 32

report = "Current session: 6% used · resets 12:30pm\nCurrent week (all models): 53% used · day 4 of 7"
assert t.parse_usage(report) == {"session": 6.0, "week": 53.0}
assert t.parse_usage("error") == {}
for pose in t.POSES:
    assert len(t.jarvis(pose)) == 256, pose
    assert all(len(r) == 16 for r in t.POSES[pose].values()), pose
assert t.pose_for("working", 1, 0) == "look_left" and t.pose_for("working", 1, 1) == "look_right"
assert t.pose_for("done", 2, 0) == "happy" and t.pose_for("done", 20, 0) == "idle"
assert t.pose_for("working", 9999, 0) == "idle"

# hooks: added once, other people's hooks kept, fully removable
mine = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}}
on = t.with_hooks(t.with_hooks(mine, '"C:/a/DitooTray.exe"'), '"C:/a/DitooTray.exe"')
assert len(on["hooks"]["Stop"]) == 2 and len(on["hooks"]["UserPromptSubmit"]) == 1
assert t.with_hooks(on, None) == mine
print("ok")
