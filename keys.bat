@echo off
rem Double-click: paste your keys (right-click or Ctrl+V pastes). Press Enter on its own to skip one.
rem Keys don't show while you paste, so this window is safe to copy or share.
cd /d "%~dp0"
echo.
call "%~dp0betmodel.cmd" keys enter
echo.
pause
