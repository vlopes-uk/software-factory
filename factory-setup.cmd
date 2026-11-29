@echo off
rem One-off setup for the factory's usage limits, Telegram and the watcher.
rem Run it in a normal terminal: C:\Code\software-factory\factory-setup.cmd
setlocal
set "PRODUCT=C:\Code\family-planner"
set "GATEPY=%~dp0plugins\factory\scripts\gate.py"
where py >nul 2>nul && (set "PY=py") || (set "PY=python")
cd /d "%PRODUCT%" || (echo Product repo %PRODUCT% not found & exit /b 1)

echo.
echo === 1/4  Usage limits =====================================================
%PY% "%GATEPY%" limits setup
echo.
echo Add the "statusLine" block above to %USERPROFILE%\.claude\settings.json,
echo and also:  "remoteControlAtStartup": true
echo (merge them into the file; keep what is already there).
pause

echo.
echo === 2/4  Telegram =========================================================
echo In Telegram:
echo   1. @BotFather: /newbot, pick a name and a username ending in "bot", copy the token
echo   2. open your bot's chat and send it:  /start
echo   3. New Channel, Private ("Factory log"); Administrators, Add admin: your bot; post any message
pause
set /p "TOKEN=Paste the bot token here and press Enter: "
%PY% "%GATEPY%" notify setup %TOKEN%
set "TOKEN="
echo If chat or channel says NOT FOUND, fix that step and run:  %PY% "%GATEPY%" notify setup ^<token^>
%PY% "%GATEPY%" notify test
pause

echo.
echo === 3/4  Watcher, alerts only for now ======================================
%PY% "%GATEPY%" watch add
%PY% -c "import json,os;p=os.path.expanduser('~/.factory/notify.json');c=json.load(open(p,encoding='utf-8'));c['start_runs']=False;json.dump(c,open(p,'w',encoding='utf-8'),indent=1);print('start_runs = false: alerts and the channel only, no Claude sessions yet')"
%PY% "%GATEPY%" watch install >nul

echo.
echo === 4/4  Start the watcher at every logon (Startup folder, no admin needed) =====
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
> "%STARTUP%\factory-watch.cmd" echo @start "factory-watch" /min %PY% "%USERPROFILE%\.factory\factory-gate.py" watch
echo Wrote %STARTUP%\factory-watch.cmd
call "%STARTUP%\factory-watch.cmd"
echo The watcher is running in a minimised window called "factory-watch" (open it to see what it does).
echo.
echo Done. Within 2-3 minutes the test line should appear in your channel.
echo Watch it live instead:   %PY% "%USERPROFILE%\.factory\factory-gate.py" watch
echo Stop it: close the factory-watch window. Remove it from logon: delete %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\factory-watch.cmd
echo When you're ready for it to start runs: set "start_runs": true in %USERPROFILE%\.factory\notify.json
echo (after adding the permission allowlist to C:\Code\family-planner\.claude\settings.json).
endlocal
