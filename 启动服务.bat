@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ==================================================
echo   BOM 校核系统 v2.0 正在启动...
echo ==================================================

set "PY_CMD="

:: 1. 优先检查同目录便携版 Python (如解压了 python_embed)
if exist "%~dp0python_embed\python.exe" (
    set "PY_CMD=%~dp0python_embed\python.exe"
    goto :run
)

:: 2. 检查 PATH 中的 python (排除 Windows 应用商店空壳)
for /f "delims=" %%i in ('where python 2^>nul') do (
    echo %%i | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        set "PY_CMD=%%i"
        goto :run
    )
)

:: 3. 检查 Windows 自带的 py 启动器
where py >nul 2>&1
if not errorlevel 1 (
    py -3 --version >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=py -3"
        goto :run
    )
)

:: 4. 扫描常见 Python / Anaconda 安装目录
for %%D in (
    "%LOCALAPPDATA%\Python\pythoncore-3.15-64"
    "%LOCALAPPDATA%\Python\pythoncore-3.14-64"
    "%LOCALAPPDATA%\Python\bin"
    "%LOCALAPPDATA%\Programs\Python\Python315"
    "%LOCALAPPDATA%\Programs\Python\Python314"
    "%LOCALAPPDATA%\Programs\Python\Python313"
    "%LOCALAPPDATA%\Programs\Python\Python312"
    "%LOCALAPPDATA%\Programs\Python\Python311"
    "%LOCALAPPDATA%\Programs\Python\Python310"
    "%LOCALAPPDATA%\Programs\Python\Python39"
    "C:\Python313"
    "C:\Python312"
    "C:\Python311"
    "C:\Python310"
    "C:\Python39"
    "C:\Program Files\Python313"
    "C:\Program Files\Python312"
    "C:\Program Files\Python311"
    "C:\Program Files\Python310"
    "%USERPROFILE%\anaconda3"
    "%USERPROFILE%\miniconda3"
    "C:\ProgramData\anaconda3"
    "C:\ProgramData\miniconda3"
) do (
    if exist "%%~D\python.exe" (
        set "PY_CMD=%%~D\python.exe"
        goto :run
    )
)

echo.
echo [错误] 当前电脑未检测到 Python 3 环境，或未加入系统 PATH。
echo.
echo 解决方法（任选其一）：
echo   1. 安装 Python 3.10~3.12（https://www.python.org/downloads/windows/）
echo      安装界面最底部务必勾选 "Add python.exe to PATH"，装完重新双击本脚本。
echo   2. 如公司内网无法上网，可下载官方免安装版 Python (Windows embeddable package)
echo      解压到本目录下的 python_embed 文件夹内，再双击本脚本即可。
echo.
pause
exit /b 1

:run
echo 已检测到 Python: %PY_CMD%
echo 启动后请在浏览器打开: http://127.0.0.1:8765
echo （保持本窗口不要关闭，按 Ctrl+C 可停止服务）
echo.
if "%PY_CMD%"=="py -3" (
    py -3 run_server.py
) else (
    "%PY_CMD%" run_server.py
)
pause
