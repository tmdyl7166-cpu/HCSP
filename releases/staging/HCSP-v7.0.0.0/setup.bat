@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 夜灵 AI Face Studio - 安装向导

echo ============================================================
echo            夜灵 AI Face Studio  安装向导
echo   全程中文提示，遇到问题会告诉你该怎么处理
echo ============================================================
echo.

rem ---------- 1. 检查 Python ----------
set "PY="
py -3 -c "import sys;sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys;sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)

if defined PY goto :have_python

echo [提示] 这台电脑还没有安装 Python，正在尝试自动安装（约 1-3 分钟）...
where winget >nul 2>nul
if errorlevel 1 goto :no_winget
winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    goto :have_python
)
py -3 -c "import sys;sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY=py -3"
    goto :have_python
)
goto :no_winget

:no_winget
echo.
echo [需要你操作] 请打开 https://www.python.org/downloads/windows/
echo              下载 “Windows installer (64-bit)” 安装，安装时勾选
echo              “Add python.exe to PATH”，完成后重新双击 setup.bat。
echo.
pause
exit /b 1

:have_python
echo [1/4] Python 已就绪：%PY%
echo.

rem ---------- 2. 创建独立运行环境 ----------
if exist ".venv\Scripts\python.exe" (
    echo [2/4] 已存在独立运行环境，跳过创建。
) else (
    echo [2/4] 正在创建独立运行环境（不会影响电脑里其它软件）...
    %PY% -m venv .venv
    if not exist ".venv\Scripts\python.exe" (
        echo [失败] 运行环境创建失败，请确认磁盘空间充足后重试。
        pause
        exit /b 1
    )
)

rem 校验 64 位 Python（32 位无法运行随包 ONNX 运行时）
".venv\Scripts\python.exe" -c "import struct,sys; sys.exit(0 if struct.calcsize('P')==8 else 1)"
if errorlevel 1 (
    echo [失败] 需要 64 位 Python 3.10+，检测到 32 位环境。请安装 64 位 Python 后重试。
    pause
    exit /b 1
)
echo.

rem ---------- 3. 安装组件 ----------
echo [3/4] 正在安装界面、图像处理与 AI 运算组件（首次约 3-8 分钟）...
".venv\Scripts\python.exe" -m pip install --upgrade pip --disable-pip-version-check -q
if errorlevel 1 (
    echo [失败] pip 升级失败，请检查网络后重新运行 setup.bat。
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check --timeout 120
if errorlevel 1 (
    echo [重试] 网络较慢，正在切换备用下载线路...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check --timeout 120 -i https://pypi.tuna.tsinghua.edu.cn/simple
)
if errorlevel 1 (
    echo [失败] 组件安装失败。请检查网络后重新运行 setup.bat。
    pause
    exit /b 1
)

rem 核验关键运行依赖可真实导入（缺失即中断，不伪装安装成功）
".venv\Scripts\python.exe" -c "import PySide6, cv2, numpy, onnxruntime, imageio_ffmpeg; print('核心依赖导入正常')"
if errorlevel 1 (
    echo [失败] 关键依赖导入异常，请把上方红字反馈后重新运行 setup.bat。
    pause
    exit /b 1
)
echo.

rem ---------- 4. 下载 AI 模型 ----------
echo [4/4] AI 模型说明：
echo     · 人脸定位模型约 0.2 MB（必需，几秒完成）
echo     · 换脸与人脸特征模型约 0.7 GB（可选，网络慢时可稍后再装）
echo.
set "MODEL_FAIL=0"
choice /c YN /n /t 15 /d Y /m "现在下载换脸模型吗？[Y=现在下载 / N=稍后在软件里下载] "
if errorlevel 2 (
    echo 已跳过。进入软件后可在「设置 - 模型管理」里一键安装。
    ".venv\Scripts\python.exe" -m tools.model_management.fetch_models
    if errorlevel 1 set "MODEL_FAIL=1"
) else (
    ".venv\Scripts\python.exe" -m tools.model_management.fetch_models --all
    if errorlevel 1 set "MODEL_FAIL=1"
)

echo.
echo ---------- 环境检测 ----------
".venv\Scripts\python.exe" -m tools.diagnostics.environment.env_check
if errorlevel 1 (
    echo.
    echo [失败] 环境检测存在必须修复的问题，请查看上方红字与 Logs\环境检测报告.txt 后重试。
    pause
    exit /b 1
)
echo.
echo ============================================================
if "%MODEL_FAIL%"=="1" (
    echo   注意：运行依赖已安装，但部分 AI 模型未完整下载。
    echo   可进入软件后在「设置 - 模型管理」一键补装，或稍后重跑本向导。
) else (
    echo   安装完成！双击 run.bat 即可启动软件。
)
echo   如果打不开，请双击 run_console.bat，把窗口里的文字反馈给我们。
echo ============================================================
pause
