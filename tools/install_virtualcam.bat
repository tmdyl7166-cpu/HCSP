@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  内置虚拟摄像头安装（当前用户，无需管理员）
echo  设备名固定为 OBS Virtual Camera（兼容标识，不必安装 OBS）
echo  模块来源：OBS Studio 33.0.3（GPL-2.0）
echo ============================================
echo.
echo 如需让本机所有用户/所有桌面应用都可见，请用管理员身份运行：
echo   .venv\Scripts\python.exe -m tools.install_virtualcam --all-users
echo.
if not exist ".venv\Scripts\python.exe" (
  echo [错误] 还没有运行 setup.bat 准备环境。
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m tools.install_virtualcam
echo.
pause
