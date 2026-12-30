# Genera dist\SatisfactoSync.exe
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install -q --disable-pip-version-check pyinstaller
.\.venv\Scripts\python -m PyInstaller --noconfirm --onefile --windowed --name SatisfactoSync `
    --paths . --exclude-module PIL --log-level WARN satisfactosync\__main__.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }
