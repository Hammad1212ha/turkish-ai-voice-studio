$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
& ".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --name "TurkishAI_VoiceStudio" "app.py"
