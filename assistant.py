"""Voice conversation: record, transcribe, ask Claude, speak the answer."""
import asyncio
import itertools
import logging
import time

from claude_session import aloud, describe, routine_edit
from voice import MAX_SECONDS, RATE, VoiceError, speech_end

PAUSE = 1.6  # seconds of silence that end a hands-free request
PATIENCE = 8  # seconds to wait for the first word
TAP = 0.4  # seconds; a shorter press of the talk key is a tap, a longer one is held


class Assistant:
    """Everything here runs on one asyncio loop. `settings` holds folder, input, output and follow_up."""

    def __init__(self, settings, audio, transcriber, session, synthesize):
        self.settings = settings
        self.audio = audio
        self.transcriber = transcriber
        self.session = session  # its `ask` is wired to ours
        self.session.ask = self.ask
        self.synthesize = synthesize
        self.speech_end = speech_end
        self.state = "idle"  # idle, opening, listening, transcribing, thinking, asking, speaking
        self.messages = []
        self.approval = None
        self.on_ask = lambda: None  # brings the dashboard up when a question needs a click
        self.error = ""
        self._answer = None
        self._ids = itertools.count(1)
        self._keys = asyncio.Lock()  # a release must wait for its own press to finish
        self._asking = asyncio.Lock()  # one question at a time
        self._turn = self._limit = None
        self._stopped = False
        self._hands_free = None  # the task that ends this recording when the speaker stops
        self._follow_up = False  # we opened the microphone by ourselves after an answer
        self._down_at, self._took_over = 0.0, False  # the talk key
        self._warming = set()
        self._edits_in = None  # the folder where the user allowed all edits
        self.moment = ("", 0.0)  # a passing mood for the buddy, and when it began

    # ---- talking ----
    async def press(self):
        async with self._keys:
            if self.state == "speaking":
                await self.audio.stop_playing()
                await asyncio.wait([self._turn])
            if self.state != "idle":
                return
            self.error, self._hands_free, self._follow_up = "", None, False
            if not self.transcriber.ready:
                self.error = "Download the speech model first."
                return
            if not self.settings["folder"]:
                self.error = "Choose the project folder Claude should work in."
                return
            self.state = "opening"  # takes a second or two over Bluetooth
            self._warm_up()
            try:
                await self.audio.start_recording(self.settings["input"])
            except Exception as e:
                self._fail(e, "The microphone didn't start.")
                self.state = "idle"
                return
            self.state = "listening"
            # a lost key-up must not leave the microphone open
            self._limit = asyncio.get_running_loop().call_later(
                MAX_SECONDS, lambda: asyncio.ensure_future(self.release()))

    def _warm_up(self):
        """Load what the answer will need while the user is still talking."""
        async def warm(coroutine):
            try:
                await coroutine
            except Exception:  # the turn itself runs into it again and reports it
                logging.warning("could not get ready early", exc_info=True)
        for coroutine in (asyncio.to_thread(self.transcriber.warm), self.session.warm(self.settings["folder"])):
            task = asyncio.ensure_future(warm(coroutine))
            self._warming.add(task)
            task.add_done_callback(self._warming.discard)

    async def key_down(self):
        """The orange key and the shortcut: tap to talk hands-free, or hold and let go when done."""
        self._down_at = time.monotonic()
        self._took_over = self.state == "listening"
        if self._took_over:
            self._hands_free = None  # it no longer ends by itself, but when the key is let go
            return
        await self.press()
        if self.state == "idle" and self.error:
            self.on_ask()  # the shortcut works from any window

    async def key_up(self):
        held = time.monotonic() - self._down_at
        async with self._keys:  # the microphone may still be opening
            if self.state != "listening":
                return
            if held < TAP and not self._took_over:
                self._listen_hands_free()
                return
        await self.release()

    def _listen_hands_free(self):
        self._hands_free = asyncio.ensure_future(self._until_quiet())

    async def tap(self):
        """The button on the Ditoo: starts listening, then stops by itself when the speaker does.
        A second tap also stops, but may never arrive: an open microphone puts the Ditoo in call mode."""
        if self.state == "listening":
            await self.release()
            return
        if self.state not in ("idle", "speaking"):
            return
        await self.press()
        if self.state == "listening":
            self._listen_hands_free()
        elif self.error:
            self.on_ask()  # nobody is looking at the window, so show why nothing happened

    async def _until_quiet(self):
        me = asyncio.current_task()
        try:
            while True:
                await asyncio.sleep(0.4)
                if self.state != "listening" or self._hands_free is not me:
                    return  # already over; a newer recording is not ours to end
                samples = self.audio.so_far()
                length = len(samples) / RATE
                end = await asyncio.to_thread(self.speech_end, samples)
                if self._hands_free is not me:
                    return
                if self._follow_up and end is None and length > PATIENCE:
                    await self._discard()  # nothing more to say
                    return
                if length - end > PAUSE if end is not None else length > PATIENCE:
                    break
        except Exception:
            logging.exception("could not tell when the speaker finished")
        await self.release()

    async def _discard(self):
        """Close the microphone and forget what it heard."""
        async with self._keys:
            if self.state == "listening":
                self._limit.cancel()
                await self.audio.stop_recording()
                self.state = "idle"

    async def release(self):
        async with self._keys:
            if self.state != "listening":
                return
            self._limit.cancel()
            self._stopped = False
            self.state = "transcribing"
            self._turn = asyncio.ensure_future(self._run_turn())

    async def _run_turn(self):
        try:
            samples = await self.audio.stop_recording()
            if len(samples) < RATE * 0.3:
                raise VoiceError("That was too short. Hold the key while you speak, or tap it once and talk.")
            if abs(samples).max() < 0.002:
                raise VoiceError("The microphone only picked up silence. Check it isn't muted, or choose another one.")
            text = await asyncio.to_thread(self.transcriber.transcribe, samples)
            if self._stopped:
                return
            if not text:
                raise VoiceError("I didn't hear any words. Try again, closer to the microphone.")
            self._say("you", text)
            self.state = "thinking"
            shown, spoken = await self.session.send(self.settings["folder"], text)
            if self._stopped:
                return
            self._say("claude", shown)
            self.state = "speaking"
            try:
                await self._speak(spoken)
            except Exception as e:
                self._fail(e, "The answer is on screen, but it couldn't be read aloud.")
        except Exception as e:
            if not self._stopped:
                self._fail(e, "Something went wrong. The log has the details.")
                if self._hands_free:  # nobody may be looking at the window
                    await self._say_problem()
        finally:
            self.state = "idle"
        if self.settings.get("follow_up") and not self._stopped and not self.error:
            asyncio.ensure_future(self._listen_again())

    async def _say_problem(self):
        self.state = "speaking"
        try:
            await self._speak(self.error)
        except Exception:
            logging.warning("could not say what went wrong", exc_info=True)
        self.moment = ("dizzy", time.time())

    async def _listen_again(self):
        if self.state != "idle":
            return  # the user was quicker
        await self.press()
        if self.state == "listening" and not self._hands_free:
            self._follow_up = True
            self._listen_hands_free()

    async def _speak(self, text):
        if text:
            samples, rate = await self.synthesize(text)
            if not self._stopped:
                await self.audio.play(samples, rate, self.settings["output"])

    async def stop(self):
        """Stop whatever is happening. A waiting question counts as No."""
        self._stopped = True
        self.decide(self.approval and self.approval["id"], False)
        if self.state in ("opening", "listening"):
            await self._discard()
            return
        await self.audio.stop_playing()
        turn = self._turn
        if turn and not turn.done():
            if self.state in ("thinking", "asking"):
                self._say("note", "Stopped.")
                try:
                    await asyncio.wait_for(self.session.interrupt(), 5)
                except Exception:
                    logging.exception("could not interrupt Claude")
            if not (await asyncio.wait([turn], timeout=5))[0]:
                turn.cancel()
                await self.session.close()

    async def new_conversation(self):
        await self.stop()
        await self.session.close()
        self.messages, self.error = [], ""
        self.ask_about_edits()

    # ---- approvals: only a click answers, never speech ----
    @property
    def edits_allowed(self):
        return bool(self._edits_in) and self._edits_in == self.settings["folder"]

    def ask_about_edits(self):
        self._edits_in = None

    async def ask(self, tool, data):
        async with self._asking:
            if self._stopped:
                return False
            title, detail = describe(tool, data)
            routine = routine_edit(self.settings["folder"], tool, data)
            if routine and self.edits_allowed:
                self._say("note", f"Allowed: {title}")
                return True
            self._answer = asyncio.get_running_loop().create_future()
            self.approval = {"id": next(self._ids), "title": title, "detail": detail, "edits": routine}
            self.state = "asking"
            self.on_ask()
            asked_at = time.time()
            voice = asyncio.ensure_future(self._speak(f"I need your OK to {aloud(tool)}. Please check the dashboard."))
            try:
                approved = await self._answer
            finally:
                self.approval = self._answer = None
                self.state = "thinking"
                await self.audio.stop_playing()
                voice.cancel()
                await asyncio.gather(voice, return_exceptions=True)
            if approved and time.time() - asked_at < 5:
                self.moment = ("heart", time.time())
            self._say("note", f"{'Allowed' if approved else 'Denied'}: {title}")
            return approved

    def decide(self, question, approved, all_edits=False):
        """Answer question number `question`; a stale click on an older one does nothing."""
        if self.approval and self.approval["id"] == question and not self._answer.done():
            if approved is True and all_edits is True and self.approval["edits"]:
                self._edits_in = self.settings["folder"]
            self._answer.set_result(approved is True)

    # ---- helpers ----
    def _say(self, who, text):
        self.messages = [*self.messages, {"who": who, "text": text}][-100:]

    def _fail(self, error, otherwise):
        self.moment = ("dizzy", time.time())
        if isinstance(error, VoiceError):
            self.error = f"{otherwise} {error}" if self.state == "speaking" else str(error)
        else:
            logging.error("voice turn failed", exc_info=error)
            self.error = otherwise
