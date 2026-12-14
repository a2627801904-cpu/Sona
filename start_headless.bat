@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [声映 Sona] 未找到独立虚拟环境 .venv，请先双击运行 install.bat 完成安装。
    pause
    exit /b 1
)

if not exist "config.yaml" (
    copy /y "config.example.yaml" "config.yaml" >nul
    echo [声映 Sona] 已从 config.example.yaml 生成本地 config.yaml
)

echo [声映 Sona] 后台模式启动：仅开启语音听译引擎与 Web 副屏服务，不显示桌面浮窗
"%PY%" -m app.main --headless %*
if errorlevel 1 (
    echo.
    echo [声映 Sona] 服务异常退出（错误码 %errorlevel%），请查看 logs 目录下的日志。
    pause
)
endlocal
