@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
title TOTNGHIEP - Web Ops
python -X utf8 -B -u -m scripts.report_demo web
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
