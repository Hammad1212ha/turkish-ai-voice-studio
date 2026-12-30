$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (!(Test-Path ".venv\Scripts\python.exe")) { throw "Virtual environment missing." }
& ".venv\Scripts\python.exe" "app.py"
