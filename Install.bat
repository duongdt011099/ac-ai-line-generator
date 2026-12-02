@echo off
REM One-time setup: installs the Python packages the generator needs.
cd /d "%~dp0"
echo Installing numpy, scipy, matplotlib and pillow...
echo.
where py >nul 2>nul && (py -m pip install --upgrade -r requirements.txt) || (python -m pip install --upgrade -r requirements.txt)
if errorlevel 1 (
  echo.
  echo Something went wrong. Is Python installed, with "Add python.exe to PATH" ticked?
  echo Get it from https://www.python.org/downloads/
) else (
  echo.
  echo Done. Double-click "Start GUI.bat" to open the AI Line Generator.
)
echo.
pause
