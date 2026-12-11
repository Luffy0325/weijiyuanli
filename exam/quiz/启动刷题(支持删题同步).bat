@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"

where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 -B quiz_server.py %*
    goto :after_run
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
    python -B quiz_server.py %*
    goto :after_run
)

echo [ERROR] Python 3 not found in PATH. Please install Python 3 and retry.
pause
exit /b 1

:after_run
if errorlevel 1 (
    echo.
    echo [ERROR] Quiz server exited with an error.
    pause
    exit /b 1
)
