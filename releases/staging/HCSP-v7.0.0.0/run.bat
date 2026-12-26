@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" goto :need_setup
".venv\Scripts\python.exe" -c "import PySide6" >nul 2>nul
if errorlevel 1 goto :need_setup
if not exist "app\main.py" (
    echo [问题] 程序文件不完整，请重新解压安装包后再试。
    pause
    exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" -m app.main
if errorlevel 1 (
    echo [问题] 启动失败，请改用 run_console.bat 查看提示。
    pause
)
exit /b 0

:need_setup
echo.
echo 这是第一次使用，或组件不完整，需要先完成安装。
echo 即将打开安装向导（setup.bat）...
echo.
call setup.bat
exit /b 0
