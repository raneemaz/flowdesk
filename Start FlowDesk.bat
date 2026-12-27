@echo off
rem Double-click to start FlowDesk and open it in your browser.
rem Opens two windows (backend and frontend). Close them to stop FlowDesk.

cd /d "%~dp0"

if not exist "backend\.venv\Scripts\python.exe" (
    echo The backend isn't set up yet. Follow the Setup steps in backend\README.md first.
    pause
    exit /b 1
)
if not exist "frontend\node_modules" (
    echo The frontend isn't set up yet. Run "npm install" in the frontend folder first.
    pause
    exit /b 1
)

rem FlowDesk needs Redis (installed as the Memurai service) for sign-in sessions.
sc query Memurai | find "RUNNING" >nul
if errorlevel 1 (
    echo Redis isn't running. Starting it...
    net start Memurai >nul 2>&1
    sc query Memurai | find "RUNNING" >nul
    if errorlevel 1 (
        echo Couldn't start Redis. Open Services, find "Memurai" and click Start, then run this again.
        pause
        exit /b 1
    )
)

start "FlowDesk backend" /d "%~dp0backend" cmd /k "set FLASK_ENV=development&& .venv\Scripts\python.exe -m flask --app wsgi run"
start "FlowDesk frontend" /d "%~dp0frontend" cmd /k "npm run dev -- --port 5173 --strictPort"

echo Starting FlowDesk...
set /a tries=0
:wait
ping -n 2 127.0.0.1 >nul
set /a tries+=1
powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://localhost:5173) > $null; exit 0 } catch { exit 1 }"
if %errorlevel%==0 goto open
if %tries% lss 60 goto wait
echo FlowDesk didn't start within a minute. Check the backend and frontend windows for errors.
pause
exit /b 1

:open
start "" http://localhost:5173
exit /b 0
