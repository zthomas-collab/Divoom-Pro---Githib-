# Dashboard and Voice Implementation Plan

**Goal:** a dashboard window for Ditoo Tray with connection care and push-to-talk Claude Code.
**Architecture:** the tray app keeps its Bluetooth thread and asyncio loop; the assistant runs on that loop; the dashboard polls one state snapshot through pywebview.
**Tech stack:** Python 3.11+, bleak, pystray, pywebview, claude-agent-sdk, faster-whisper, sounddevice, WinRT speech.
**Spec:** docs/superpowers/specs/2026-12-30-dashboard-and-voice-design.md

## Global constraints
- Only Read, Glob and Grep run without a click.
- Heavy modules are imported lazily.
- Everything the page shows is set as text, never as HTML.

## Review focus
- Released before anything was said: "I didn't hear anything", nothing sent.
- Quit or Stop while an approval waits: counts as No.
- Ditoo audio disconnected between recording and playback: the answer still shows, with the reason it was not spoken.
- Claude Code missing, logged out, or installed as `claude.cmd`: a fix, not a traceback.
- Bluetooth switched off: says so, and reconnects when it returns.

## Tasks
- [ ] **1. `voice.py`**: `split_reply(text) -> (shown, spoken)`, `pick(names, wanted)`, `Audio` (devices, start/stop recording, play, stop), `Transcriber` (ready, download, transcribe), `synthesize(text) -> (samples, rate)`.
- [ ] **2. `claude_session.py`**: `find_claude()`, `describe(tool, input)`, `Session(ask).send(folder, text)`, `.interrupt()`, `.close()`. Checked against real Claude Code.
- [ ] **3. `assistant.py`**: `Assistant` with `press`, `release`, `stop`, `decide(id, ok)`; states idle, listening, transcribing, thinking, asking, speaking. Tested with fakes.
- [ ] **4. `ditoo_tray.py`**: history, problem hint, reconnect, screen test, usage read in the background, listen and talk poses, `--background`, second launch opens the window.
- [ ] **5. `dashboard.py`, `dashboard.html`, `hotkey.py`**: window, page and shortcut. Page driven in Chromium with a fake bridge.
- [ ] **6. Build and CI**: requirements, build.ps1, installer.iss, README, and a Windows workflow that runs the tests, a speech round trip, and the packaged app.
