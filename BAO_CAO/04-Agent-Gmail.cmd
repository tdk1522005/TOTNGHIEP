@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
title TOTNGHIEP - Agent Gmail
python -X utf8 -B -u -m scripts.report_demo agent
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
