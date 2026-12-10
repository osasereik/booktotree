@echo off
rem Opens the booktotree records counter window. Copy this file into the
rem Windows Startup folder (Win+R, shell:startup) so it opens each time you
rem sign in. The window keeps checking on the timer while it is open.
cd /d "C:\Users\edeno\Documents\booktotree"

where pyw >nul 2>nul && (start "" pyw -3 booktotree_gui.py & exit /b)
where pythonw >nul 2>nul && (start "" pythonw booktotree_gui.py & exit /b)

echo Python was not found. Install it from python.org and tick "Add Python to PATH".
pause
