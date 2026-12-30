# Ditoo Tray

A Windows taskbar app and dashboard for the Divoom Ditoo Pro: Claude on its 16x16 screen, and Claude Code by voice through its speaker and microphone.

- **Claude usage meter:** the Claude starburst, with your 5-hour or weekly usage around the edge.
- **Buddies:** pick one of 12 characters, such as Jarvis the capybara, a cat or a robot. It looks around while Claude Code works, celebrates when it finishes, flashes `!` when it needs you, and falls asleep when nothing happens.
- **Clock:** the device's own clock.
- **Dashboard:** shows whether the screen and sound are connected, what went wrong and how to fix it, and a connection history.
- **Voice:** tap a button on the Ditoo, the orange key or Ctrl+Alt+J, talk to Claude Code, and hear the answer.

## Install

Download `DitooTraySetup.exe` from [Releases](../../releases/latest) and run it. No Python or admin rights needed. The installer is not code-signed, so Windows may show a "Windows protected your PC" warning.

Turn the Ditoo on and close the Divoom phone app. You don't need to pair it in Windows. The dashboard opens and walks you through setup; closing it keeps the app in the tray.

## Voice

1. In Windows Bluetooth settings, add `DitooPro-audio`. This is separate from the screen. If Windows doesn't list its microphone, choose any other one in the dashboard.
2. Download the speech model (480 MB, once). Your speech is turned into text on your PC and is never saved or uploaded; the text goes to Claude.
3. Choose the project folder Claude should work in. Pick one you trust, because that project's Claude Code settings are used.

Tap to talk; it stops by itself when you do. Or hold the key and let go to send. Wait for **Listening**, or for the buddy's sides to turn blue, before you speak: a Bluetooth microphone needs a moment to start. Your buddy says a short summary and the full answer appears in the dashboard.

Claude can read files in that folder freely. Anything else, such as editing a file or running a command, waits for you to click **Allow once**. Saying "yes" never approves anything.

**Allow all edits in this conversation** lets Claude change files in the project folder without asking, until you press **Ask about edits again**, change folder or start a new conversation. Each change is listed. Commands, files outside the folder, and names that start with a dot (`.env`, `.git`, `.claude`) still ask.

To keep talking without tapping, turn on **Listen again after each answer** under Settings. The microphone then opens after every answer and closes after 8 seconds of silence.

Voice uses your own Claude Code login and counts toward the same usage limits. It is a separate conversation from any Claude Code window you have open. It understands English, and needs the native Claude Code (`claude.exe`), not the older npm one.

Press **How to use** at the top of the dashboard for directions, buddy moods and fixes for common problems.

### The sun key on the Ditoo

Tap the sun (lighting) key and speak; it stops by itself when you do. A tap never answers an approval. The key sends nothing over Bluetooth, so the app asks the Ditoo twice a second what it is showing and treats a switch to the light as a tap. While this is on, the key can't be used for the light.

To use another button, press **Choose button** under **Talk button on the Ditoo** and press the one you want each time it asks. If it reaches your PC as a media key, your keyboard's play/pause, next and previous keys stop controlling music while it is set. **Remove** turns the feature off.

## Your own buddies

**Add from folder** takes a character pack in the format of [Claude's Hardware Buddy](https://github.com/anthropics/claude-desktop-buddy#gif-pets): a `manifest.json` and GIFs for `sleep`, `idle`, `busy`, `attention`, `celebrate`, `dizzy` and `heart`. Only `idle` is required. `listen` and `talk` are optional extras for voice. Pictures are shrunk to 16x16, so bold shapes work best.

This uses the format only. The Ditoo doesn't appear in Claude's own Hardware Buddy window.

## Claude Code reactions

The usage meter and the buddy's reactions need [Claude Code](https://claude.com/claude-code). Turning reactions on adds four hooks to `~/.claude/settings.json` (a backup is kept); uninstalling removes them.

Tested on a Ditoo Pro with Windows 11, including the Ditoo's own microphone.

If voice misbehaves, run `DitooTray.exe --self-test`; it writes `self-test.json` next to `ditoo_tray.log` in `%LOCALAPPDATA%\DitooTray`.

## Build from source

Needs 64-bit Python 3.11+ and [Inno Setup 6](https://jrsoftware.org/isinfo.php).

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File build.ps1
```

The installer is written to `installer\DitooTraySetup.exe`.

## The Ditoo Pro message format

Over BLE, write to characteristic `49535343-8841-43f4-a8d4-ecbe34729bb3`:

`FE EF AA 55 | LEN (LE16) | 01 | PACKET NUMBER (LE32) | CMD | PAYLOAD | CHECKSUM (LE16)`

The device acknowledges each command with a `0x33` reply quoting the packet number.

## Credits

The frame formats follow [divoom-ble-web](https://github.com/alikendir0/divoom-ble-web) and [ditoo-clawdmeter](https://github.com/ismkdc/ditoo-clawdmeter), both MIT licensed. See [THIRD_PARTY.md](THIRD_PARTY.md).

## License

[MIT](LICENSE)
