@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 先开打包好的新版（如果还没换到位，dist-new 里就是新版）
if exist "dist-new\DSP蓝图库\DSP蓝图库.exe" (
  start "" "dist-new\DSP蓝图库\DSP蓝图库.exe"
  exit /b 0
)
if exist "dist\DSP蓝图库\DSP蓝图库.exe" (
  start "" "dist\DSP蓝图库\DSP蓝图库.exe"
  exit /b 0
)
rem 没有 exe 就走源码
where python >nul 2>nul
if errorlevel 1 (
  echo 找不到 Python。先装 Python 3.10 以上，再装 PySide6：python -m pip install PySide6-Essentials
  pause
  exit /b 1
)
python -c "import PySide6" >nul 2>nul
if errorlevel 1 (
  echo 桌面界面要用 PySide6，先装一下：python -m pip install PySide6-Essentials
  pause
  exit /b 1
)
start "" pythonw -m dspm.desktop
