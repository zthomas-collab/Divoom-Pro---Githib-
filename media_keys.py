"""Media buttons (play/pause, next, previous) from a Bluetooth speaker or keyboard, on Windows.

Windows hands them to apps in two ways and which one a speaker triggers varies, so both are used:
global hotkeys, and the system media controls.
"""
import ctypes
import logging
import threading

HOTKEYS = {1: (0xB3, "playpause"), 2: (0xB0, "next"), 3: (0xB1, "previous")}
WM_HOTKEY, WM_QUIT, MOD_NOREPEAT = 0x312, 0x12, 0x4000


class MediaKeys:
    def __init__(self, heard):
        self.heard = heard  # called with a key name, from any thread
        self._thread = self._id = self._player = None
        self._lock = threading.Lock()

    def listen(self, on):
        with self._lock:
            if on and not self._thread:
                ready = threading.Event()
                self._thread = threading.Thread(target=self._hotkeys, args=(ready,), daemon=True, name="media keys")
                self._thread.start()
                ready.wait(5)
                try:
                    self._player = self._controls()
                except Exception:
                    logging.exception("system media controls are unavailable")
            elif not on and self._thread:
                ctypes.windll.user32.PostThreadMessageW(self._id, WM_QUIT, 0, 0)
                self._thread.join(5)
                self._thread = None
                if self._player:
                    self._player.close()
                    self._player = None

    def _hotkeys(self, ready):
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        self._id = ctypes.windll.kernel32.GetCurrentThreadId()
        for number, (key, _) in HOTKEYS.items():
            user32.RegisterHotKey(None, number, MOD_NOREPEAT, key)  # taken ones still arrive by the other way
        message = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # creates the queue WM_QUIT is posted to
        ready.set()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY and message.wParam in HOTKEYS:
                self.heard(HOTKEYS[message.wParam][1])
        for number in HOTKEYS:
            user32.UnregisterHotKey(None, number)

    def _controls(self):
        from winrt.windows.media import MediaPlaybackStatus, SystemMediaTransportControlsButton as Button
        from winrt.windows.media.playback import MediaPlayer
        names = {Button.PLAY: "playpause", Button.PAUSE: "playpause",
                 Button.NEXT: "next", Button.PREVIOUS: "previous"}
        player = MediaPlayer()
        player.command_manager.is_enabled = False  # we answer the buttons ourselves
        controls = player.system_media_transport_controls

        def pressed(_, args):
            name = names.get(args.button)
            if name:
                self.heard(name)
        controls.add_button_pressed(pressed)
        controls.is_play_enabled = controls.is_pause_enabled = True
        controls.is_next_enabled = controls.is_previous_enabled = True
        controls.is_enabled = True
        controls.playback_status = MediaPlaybackStatus.PLAYING
        return player
