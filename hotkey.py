"""Ctrl+Alt+J anywhere in Windows: tap or hold to talk."""
import ctypes
import logging
import threading
import time

LABEL = "Ctrl+Alt+J"
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 1, 2, 0x4000
WM_HOTKEY, KEY_J = 0x312, 0x4A


def listen(pressed, released, taken):
    """Call pressed() on key-down and released() on key-up; taken() if another app owns the keys."""
    def run():
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetAsyncKeyState.restype = ctypes.c_short
        if not user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, KEY_J):
            taken()
            return
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message != WM_HOTKEY:
                continue
            try:
                pressed()
                while user32.GetAsyncKeyState(KEY_J) < 0:  # Windows reports no key-up for hotkeys
                    time.sleep(0.02)
                released()
            except Exception:
                logging.exception("push-to-talk shortcut failed")
    threading.Thread(target=run, daemon=True, name="hotkey").start()
