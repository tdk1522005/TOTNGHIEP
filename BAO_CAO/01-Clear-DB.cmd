@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
title TOTNGHIEP - Clear DB bao cao
python -X utf8 -B -u -m scripts.report_demo reset
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
