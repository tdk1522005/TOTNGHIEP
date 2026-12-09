@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
title TOTNGHIEP - Dang nhap lai Gmail
echo Chon tai khoan datn.test01@gmail.com tren trang Google.
python -X utf8 -B -u -m scripts.gmail_oauth --login
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="0" echo Mo lai 04-Agent-Gmail.cmd de agent nap quyen moi.
pause
exit /b %RESULT%
