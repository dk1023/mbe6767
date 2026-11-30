@echo off
rem Double-click: paste your keys (right-click pastes in this window). Press Enter on its own to skip one.
cd /d "%~dp0"
echo.
echo Paste each value and press Enter. Press Enter on its own to skip it (or keep what's already saved).
echo Only the GitHub key is needed. The odds are free, so the last two keys are optional: just press Enter.
echo.
set "ODDS="
set "AF="
set "GH="
set "REPO="
set /p "GH=GitHub key for this PC (Contents, Actions, Workflows) : "
set /p "REPO=GitHub repo as yourname/reponame (Enter keeps it)    : "
set /p "ODDS=The Odds API key - optional, not used (press Enter)   : "
set /p "AF=API-Football key - optional (press Enter)             : "
echo.
if defined GH call "%~dp0betmodel.cmd" keys save github %GH%
if defined REPO call "%~dp0betmodel.cmd" keys save repo %REPO%
if defined ODDS call "%~dp0betmodel.cmd" keys save odds %ODDS%
if defined AF call "%~dp0betmodel.cmd" keys save apifootball %AF%
echo.
echo Testing (these checks do not use up any of your free quota)...
echo.
call "%~dp0betmodel.cmd" keys check
echo.
pause
