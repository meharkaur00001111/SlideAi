@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHON=C:\Users\ASUS\.gemini\antigravity\scratch\nexusai\.venv\Scripts\python.exe"

echo Checking PPT AI servers...
powershell -NoProfile -Command "if (Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
  echo Backend already running on port 8000.
) else (
  start "PPT AI Backend" /D "%ROOT%backend" "%PYTHON%" "%ROOT%backend\run_local.py"
)

powershell -NoProfile -Command "if (Get-NetTCPConnection -State Listen -LocalPort 3000 -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
  echo Frontend already running on port 3000.
) else (
  start "PPT AI Frontend" /D "%ROOT%frontend" cmd /k "npm run dev"
)

echo Waiting for the site to start, then opening it...
powershell -NoProfile -Command "Start-Sleep -Seconds 5"
start "" http://localhost:3000
echo Keep the backend and frontend windows open while using PPT AI.
endlocal
