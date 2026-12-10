@echo off
rem Opens the booktotree records counter window, from whichever folder this
rem file and the .py files are in. To have it open each time you sign in to
rem Windows, tick "Start when I sign in to Windows" on the window's Settings
rem tab. (Don't copy this file into the Startup folder: it has to stay next to
rem the .py files.)
cd /d "%~dp0"

where pyw >nul 2>nul && (start "" pyw -3 booktotree_gui.py & exit /b)
where pythonw >nul 2>nul && (start "" pythonw booktotree_gui.py & exit /b)

echo Python was not found. Install it from python.org and tick "Add Python to PATH".
pause
