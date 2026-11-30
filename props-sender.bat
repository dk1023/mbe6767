@echo off
rem Double-click: turn the props sender on or off. While it's on, this PC sends DraftKings' prop prices to GitHub
rem every 20 minutes (DraftKings refuses GitHub's servers), so the phone page gets player props while the PC is on.
cd /d "%~dp0"
echo.
call "%~dp0betmodel.cmd" props sender status
echo.
set "ANS="
set /p "ANS=Type on or off and press Enter (or just Enter to leave it): "
if /i "%ANS%"=="on" call "%~dp0betmodel.cmd" props sender on
if /i "%ANS%"=="off" call "%~dp0betmodel.cmd" props sender off
echo.
pause
