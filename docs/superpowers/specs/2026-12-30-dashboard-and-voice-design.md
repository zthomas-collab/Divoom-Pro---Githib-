# Dashboard and voice for Ditoo Tray

## Why
Run Claude Code hands-free from the desk through the Ditoo Pro: see and repair the connection in one window, talk to Claude through the speaker's microphone, and hear the answer from the speaker.

## Goals
- A dashboard, opened from the tray, that shows screen and audio connection, explains each failure with its fix, and keeps a connection history.
- Hold a button or Ctrl+Alt+J, speak, and get a spoken summary plus the full answer on screen.
- Jarvis shows listening, thinking, asking and talking.

## Non-goals
Always-on listening or a wake word; typing into an already open Claude Code window; macOS or Linux.

## Anti-goals
- A misheard sentence must never change a file or run a command. Every tool except Read, Glob and Grep needs a click in the dashboard. Spoken approval does not exist.
- Voice trouble must never take down the tray app or the screen link.
- Recordings never leave the PC and are never written to disk.

## Constraints
- The screen (BLE, no pairing) and the audio (`DitooPro-audio`, paired in Windows) are separate links.
- Whether Windows exposes the Ditoo microphone is unverified, so any input can be chosen. "Auto" prefers a device with "ditoo" in its name.
- Ctrl+Alt+Space, first proposed, is Claude Desktop's quick-entry shortcut, so the shortcut is Ctrl+Alt+J.
- Claude Code hooks start this executable on each event, so heavy modules are imported only when used.

## Approaches
1. **Own Claude Code session in a chosen folder (picked by the user).** Reliable, works with no window open; separate from other sessions.
2. Type into the focused window. Keeps one conversation, breaks when focus is wrong.

## Design calls (the builder's)
- **Window:** pywebview (WebView2, part of Windows 11) with one inline HTML page. No local port is opened.
- **Session:** `claude-agent-sdk` driving the installed `claude.exe` with its existing login. Loads project settings, not user settings, because user-level plugins and agents can take over the reply. MCP servers are off. A PreToolUse hook is the approval gate, so allow rules in settings cannot skip it.
- **Speech to text:** `faster-whisper` `small.en`, on the CPU, about 480 MB, downloaded once when the user clicks. English only.
- **Text to speech:** Windows' built-in voices, played to the chosen output.
- **Spoken summary:** Claude ends each reply with a `SPOKEN:` line. If it is missing, the first two sentences are read, without code or markdown.
