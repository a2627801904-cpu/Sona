@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
set "PYW=.venv\Scripts\pythonw.exe"

if not exist "%PY%" (
    echo [声映 Sona] 未找到独立虚拟环境 .venv，请先双击运行 install.bat 完成安装。
    pause
    exit /b 1
)

if not exist "config.yaml" (
    copy /y "config.example.yaml" "config.yaml" >nul
    echo [声映 Sona] 已从 config.example.yaml 生成本地 config.yaml
)

if "%~1"=="" if exist "%~dp0sona.exe" (
    start "" "%~dp0sona.exe"
    exit /b 0
)

if "%~1"=="" if exist "%~dp0launch_silent.vbs" (
    start "" wscript.exe //nologo "%~dp0launch_silent.vbs"
    exit /b 0
)

if "%~1"=="" if exist "%PYW%" (
    start "" "%PYW%" -m app.main
    exit /b 0
)

"%PY%" -m app.main %*
if errorlevel 1 (
    echo.
    echo [声映 Sona] 程序异常退出（错误码 %errorlevel%），请查看 logs 目录下的日志。
    pause
)
endlocal
