"""The buddies: 16x16 characters with the seven moods of Claude's Hardware Buddy, plus listen and talk.

Built-in ones are drawn here. Others can be added from a character pack folder, the same format
github.com/anthropics/claude-desktop-buddy uses: manifest.json plus one or more GIFs per mood.
"""
import json
import re
import shutil
from pathlib import Path

MOODS = ("sleep", "idle", "busy", "attention", "celebrate", "dizzy", "heart", "listen", "talk")
PALETTE = {
    "b": (199, 131, 74), "o": (240, 130, 30), "w": (235, 235, 235), "p": (255, 120, 160), "y": (255, 205, 0),
    "k": (10, 26, 34), "n": (130, 78, 36), "t": (225, 180, 120), "d": (40, 95, 190), "g": (185, 175, 255),
    "s": (150, 165, 175), "c": (0, 220, 255), "r": (230, 30, 30), "e": (30, 175, 70), "l": (190, 235, 120),
    "u": (160, 70, 220), "a": (255, 150, 185), "m": (225, 30, 120),
}
DARK, RED, YELLOW, BLUE = (0, 0, 0), (230, 0, 40), (255, 220, 0), (0, 150, 255)

# name, eye position (top left pixel of the left eye), mouth row, eye colour, left half of the drawing
# (the right half mirrors it)
BUILT_IN = {
    "capybara": ("Jarvis", (3, 6), 12, PALETTE["b"], """
        ........ .....b.. .....bbb ..bbb... ..b.bbbb .b...... .b...... .b......
        .b...... .b..bbb. .b..b.b. .b..bbb. .b...... ..b..... ...bbbbb ........"""),
    "cat": ("Cat", (4, 6), 10, DARK, """
        ........ ..o..... ..oo.... ..opo... ..oooooo .ooooooo .ooooooo .ooooooo
        .ooooooo .oooowwp .ooowwww ..oowwww ..oooooo ...ooooo ........ ........"""),
    "duck": ("Duck", (4, 5), 9, DARK, """
        ........ .......y .....yyy ....yyyy ...yyyyy ...yyyyy ...yyyyy ...yyyyy
        ...yyooo ...yyooo ....yyyy ..yyyyyy .yyyyyyy .yyyyyyy ..yyyyyy ........"""),
    "owl": ("Owl", (4, 6), 9, DARK, """
        ........ ..n..... ..nn.... ..nnnnnn ..nnnnnn ..ntttnn ..ntttnn ..ntttnn
        ..ntttno ..nnnnno .nnntttt .nnnttnt .nnntttt ..nntntt ...nnnnn ........"""),
    "penguin": ("Penguin", (5, 6), 9, DARK, """
        ........ .....ddd ....dddd ...ddddd ...ddwdd ...dwwww ...dwwww ...dwwww
        ...ddwoo ..dddwwo .dddwwww .dddwwww .d.dwwww ...ddwww ....oo.. ........"""),
    "rabbit": ("Rabbit", (4, 7), 10, DARK, """
        ....w... ...wpw.. ...wpw.. ...wpw.. ...wpw.. ...wwwww ..wwwwww ..wwwwww
        ..wwwwww ..wwwwwp ..wpwwww ..wwwwww ...wwwww ....wwww ........ ........"""),
    "ghost": ("Ghost", (4, 5), 9, DARK, """
        ........ .....ggg ...ggggg ..gggggg ..gggggg ..gggggg ..gggggg ..gggggg
        ..gggggg ..gggggg ..gggggg ..gggggg ..gggggg ..gg.ggg ..g...gg ........"""),
    "robot": ("Robot", (5, 5), 8, PALETTE["c"], """
        .......r .......s .......s ..ssssss ..skkkkk .sskkkkk .sskkkkk ..skkkkk
        ..skkkkk ..skkkkk ..ssssss .......s ....ssss ....sscc ....ssss ........"""),
    "dragon": ("Dragon", (4, 6), 11, DARK, """
        ..y..... ..yy.... ...ee..e ...eeeee ..eeeeee ..eeeeee ..eeeeee ..eeeeee
        .eeeeeee .eeeelll .eeellkl .eeellll ..eellll ...eeeee ........ ........"""),
    "octopus": ("Octopus", (4, 6), 9, DARK, """
        ........ ........ .....uuu ...uuuuu ..uuuuuu ..uuuuuu ..uuuuuu ..uuuuuu
        ..uuuuuu ..uuuuuu ...uuuuu .uuuuuuu u.uu.uu. u.u..u.. .uu.uu.. ........"""),
    "axolotl": ("Axolotl", (3, 6), 9, DARK, """
        ........ ........ m....... .m..aaaa m.maaaaa .maaaaaa mmaaaaaa ..aaaaaa
        mmaaaaaa ..aaaaaa ...aaaaa ....aaaa ...aaaaa ...a.aaa ........ ........"""),
    "mushroom": ("Mushroom", (4, 9), 12, DARK, """
        ........ .....rrr ...rrrrw ..rwwrrw .rrwwrrr .rrrrrrr .rrrrrww .wwrrrrr
        ...ttttt ...ttttt ...ttttt ...ttttt ...ttttt ....tttt ........ ........"""),
}
BANG = [(15, 0), (15, 1), (15, 3)]
HEART = [(12, 0), (14, 0), (12, 1), (13, 1), (14, 1), (13, 2)]
SNORE = [[(13, 0), (14, 0), (14, 1), (13, 2), (14, 2)], []]
CONFETTI = [[(1, 1), (13, 0), (0, 6), (15, 8)], [(2, 0), (14, 2), (15, 5), (0, 9)]]


def _draw(key, mood, beat):
    _, (ex, ey), mouth, eye, art = BUILT_IN[key]
    px = {(x, y): PALETTE.get(c, DARK) for y, half in enumerate(art.split())
          for x, c in enumerate(half + half[::-1])}
    one = beat % 2
    left = {(ex, ey), (ex + 1, ey), (ex, ey + 1), (ex + 1, ey + 1)}
    shift = 0
    if mood == "sleep" or (mood == "idle" and beat % 8 == 7):  # asleep, or a blink
        left = {(ex, ey + 1), (ex + 1, ey + 1)}
    elif mood == "busy":
        shift = 1 if one else -1
    elif mood in ("celebrate", "heart"):
        left = {(ex - 1, ey + 1), (ex, ey), (ex + 1, ey + 1)}
    elif mood == "dizzy":
        left = {(ex, ey), (ex + 1, ey + 1)} if one else {(ex + 1, ey), (ex, ey + 1)}
    for x, y in left:
        px[x + shift, y] = px[15 - x + shift, y] = eye
    if mood == "talk" and one:
        for spot in ((7, mouth), (8, mouth), (7, mouth + 1), (8, mouth + 1)):
            px[spot] = RED
    if mood == "celebrate" and one and not any(any(px[x, 0]) for x in range(16)):  # a hop
        px = {(x, y): px.get((x, y + 1), DARK) for y in range(16) for x in range(16)}
    marks = {"attention": (BANG if one else [], YELLOW), "heart": (HEART, RED), "sleep": (SNORE[one], BLUE),
             "celebrate": (CONFETTI[one], YELLOW),
             "listen": ([(x, y) for x in (0, 15) for y in ((6, 7, 8, 9) if one else (7, 8))], BLUE)}
    spots, color = marks.get(mood, ([], None))
    for spot in spots:
        px[spot] = color
    return [px[x, y] for y in range(16) for x in range(16)]


# ---- character packs ----
class PackError(Exception):
    """A problem with a character pack, worded for the person adding it."""


# what to show when a pack has no picture for a mood
INSTEAD = {"listen": ("attention",), "talk": ("celebrate",), "heart": ("celebrate",), "celebrate": ("heart",)}
MAX_FRAMES = 40


def _frames(path):
    """A GIF's frames as (seconds, 16x16 RGB image)."""
    from PIL import Image, ImageSequence
    found = []
    with Image.open(path) as gif:
        if max(gif.size) > 1024:
            raise PackError(f"{path.name} is too large. Use GIFs up to 1024 pixels wide.")
        for frame in ImageSequence.Iterator(gif):
            seconds = frame.info.get("duration", 100) / 1000
            image = frame.convert("RGBA")
            side = max(image.size)
            square = Image.new("RGBA", (side, side), (0, 0, 0, 255))
            square.alpha_composite(image, ((side - image.width) // 2, side - image.height))
            found.append((max(seconds, 0.02), square.convert("RGB").resize((16, 16), Image.BOX)))
            if len(found) == MAX_FRAMES:
                break
    return found


def _pixels(image):
    data = image.tobytes()
    return [tuple(data[n:n + 3]) for n in range(0, len(data), 3)]


class Buddies:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._packs = {}  # key -> (name, {mood: [(seconds, pixels)]})
        for pack in sorted(self.folder.glob("*/manifest.json")) if self.folder.is_dir() else []:
            try:
                self._packs[pack.parent.name] = self._load(pack.parent)
            except (PackError, OSError, ValueError):
                continue  # a damaged pack must not stop the app

    @staticmethod
    def _files(folder):
        """(name, {mood: [paths]}) from a manifest; only plain file names inside the folder are accepted."""
        try:
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
            states = dict(manifest["states"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise PackError("That folder isn't a character pack: it needs a manifest.json that lists states.") from e
        files = {}
        for mood in MOODS:
            listed = states.get(mood) or []
            for name in [listed] if isinstance(listed, str) else listed:
                if not isinstance(name, str) or not re.fullmatch(r"[\w\- ]+\.gif", name, re.I):
                    raise PackError(f"The pack lists a file that isn't a plain GIF name: {str(name)[:60]}")
                files.setdefault(mood, []).append(folder / name)
        if "idle" not in files:
            raise PackError("The pack needs at least an idle GIF.")
        return str(manifest.get("name") or folder.name)[:24], files

    def _load(self, folder):
        name, files = self._files(folder)
        moods = {}
        for mood, paths in files.items():
            for path in paths:
                try:
                    moods.setdefault(mood, []).extend((s, _pixels(i)) for s, i in _frames(path))
                except (OSError, ValueError, SyntaxError) as e:
                    raise PackError(f"{path.name} is missing or isn't a readable GIF.") from e
        return name, moods

    def add(self, source):
        """Copy a pack in and return its key."""
        source = Path(source)
        name, files = self._files(source)
        loaded = self._load(source)  # check everything before copying anything
        key = "pack-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "buddy")
        target = self.folder / key
        if source.resolve() != target.resolve():
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True)
            for path in [source / "manifest.json", *{p for paths in files.values() for p in paths}]:
                shutil.copyfile(path, target / path.name)
        self._packs[key] = loaded
        return key

    def remove(self, key):
        if self._packs.pop(key, None):
            shutil.rmtree(self.folder / key, ignore_errors=True)

    def has(self, key):
        return key in BUILT_IN or key in self._packs

    def gallery(self):
        return [{"id": k, "name": v[0], "own": False, "pixels": self.frame(k, "idle", 0)} for k, v in BUILT_IN.items()] \
            + [{"id": k, "name": v[0], "own": True, "pixels": self.frame(k, "idle", 0)} for k, v in self._packs.items()]

    def frame(self, key, mood, now):
        """256 RGB pixels. The screen shows about two frames a second."""
        if key not in self._packs:
            return _draw(key if key in BUILT_IN else "capybara", mood, int(now * 2))
        moods = self._packs[key][1]
        frames = next(moods[m] for m in (mood, *INSTEAD.get(mood, ()), "idle") if m in moods)
        at = now % sum(s for s, _ in frames)
        for seconds, pixels in frames:
            at -= seconds
            if at < 0:
                break
        return pixels
