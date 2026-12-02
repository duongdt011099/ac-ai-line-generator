@echo off
REM Opens the AI line generator window (no console).
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw -m ac_ailine.gui) || (python -m ac_ailine.gui)
