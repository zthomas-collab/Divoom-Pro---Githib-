"""Run: python test_buddies.py   (buddies, character packs, and learning the Ditoo's button)"""
import asyncio
import json
import tempfile
from pathlib import Path

from PIL import Image

import buddies as b
import talk_button as k

# ---- every drawing is complete, and every mood can be told apart from idle ----
for key, (name, _, _, _, art) in b.BUILT_IN.items():
    rows = art.split()
    assert len(rows) == 16 and all(len(r) == 8 for r in rows), key
    for mood in b.MOODS:
        frames = [b._draw(key, mood, n) for n in range(8)]
        assert all(len(f) == 256 for f in frames), (key, mood)
        assert mood == "idle" or frames[1] != b._draw(key, "idle", 1), (key, mood)

# ---- character packs ----
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    pack = tmp / "bufo"
    pack.mkdir()

    def gif(name, *colors):
        frames = [Image.new("RGB", (96, 100), c) for c in colors]
        frames[0].save(pack / name, save_all=True, append_images=frames[1:], duration=500)

    def manifest(**states):
        (pack / "manifest.json").write_text(json.dumps({"name": "Bufo", "states": states}))

    gif("idle_0.gif", (0, 200, 0), (0, 0, 200))
    gif("busy.gif", (200, 0, 0))
    manifest(idle=["idle_0.gif"], busy="busy.gif")
    own = b.Buddies(tmp / "app")
    key = own.add(pack)
    assert own.has(key) and own.gallery()[-1]["name"] == "Bufo" and own.gallery()[-1]["own"]
    middle = 8 * 16 + 8
    assert own.frame(key, "idle", 0.1)[middle][1] > 150 and own.frame(key, "idle", 0.6)[middle][2] > 150
    assert own.frame(key, "busy", 0)[middle][0] > 150
    assert own.frame(key, "listen", 0.1) == own.frame(key, "idle", 0.1)  # nothing for it: falls back
    assert b.Buddies(tmp / "app").has(key), "lost after a restart"
    own.add(pack)  # adding again replaces it
    assert len(own.gallery()) == len(b.BUILT_IN) + 1

    # packs come from strangers
    for states, reason in (({"idle": "../../secret.gif"}, "plain GIF"), ({"idle": "C:\\x.gif"}, "plain GIF"),
                           ({"busy": "busy.gif"}, "idle"), ({"idle": "gone.gif"}, "missing")):
        manifest(**states)
        try:
            own.add(pack)
            raise SystemExit(f"accepted {states}")
        except b.PackError as e:
            assert reason in str(e), e
    assert b.Buddies(tmp / "app").has(key), "a bad pack damaged the good one"
    (pack / "manifest.json").write_text("[]")
    try:
        own.add(pack)
        raise SystemExit("accepted a list")
    except b.PackError:
        pass
    own.remove(key)
    assert not own.has(key) and not (tmp / "app" / key).exists()
    assert own.frame(key, "idle", 0) == own.frame("capybara", "idle", 0)

# ---- learning a button ----
k.TalkButton.QUIET, k.TalkButton.BURST, k.TalkButton.PATIENCE = 0.05, 0.05, 0.3


async def learn(first, second, chatter=()):
    media, taps = [], []
    x = k.TalkButton(None, lambda: taps.append(1), media.append)
    task = asyncio.ensure_future(x.learn())
    await asyncio.sleep(0.02)
    for e in chatter:
        x.event(*e)
    for phase, events in (("first", first), ("second", second)):
        while x.prompt != k.PROMPTS[phase]:
            await asyncio.sleep(0.01)
            if task.done():
                return x, taps, media
        for e in (*chatter, *events):
            x.event(*e)
    await task
    return x, taps, media


async def main():
    press = [("ble", bytes([1, 6, 0, 4, 0x20, 0x55, n, 9, 2])) for n in (1, 2, 3)]
    battery = [("ble", bytes([1, 7, 0, 4, 0x76, 0x55, 80, 0, 0, 2]))]

    # a counter that changes on each press is ignored; the Ditoo's own chatter is not mistaken for a press
    x, taps, media = await learn([press[0]], [press[1]], battery)
    assert x.binding["kind"] == "ble" and x.prompt == "" and media[-1] is False
    x._last = 0
    x.event(*press[2])
    assert taps == [1]
    x.event(*press[2])  # the same press arriving twice
    x._last = 0
    x.event(*battery[0])
    x.event("media", "playpause")
    assert taps == [1]
    assert k.valid(json.loads(json.dumps(x.binding)))

    # a media key; with both routes available the Ditoo's own message wins
    x, taps, media = await learn([("media", "playpause")], [("media", "playpause")])
    assert x.binding == {"kind": "media", "key": "playpause"} and media[-1] is True
    x._last = 0
    x.event("media", "next")
    assert not taps
    x.event("media", "playpause")
    assert taps == [1]
    x.use(None)
    assert media[-1] is False
    x, *_ = await learn([("media", "playpause"), press[0]], [("media", "playpause"), press[1]])
    assert x.binding["kind"] == "ble"

    # nothing arrives, only chatter arrives, or two different buttons
    x, *_ = await learn([], [])
    assert x.binding is None and x.prompt == k.NOTHING
    x, *_ = await learn([], [], battery)
    assert x.binding is None and x.prompt == k.NOTHING
    x, *_ = await learn([("media", "next")], [("media", "previous")])
    assert x.binding is None and x.prompt == k.DIFFERENT

    for bad in ("x", {}, {"kind": "ble", "bytes": "zz", "mask": "1"}, {"kind": "ble", "bytes": "01", "mask": "0"}, 5):
        assert k.TalkButton(bad, None, lambda _: None).binding is None

async def reports():
    clock, light = bytes([0, 0, 0, 0x4A, 0, 0x7F, 80]), bytes([1, 0, 0, 0x4A, 0, 0x7F, 80])
    taps = []
    x = k.TalkButton(k.SUN, lambda: taps.append(1), lambda _: None)
    assert x.needs_reports and k.valid(json.loads(json.dumps(k.SUN)))
    x.report(light)  # already showing the light when we connected
    x.report(light)
    x.report(clock)
    x.report(clock[:6] + b"\x32")  # someone dimmed it
    assert not taps
    x.report(light)
    assert taps == [1]
    x.we_changed_it()
    x._last = 0
    x.report(light)
    x.report(clock)
    x.report(light)
    assert taps == [1], "our own change counted as a press"
    x._ignore_until = 0
    x.report(clock)
    x.report(light)
    assert taps == [1, 1]
    x.use(None)
    assert not x.needs_reports

    # learning a key that only shows up in the report
    restored = []
    x = k.TalkButton(None, lambda: None, lambda _: None, lambda: (restored.append(1), x.report(clock)))
    task = asyncio.ensure_future(x.learn())
    x.report(clock)
    for phase in ("first", "second"):
        while x.prompt != k.PROMPTS[phase]:
            await asyncio.sleep(0.01)
        x.report(light)
    await task
    assert x.binding == k.SUN and len(restored) == 2, (x.binding, x.prompt)

asyncio.run(main())
asyncio.run(reports())
print("ok")
