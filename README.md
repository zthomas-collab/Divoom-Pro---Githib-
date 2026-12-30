# Ditoo Tray

A small Windows taskbar app for the Divoom Ditoo Pro 16x16 screen, over Bluetooth LE.

- **Claude usage meter:** the Claude starburst, with your 5-hour or weekly usage around the edge.
- **Jarvis:** a capybara who reacts to Claude Code: he looks around while it works, smiles when it finishes and blinks `!` when it needs you.
- **Clock:** the device's own clock.

## Install

Download `DitooTraySetup.exe` from [Releases](../../releases/latest) and run it. No Python or admin rights needed. The installer is not code-signed, so Windows may show a "Windows protected your PC" warning.

Turn the Ditoo on and close the Divoom phone app. You don't need to pair it in Windows. Right-click the tray icon to choose what it shows.

The usage meter and Jarvis's reactions need [Claude Code](https://claude.com/claude-code). Turning reactions on adds four hooks to `~/.claude/settings.json` (a backup is kept); uninstalling removes them.

Tested on a Ditoo Pro with Windows 11.

## Build from source

Needs Python 3.10+ and [Inno Setup 6](https://jrsoftware.org/isinfo.php).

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
