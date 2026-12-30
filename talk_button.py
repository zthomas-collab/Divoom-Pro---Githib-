"""A button on the Ditoo that starts a conversation.

Nobody documents what the Ditoo's buttons send, so the app learns it: the user presses one twice, and
whatever arrives both times becomes the button. A press can reach the PC over the screen link
(Bluetooth LE notifications) or as a media key (the sound link).
"""
import asyncio
import logging
import time

PROMPTS = {
    "wait": "Hands off the Ditoo for a moment.",
    "first": "Now press the Ditoo button you want to use.",
    "second": "Got it. Press the same button once more.",
}
NOTHING = ("Nothing arrived from that button. Try another one, such as the lever. "
           "Some buttons only work inside the Ditoo.")
DIFFERENT = "Those two presses didn't match. Try again, pressing the same button both times."


def pattern(first, second):
    """What two messages have in common, or None if they are too different to be the same button."""
    if len(first) != len(second):
        return None
    mask = [a == b for a, b in zip(first, second)]  # counters and checksums change between presses
    if sum(mask) < max(3, len(mask) * 0.6):
        return None
    return {"kind": "ble", "bytes": first.hex(), "mask": "".join("1" if m else "0" for m in mask)}


def matches(binding, kind, value):
    if not binding or binding["kind"] != kind:
        return False
    if kind == "media":
        return binding["key"] == value
    known = bytes.fromhex(binding["bytes"])
    return len(known) == len(value) and all(
        m == "0" or a == b for a, b, m in zip(known, value, binding["mask"]))


def valid(binding):
    """Settings come from a file the user can edit; ignore anything malformed."""
    try:
        if binding["kind"] == "media":
            return isinstance(binding["key"], str)
        return binding["kind"] == "ble" and "1" in binding["mask"] \
            and len(bytes.fromhex(binding["bytes"])) == len(binding["mask"])
    except (KeyError, TypeError, ValueError):
        return False


class TalkButton:
    """`pressed` is called on the event loop. `listen_media(on)` switches the media keys on and off."""
    QUIET, BURST, PATIENCE = 2.0, 0.8, 15.0

    def __init__(self, binding, pressed, listen_media):
        self.binding = binding if valid(binding) else None
        self.pressed = pressed
        self.listen_media = listen_media
        self.prompt = ""  # what to do next while learning, or how it ended
        self.learning = False
        self._heard = None
        self._last = 0.0
        if self.binding and self.binding["kind"] == "media":
            listen_media(True)

    def event(self, kind, value):
        """Something arrived from the Ditoo or the media keys."""
        if self.learning:
            self._heard.put_nowait((kind, value))
        elif matches(self.binding, kind, value):
            now = time.monotonic()
            if now - self._last > 0.7:  # one press can arrive by two routes
                self._last = now
                self.pressed()

    async def _press(self, known):
        """Everything one press sends, leaving out what the Ditoo was already sending by itself."""
        events, wait = [], self.PATIENCE
        while True:
            try:
                event = await asyncio.wait_for(self._heard.get(), wait)
            except asyncio.TimeoutError:
                return events
            if not any(event[0] == k and (event[1] == v or (k == "ble" and pattern(event[1], v))) for k, v in known):
                events.append(event)
                wait = self.BURST

    async def learn(self):
        """Returns the new binding, or None with the reason in `prompt`."""
        if self.learning:
            return None
        self._heard, self.learning = asyncio.Queue(), True
        try:
            self.listen_media(True)
            self.prompt = PROMPTS["wait"]
            await asyncio.sleep(self.QUIET)
            chatter = []
            while not self._heard.empty():
                chatter.append(self._heard.get_nowait())
            self.prompt = PROMPTS["first"]
            first = await self._press(chatter)
            if not first:
                self.prompt = NOTHING
                return None
            self.prompt = PROMPTS["second"]
            second = await self._press(chatter)
            found = [pattern(a, b) for ka, a in first for kb, b in second if ka == kb == "ble"]
            # the screen link is preferred, because then the keyboard's media keys keep working
            found += [{"kind": "media", "key": a} for ka, a in first if ka == "media" and (ka, a) in second]
            found = [f for f in found if f]
            if not found:
                self.prompt = DIFFERENT if second else NOTHING
                return None
            self.binding = found[0]
            self.prompt = ""
            return self.binding
        except Exception:
            logging.exception("could not learn the button")
            self.prompt = "Something went wrong. The log has the details."
            return None
        finally:
            self.learning = False
            self._last = time.monotonic()
            self.listen_media(bool(self.binding and self.binding["kind"] == "media"))

    def forget(self):
        self.binding, self.prompt = None, ""
        self.listen_media(False)
