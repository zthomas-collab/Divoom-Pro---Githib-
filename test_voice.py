"""Run: python test_voice.py   (no audio hardware, network or Claude Code needed)"""
import asyncio
import os
import tempfile

import numpy

import assistant as a
import claude_session as c
import voice as v

# ---- what is shown and what is spoken ----
assert v.split_reply("Ran it.\n\n```\n42 passed\n```\nSPOKEN: All 42 tests passed.") == (
    "Ran it.\n\n```\n42 passed\n```", "All 42 tests passed.")
assert v.split_reply("**SPOKEN:** Hi there.") == ("Hi there.", "Hi there.")
assert v.split_reply("## Done\nI changed `a.py`. It works. More detail.")[1] == "Done I changed a.py. It works."
assert v.split_reply("```py\nx=1\n```")[1] == ""
assert v.split_reply("Text\nSPOKEN:") == ("Text", "Text")
assert v.split_reply("The snake_case name stays.")[1] == "The snake_case name stays."

# ---- choosing a device ----
names = ["Realtek Mic", "Headset (DitooPro-audio)"]
assert v.pick(names, "") == names[1] and v.pick(names[:1], "") is None
assert v.pick(names, "Realtek Mic") == "Realtek Mic"
try:
    v.pick(names[:1], names[1])
    raise SystemExit("a missing device was accepted")
except v.VoiceError as e:
    assert names[1] in str(e)

# ---- the approval card shows the whole action ----
long = "echo safe" + " " * 500 + "&& del important"
assert c.describe("Bash", {"command": long}) == ("Run a command", long)
assert "every match" in c.describe("Edit", {"file_path": "a", "old_string": "x", "new_string": "y",
                                           "replace_all": True})[1].lower()
assert "secret" in c.describe("mcp__x__send", {"body": "secret"})[1]

# ---- "allow all edits" covers ordinary project files only ----
with tempfile.TemporaryDirectory() as top:
    project = os.path.join(top, "shop")
    os.makedirs(os.path.join(project, ".git", "hooks"))
    os.makedirs(os.path.join(top, "shop-other"))

    def covered(*path, tool="Edit"):
        return c.routine_edit(project, tool, {"file_path": os.path.join(*path)})
    assert covered(project, "a.py") and covered(project, "new", "b.py", tool="Write") and covered("a.py")
    assert c.routine_edit(project, "NotebookEdit", {"notebook_path": os.path.join(project, "n.ipynb")})
    assert not covered(top, "a.py") and not covered(project, "..", "a.py") and not covered(top, "shop-other", "a.py")
    for hidden in ((".git", "hooks", "pre-commit"), (".claude", "settings.json"), (".env",), ("src", ".vscode", "tasks.json")):
        assert not covered(project, *hidden), hidden
    assert not covered(project, "a.py:stream") and not covered(project) and not c.routine_edit(project, "Edit", {})
    assert not covered(project, "a.py", tool="Bash") and not c.routine_edit("", "Edit", {"file_path": "a.py"})
    try:
        os.symlink(os.path.join(project, ".git"), os.path.join(project, "link"))
    except OSError:
        pass  # Windows allows this to administrators only
    else:
        assert not covered(project, "link", "hooks", "pre-commit")

speech = numpy.full(v.RATE, 0.2, "float32")


class Audio:
    def __init__(self):
        self.samples, self.played, self.broken, self.recording = speech, 0, False, False
        self.delay = 0.01

    async def start_recording(self, _):
        await asyncio.sleep(self.delay)
        self.recording = True

    async def stop_recording(self):
        self.recording = False
        return self.samples

    def so_far(self):
        return self.samples

    async def play(self, *_):
        if self.broken:
            raise v.VoiceError("Speaker isn't connected.")
        self.played += 1

    async def stop_playing(self):
        pass


class Heard:
    ready = True
    warmed = 0

    def warm(self):
        self.warmed += 1

    text = "run the tests"

    def transcribe(self, _):
        return self.text


class Session:
    """Asks to use a tool, then answers."""
    tool = None
    ask = None
    got = None

    def __init__(self):
        self.sent, self.halt = [], asyncio.Event()

    warmed = None

    async def warm(self, folder):
        self.warmed = folder

    async def send(self, folder, text):
        self.sent.append((folder, text))
        if self.tool:
            self.got = await self.ask(self.tool, {"command": "del x"})
        if text == "forever":
            await self.halt.wait()
        return "Full answer", "Short answer"

    async def interrupt(self):
        self.halt.set()

    async def close(self):
        pass


async def synth(_):
    return speech, v.RATE


def make(**settings):
    return a.Assistant({"folder": "/p", "input": "", "output": "", **settings}, Audio(), Heard(), Session(), synth)


async def until(check):
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


async def talk(x):
    await x.press()
    await x.release()


async def main():
    # a whole turn
    x = make()
    await talk(x)
    await x._turn
    assert [m["text"] for m in x.messages] == ["run the tests", "Full answer"]
    assert x.session.sent == [("/p", "run the tests")] and x.audio.played == 1 and x.state == "idle"

    # a key-up that arrives while the microphone is still opening is not lost
    x = make()
    await asyncio.gather(x.press(), x.release())
    await x._turn
    assert not x.audio.recording and x.session.sent

    # nothing said, silence, or no words: nothing is sent, and the reason shows
    for samples, text, reason in ((speech[:100], "x", "short"), (speech * 0, "x", "silence"), (speech, "", "words")):
        x = make()
        x.audio.samples, x.transcriber.text = samples, text
        await talk(x)
        await x._turn
        assert reason in x.error and not x.session.sent and x.state == "idle", x.error

    # not set up yet
    x = make(folder="")
    await talk(x)
    assert "folder" in x.error and not x.audio.recording

    # the speaker vanished: the answer still shows
    x = make()
    x.audio.broken = True
    await talk(x)
    await x._turn
    assert x.messages[-1]["text"] == "Full answer" and "on screen" in x.error and "connected" in x.error

    # approvals: yes, no, a stale click, a value that isn't True, and Stop
    for answer, expected in ((True, True), (False, False), ("yes", False)):
        x = make()
        x.session.tool = "Bash"
        await talk(x)
        await until(lambda: x.approval)
        assert x.state == "asking" and x.approval["detail"] == "del x"
        x.decide(x.approval["id"] + 1, True)
        await asyncio.sleep(0.02)
        assert x.approval, "a click on another question was accepted"
        x.decide(x.approval["id"], answer)
        await x._turn
        assert x.session.got is expected and x.approval is None
    x = make()
    x.session.tool = "Bash"
    await talk(x)
    await until(lambda: x.approval)
    await x.stop()
    assert x.session.got is False and x.state == "idle" and x.messages[-1]["text"] != "Full answer"

    # "allow all edits": later edits pass and are listed; commands and hidden files still ask
    async def asks(tool, name):
        """True if a click was needed; the click says no."""
        asking = asyncio.ensure_future(x.ask(tool, {"file_path": name, "command": "del x"}))
        await until(lambda: asking.done() or x.approval)
        needed = bool(x.approval)
        if needed:
            x.decide(x.approval["id"], False)
        assert await asking is not needed
        return needed
    x = make()
    first = asyncio.ensure_future(x.ask("Edit", {"file_path": "a.py"}))
    waiting = asyncio.ensure_future(x.ask("Edit", {"file_path": "b.py"}))
    await until(lambda: x.approval)
    assert x.approval["edits"] and not x.edits_allowed
    x.decide(x.approval["id"] + 1, True, True)
    assert not x.edits_allowed, "a stale click allowed every edit"
    x.decide(x.approval["id"], True, True)
    assert await first and await waiting and x.edits_allowed
    assert not await asks("Write", "c.py") and "c.py" in x.messages[-1]["text"]
    assert await asks("Bash", "") and await asks("Edit", ".env")
    x.settings["folder"] = "/other"
    assert not x.edits_allowed and await asks("Edit", "a.py"), "it followed the user to another project"
    x.settings["folder"] = "/p"
    x.ask_about_edits()
    assert await asks("Edit", "a.py")
    # a command's card can't switch it on, and a new conversation switches it off
    running = asyncio.ensure_future(x.ask("Bash", {"command": "del x"}))
    await until(lambda: x.approval)
    assert not x.approval["edits"]
    x.decide(x.approval["id"], True, True)
    assert await running and not x.edits_allowed
    x._edits_in = "/p"
    assert x.edits_allowed
    await x.new_conversation()
    assert not x.edits_allowed

    # speaking "yes" cannot approve: the microphone doesn't open while a question waits
    x = make()
    x.session.tool = "Bash"
    await talk(x)
    await until(lambda: x.approval)
    await x.press()
    assert x.approval and not x.audio.recording
    await x.stop()

    # Stop ends a long answer, and the next turn works
    x = make()
    x.transcriber.text = "forever"
    await talk(x)
    await until(lambda: x.session.sent)
    await x.stop()
    assert x.state == "idle" and not x.error
    x.transcriber.text = "again"
    await talk(x)
    await x._turn
    assert x.messages[-1]["text"] == "Full answer"

    # Stop while listening throws the recording away
    x = make()
    await x.press()
    await x.stop()
    assert x.state == "idle" and not x.audio.recording and not x.session.sent

    # the Ditoo's button: starts, waits while someone speaks, and stops by itself afterwards
    x = make()
    x.speech_end = lambda _: 0.9  # spoke until just now
    await x.tap()
    await asyncio.sleep(0.6)
    assert x.state == "listening", "cut off mid-sentence"
    x.audio.samples = numpy.full(3 * v.RATE, 0.2, "float32")  # two seconds of quiet since
    await until(lambda: x.messages)
    await x._turn
    assert x.messages[-1]["text"] == "Full answer"

    # nobody speaks: it gives up; a pause before the first word is fine
    x = make()
    x.speech_end, x.transcriber.text = (lambda _: None), ""
    x.audio.samples = numpy.full(3 * v.RATE, 0.2, "float32")
    await x.tap()
    await asyncio.sleep(0.6)
    assert x.state == "listening"
    x.audio.samples = numpy.full(9 * v.RATE, 0.2, "float32")
    await until(lambda: x.state == "idle")
    assert "words" in x.error and not x.session.sent

    # tapping twice also stops, and the first tap's watcher leaves the next recording alone
    x = make()
    x.speech_end = lambda _: -9.0
    await x.tap()
    await x.tap()
    await x._turn
    await x.press()
    await asyncio.sleep(0.6)
    assert x.state == "listening"
    await x.stop()

    # the button never answers an approval
    x = make()
    x.session.tool = "Bash"
    await talk(x)
    await until(lambda: x.approval)
    await x.tap()
    assert x.approval and not x.audio.recording
    x.decide(x.approval["id"], True)
    await x._turn
    assert x.moment[0] == "heart"

    # not set up: the window comes up to say why
    x = make(folder="")
    shown = []
    x.on_ask = lambda: shown.append(1)
    await x.tap()
    assert shown and "folder" in x.error

    # "listening" only once the microphone really is: words said before that are lost
    x = make()
    x.audio.delay = 0.1
    opening = asyncio.ensure_future(x.press())
    await asyncio.sleep(0.03)
    assert x.state == "opening" and not x.audio.recording
    await opening
    assert x.state == "listening"
    # what the answer needs loads while the user is still talking
    await until(lambda: x.transcriber.warmed and x.session.warmed == "/p")
    await x.stop()

    # Stop while the microphone is opening
    x = make()
    opening = asyncio.ensure_future(x.press())
    await asyncio.sleep(0)
    await x.stop()
    await opening
    assert x.state == "idle" and not x.audio.recording

    # the talk key: a quick tap listens until the speaker stops, however slowly the microphone opens
    x = make()
    x.audio.delay, x.speech_end = 0.6, lambda _: 0.9
    await asyncio.gather(x.key_down(), x.key_up())
    await asyncio.sleep(0.5)
    assert x.state == "listening" and x._hands_free, "a tap was treated as a hold"
    # ...or until a second tap
    await x.key_down()
    await x.key_up()
    await x._turn
    assert x.session.sent

    # holding it ends on release
    x = make()
    await x.key_down()
    await asyncio.sleep(a.TAP + 0.05)
    await x.key_up()
    await x._turn
    assert x.session.sent and not x._hands_free

    # holding it while it already listens by itself: pauses no longer end the request, letting go does
    x = make()
    x.speech_end = lambda _: 0.0
    await x.tap()
    await x.key_down()
    x.audio.samples = numpy.full(3 * v.RATE, 0.2, "float32")
    await asyncio.sleep(0.6)
    assert x.state == "listening", "cut off while the key was held"
    await x.key_up()
    await x._turn
    assert x.session.sent

    # the shortcut works from any window, so a problem brings ours up
    x = make(folder="")
    shown = []
    x.on_ask = lambda: shown.append(1)
    await x.key_down()
    await x.key_up()
    assert shown and x.state == "idle"

    # hands-free problems are also said aloud; with a held key they are only shown
    for hands_free in (True, False):
        x = make()
        x.transcriber.text = ""
        await (x.tap() if hands_free else x.press())
        await x.release()
        await x._turn
        assert "words" in x.error and x.audio.played == hands_free and x.state == "idle"

    # keep listening after an answer, only if asked to, and give up quietly when nobody speaks
    x = make()
    await talk(x)
    await x._turn
    await asyncio.sleep(0.05)
    assert x.state == "idle" and not x.audio.recording
    x = make(follow_up=True)
    x.speech_end = lambda _: None
    await talk(x)
    await until(lambda: x.state == "listening" and x._hands_free)
    x.audio.samples = numpy.full(9 * v.RATE, 0.2, "float32")
    await until(lambda: x.state == "idle")
    await asyncio.sleep(0.05)
    assert not x.error and not x.audio.recording and len(x.session.sent) == 1 and x.audio.played == 1
    # Stop means stop
    x = make(follow_up=True)
    x.transcriber.text = "forever"
    await talk(x)
    await until(lambda: x.session.sent)
    await x.stop()
    await asyncio.sleep(0.05)
    assert x.state == "idle" and not x.audio.recording

    # a microphone that opens but never delivers sound is reported, not listened to
    dead, live = v.Audio(), v.Audio()
    v.FIRST_SOUND = 0.1

    class Stream:
        def close(self, **_):
            pass
    dead._open = lambda *_, **__: Stream()
    try:
        await dead.start_recording("")
        raise SystemExit("a dead microphone was accepted")
    except v.VoiceError as e:
        assert "sound" in str(e) and dead._recording is None

    def opens(*_, callback, **__):
        callback(numpy.full((800, 1), 0.1, "float32"), 800, None, None)
        return Stream()
    live._open = opens
    await live.start_recording("")
    assert len(live.so_far()) == 800

asyncio.run(main())
print("ok")
