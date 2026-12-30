# Builds installer\DitooTraySetup.exe
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force build | Out-Null
.venv\Scripts\python test_ditoo_tray.py; if ($LASTEXITCODE) { exit 1 }
.venv\Scripts\python test_voice.py; if ($LASTEXITCODE) { exit 1 }
.venv\Scripts\python test_buddies.py; if ($LASTEXITCODE) { exit 1 }
.venv\Scripts\python -c "import itertools, ditoo_tray as t; from PIL import Image; Image.frombytes('RGB',(16,16),bytes(itertools.chain(*t.Buddies('').frame('capybara', 'idle', 0)))).resize((256,256), Image.NEAREST).save('build/ditoo.ico')"
.venv\Scripts\pyinstaller --noconfirm --clean --windowed --name DitooTray --icon "$PSScriptRoot\build\ditoo.ico" --add-data "dashboard.html;." --collect-data faster_whisper ditoo_tray.py; if ($LASTEXITCODE) { exit 1 }
$iscc = Get-ChildItem "$env:LOCALAPPDATA\Programs\Inno Setup*\ISCC.exe", "C:\Program Files (x86)\Inno Setup*\ISCC.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
& $iscc.FullName /Q installer.iss; if ($LASTEXITCODE) { exit 1 }
Get-Item installer\DitooTraySetup.exe | Select-Object FullName, Length
