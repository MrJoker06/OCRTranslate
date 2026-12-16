@echo off
setlocal
rem Let Windows PowerShell load its own modules when launched from PowerShell 7.
set "PSModulePath="
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Build-OneClick.ps1" %*
if errorlevel 1 (
    echo.
    echo Build failed. See the error above.
    pause
    exit /b 1
)
exit /b 0
