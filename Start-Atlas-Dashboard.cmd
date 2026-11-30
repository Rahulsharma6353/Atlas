@echo off
setlocal
rem Launch the dedicated Atlas application via the canonical launcher (works from any install root).
set "ATLAS_ROOT=%~dp0"
if "%ATLAS_ROOT:~-1%"=="\" set "ATLAS_ROOT=%ATLAS_ROOT:~0,-1%"
set "PYW="
if exist "%ATLAS_ROOT%\.venv\Scripts\pythonw.exe" set "PYW=%ATLAS_ROOT%\.venv\Scripts\pythonw.exe"
if not defined PYW if exist "C:\Program Files\Python313\pythonw.exe" set "PYW=C:\Program Files\Python313\pythonw.exe"
if not defined PYW for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do if not defined PYW set "PYW=%%P"
if not defined PYW for /f "delims=" %%P in ('where python.exe 2^>nul') do if not defined PYW set "PYW=%%P"
if not defined PYW (
    echo [!] Python runtime not found. Please run Setup-Atlas.bat first.
    pause
    exit /b 1
)
start "" "%PYW%" "%ATLAS_ROOT%\app\atlas_launcher.py" --root "%ATLAS_ROOT%" --open
endlocal
