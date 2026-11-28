@echo off
setlocal
cd /d "%~dp0"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if exist "%VENV_PY%" goto check_dependencies

set "PYEXE="
set "PYARGS="
for /f "delims=" %%P in ('where py.exe 2^>nul') do call :try_python "%%P" "-3"
if defined PYEXE goto create_venv
for /f "delims=" %%P in ('where python.exe 2^>nul') do call :try_python "%%P" ""
if defined PYEXE goto create_venv

echo No system Python found. Looking for the Python bundled with Codex...
for /f "delims=" %%P in ('powershell.exe -NoProfile -Command "foreach ($p in (Get-AppxPackage -Name 'OpenAI.CodexPrimaryRuntime*')) { Join-Path $p.InstallLocation 'dependencies\python\python.exe' }" 2^>nul') do call :try_python "%%P" ""
if defined PYEXE (
    echo Using the Codex bundled Python as a fallback. Rebuild .venv if Codex is updated.
    goto create_venv
)
echo Could not find Python 3.9 or newer. Install Python from https://www.python.org/downloads/ and run this launcher again.
pause
exit /b 1

:create_venv
echo Creating a local Python environment...
"%PYEXE%" %PYARGS% -m venv "%~dp0.venv"
if errorlevel 1 (
    echo Failed to create .venv. Check that this Python installation includes venv and try again.
    pause
    exit /b 1
)

:check_dependencies
"%VENV_PY%" -c "import sys; from importlib.metadata import version; assert sys.version_info >= (3, 9) and version('textual') == '8.2.8'" >nul 2>&1
if not errorlevel 1 goto run_app
echo Installing the terminal UI dependencies in .venv...
"%VENV_PY%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo Dependency installation failed. Check your internet connection and that .venv has pip, then run this launcher again.
    pause
    exit /b 1
)

:run_app
"%VENV_PY%" "%~dp0fmsg_client.py" %*
exit /b %errorlevel%

:try_python
if defined PYEXE exit /b 0
rem Windows Store aliases are not Python installations and may open the Store.
if /i "%~dp1"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" exit /b 0
"%~1" %~2 -c "import sys; assert sys.version_info >= (3, 9)" >nul 2>&1
if errorlevel 1 exit /b 0
set "PYEXE=%~1"
set "PYARGS=%~2"
exit /b 0
