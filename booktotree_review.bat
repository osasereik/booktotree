@echo off
rem Opens the booktotree review window: the Review Console with Claude beside
rem it. This file has to stay next to booktotree_review.py.
cd /d "%~dp0"

where pyw >nul 2>nul && (start "" pyw -3 booktotree_review.py & exit /b)
where pythonw >nul 2>nul && (start "" pythonw booktotree_review.py & exit /b)

echo Python was not found. Install it from python.org and tick "Add Python to PATH".
pause
