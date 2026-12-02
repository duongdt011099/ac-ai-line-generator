@echo off
REM Drag a track folder onto this file, or: generate.bat "path\to\track" [--layout gp] [--install]
cd /d "%~dp0"
python -m ac_ailine.generate %*
pause
