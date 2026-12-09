@echo off
chcp 65001 >nul
title 声稿 Verbatim Studio - 超长录音多格式书稿转写工作台

cd /d "%~dp0"

REM 将模型权重缓存、pip 缓存与临时文件锁定在当前程序目录（若目录只读，Python 内核会自动回退至 LocalAppData）
if not exist "%~dp0models\hub" mkdir "%~dp0models\hub" 2>nul
if not exist "%~dp0.temp" mkdir "%~dp0.temp" 2>nul
set "HF_HOME=%~dp0models"
set "HF_HUB_CACHE=%~dp0models\hub"
set "HUGGINGFACE_HUB_CACHE=%~dp0models\hub"
set "TEMP=%~dp0.temp"
set "TMP=%~dp0.temp"

REM 快速通道 1：已有就绪的本机虚拟环境 (.venv)
if exist ".venv\Scripts\pythonw.exe" if exist ".venv\.installed" (
    start "" ".venv\Scripts\pythonw.exe" app.py
    exit /b 0
)

REM 快速通道 2：已有就绪的内置便携运行环境 (.runtime)
if exist ".runtime\python\pythonw.exe" if exist ".runtime\.installed" (
    start "" ".runtime\python\pythonw.exe" app.py
    exit /b 0
)

REM 首次运行或环境不完整：调用智能引导脚本自动检测并补装缺失环境
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\bootstrap.ps1"
if errorlevel 1 (
    echo.
    echo [错误] 环境初始化未完成，请根据上方提示排查网络后重新双击 run.bat 重试。
    pause
    exit /b 1
)

if exist ".venv\Scripts\pythonw.exe" if exist ".venv\.installed" (
    start "" ".venv\Scripts\pythonw.exe" app.py
    exit /b 0
)

if exist ".runtime\python\pythonw.exe" if exist ".runtime\.installed" (
    start "" ".runtime\python\pythonw.exe" app.py
    exit /b 0
)

echo [错误] 未找到可启动的 Python 解释器，请检查安装日志。
pause
exit /b 1
