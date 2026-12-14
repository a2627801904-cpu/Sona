@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" (
    echo.
    echo [声映 Sona] 安装未完全完成（退出码 %RC%），请按上方提示检查环境或模型。
)
echo.
pause
exit /b %RC%
