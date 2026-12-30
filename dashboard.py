"""The dashboard window: a WebView2 page that polls state() and calls the methods below."""
import asyncio
import logging
import os
import sys
import threading
import time
from pathlib import Path

import ditoo_tray as tray
import hotkey
from buddies import PackError
from talk_button import SUN

PAGE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "dashboard.html"


class Api:
    """Everything the page can do. pywebview exposes the public methods only."""

    def __init__(self, app, dashboard):
        self._app = app
        self._dashboard = dashboard
        self._devices = {"input": [], "output": []}
        self._model = ""  # progress or problem of the speech model download
        self._downloading = False
        self._hotkey = True
        self._voice_test = ""
        self._gallery = app.buddies.gallery()
        self._buddy_problem = ""

    # ---- running coroutines from the page's threads ----
    def _run(self, coroutine, wait=None):
        future = asyncio.run_coroutine_threadsafe(coroutine, self._app.loop)
        return future.result(wait) if wait else future

    # ---- reading ----
    def state(self):
        app, voice = self._app, self._app.assistant
        return {
            "status": app.status, "connected": app.connected, "problem": app.problem,
            "history": [[at, text] for at, text in list(app.history)],
            "pixels": app.pixels, "test": app.test_result,
            "settings": app.settings, "devices": self._devices,
            "hooks": tray.hooks_installed(), "startup": tray.starts_with_windows(),
            "hotkey": hotkey.LABEL if self._hotkey else "",
            "model": {"ready": bool(voice and voice.transcriber.ready), "busy": self._downloading,
                      "problem": self._model},
            "voiceTest": self._voice_test,
            "buddies": self._gallery, "buddyProblem": self._buddy_problem,
            "button": app.button and {
                "set": bool(app.button.binding), "media": (app.button.binding or {}).get("kind") == "media",
                "sun": app.button.binding == SUN,
                "silent": bool(app.connected and app.asked_at and time.monotonic() - app.asked_at > 10),
                "learning": app.button.learning, "prompt": app.button.prompt},
            "voice": voice and {
                "state": voice.state, "messages": voice.messages, "approval": voice.approval,
                "error": voice.error, "editsAllowed": voice.edits_allowed, "handsFree": bool(voice._hands_free), "level": voice.audio.level},
        }

    def refresh_devices(self):
        try:
            self._devices = self._run(self._app.assistant.audio.devices(), 15)
        except Exception:
            logging.exception("could not list audio devices")
            self._devices = {"input": [], "output": []}

    # ---- connection and screen ----
    def reconnect(self):
        self._app.reconnect()

    def test_screen(self):
        self._app.test_screen()

    def open_bluetooth(self):
        os.startfile("ms-settings:bluetooth")

    def choose(self, key, value):
        allowed = {"mode": ("meter", "jarvis", "clock"), "window": ("session", "week"), "follow_up": (True, False),
                   "input": ["", *self._devices["input"]], "output": ["", *self._devices["output"]]}
        if value in allowed.get(key, ()):
            self._app.set(key, value)

    def choose_buddy(self, key):
        if self._app.buddies.has(key):
            self._app.set("buddy", key)
            self._app.set("mode", "jarvis")

    def add_buddy(self):
        folder = self._dashboard.ask_folder("")
        if not folder:
            return
        self._buddy_problem = ""
        try:
            key = self._app.buddies.add(folder)
        except PackError as e:
            self._buddy_problem = str(e)
        except Exception:
            logging.exception("could not add a buddy")
            self._buddy_problem = "That buddy couldn't be added. The log has the details."
        else:
            self._gallery = self._app.buddies.gallery()
            self.choose_buddy(key)

    def remove_buddy(self, key):
        if key == self._app.settings["buddy"]:
            self._app.set("buddy", tray.DEFAULTS["buddy"])
        self._app.buddies.remove(key)
        self._gallery = self._app.buddies.gallery()

    def learn_button(self):
        self._run(self._app.learn_button())

    def forget_button(self):
        self._use_button(None)

    def use_sun(self):
        self._use_button(SUN)

    def _use_button(self, binding):
        self._app.loop.call_soon_threadsafe(self._app.button.use, binding)
        self._app.set("talk_button", binding)

    def toggle_hooks(self):
        tray.toggle_hooks()

    def toggle_startup(self):
        tray.toggle_startup()

    # ---- voice ----
    def pick_folder(self):
        folder = self._dashboard.ask_folder(self._app.settings["folder"])
        if folder:
            self._app.set("folder", folder)
            self.ask_about_edits()  # a new folder is a new conversation for Claude

    def download_model(self):
        if self._downloading:
            return
        self._downloading, self._model = True, ""
        try:
            self._app.assistant.transcriber.download()
        except Exception as e:
            logging.exception("speech model download failed")
            self._model = str(e)
        finally:
            self._downloading = False

    def test_voice(self):
        voice = self._app.assistant
        self._voice_test = "Speaking..."
        try:
            self._run(self._say_hello(voice), 30)
            self._voice_test = "Played. If you heard nothing, choose another speaker."
        except Exception as e:
            logging.exception("speaker test failed")
            self._voice_test = str(e) or "The speaker didn't respond."

    async def _say_hello(self, voice):
        name = next((b["name"] for b in self._gallery if b["id"] == self._app.settings["buddy"]), "your Ditoo")
        samples, rate = await voice.synthesize(f"Hi, I'm {name}. You're all set.")
        await voice.audio.play(samples, rate, self._app.settings["output"])

    def talk_down(self):
        self._run(self._app.assistant.key_down())

    def talk_up(self):
        self._run(self._app.assistant.key_up())

    def stop(self):
        self._run(self._app.assistant.stop())

    def new_conversation(self):
        self._run(self._app.assistant.new_conversation())

    def decide(self, question, approved, all_edits=False):
        self._app.loop.call_soon_threadsafe(self._app.assistant.decide, question, approved, all_edits)

    def ask_about_edits(self):
        self._app.loop.call_soon_threadsafe(self._app.assistant.ask_about_edits)


class Dashboard:
    def __init__(self, app):
        self.app = app
        self.api = Api(app, self)
        self.window = None
        self.quitting = False
        self.gone = threading.Event()

    def run(self, hidden):
        """Blocks the main thread until Quit."""
        if self.app.assistant:
            self.app.assistant.on_ask = lambda: threading.Thread(target=self.show, daemon=True).start()
            hotkey.listen(self.api.talk_down, self.api.talk_up, self._hotkey_taken)
        try:
            import webview
            self.window = webview.create_window(
                "Ditoo", html=PAGE.read_text(encoding="utf-8"), js_api=self.api, width=980, height=760,
                min_size=(420, 520), hidden=hidden, background_color="#d8d9db", text_select=True)
            self.window.events.closing += self._closing
            webview.start()
        except Exception:
            logging.exception("the dashboard could not open")  # the tray still works
            self.window = None
        if not self.quitting:
            self.gone.wait()

    def _hotkey_taken(self):
        self.api._hotkey = False

    def _closing(self):
        """The window's X hides it; the app stays in the tray."""
        if self.quitting:
            return True
        # hiding from inside the closing event would block the window's own thread
        threading.Thread(target=self.window.hide, daemon=True).start()
        return False

    def show(self):
        if self.window:
            self.window.show()
            self.window.restore()

    def ask_folder(self, start):
        import webview
        chosen = self.window.create_file_dialog(webview.FileDialog.FOLDER, directory=start)
        return chosen[0] if chosen else None

    def quit(self):
        self.quitting = True
        self.gone.set()
        if self.window:
            self.window.destroy()
