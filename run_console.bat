@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 夜灵 AI Face Studio - 调试窗口

if not exist ".venv\Scripts\python.exe" (
    echo 还没有完成安装，正在打开安装向导...
    call setup.bat
    exit /b 0
)
".venv\Scripts\python.exe" -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo 组件不完整，正在打开安装向导...
    call setup.bat
    exit /b 0
)

echo 正在启动，若出现红字提示请截图反馈...
echo.
".venv\Scripts\python.exe" -m app.main
echo.
echo 程序已退出，按任意键关闭窗口。
pause >nul
