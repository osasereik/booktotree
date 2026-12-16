@echo off
rem Opens the booktotree tree review window: the tree review of the Review
rem Console with Claude beside it. This file has to stay next to
rem booktotree_tree.py and booktotree_review.py.
cd /d "%~dp0"

where pyw >nul 2>nul && (start "" pyw -3 booktotree_tree.py & exit /b)
where pythonw >nul 2>nul && (start "" pythonw booktotree_tree.py & exit /b)

echo Python was not found. Install it from python.org and tick "Add Python to PATH".
pause
