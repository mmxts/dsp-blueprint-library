# 重新打包桌面程序（在项目根目录下运行这个脚本）
# 需要：python -m pip install PySide6-Essentials pyinstaller
# 注意：不直接往 dist 打！PyInstaller --noconfirm 会删掉 dist\DSP蓝图库 整个目录，
# 连里面的用户数据 data\ 一起清（2026-12-18 已经吃过一次亏）。
# 现在先打到 dist-build，再用 robocopy /MIR /XD data 覆盖 dist，data 留着不动。
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

if (Get-Process -Name "DSP蓝图库" -ErrorAction SilentlyContinue) {
  throw "DSP蓝图库 还开着，先把窗口关掉再打包（exe 被占用覆盖不了）。"
}

python -m PyInstaller --noconfirm --clean --windowed --name "DSP蓝图库" `
  --icon "assets\app.ico" --add-data "dspm\mod\DSPMDysonApply.dll;dspm\mod" `
  --add-data "assets;assets" `
  --distpath dist-build --workpath build run_desktop.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败（exit $LASTEXITCODE）" }

if (Test-Path "dist\DSP蓝图库\data") {
  $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
  New-Item -ItemType Directory -Force "backups" | Out-Null
  Copy-Item -Recurse "dist\DSP蓝图库\data" "backups\data-before-build-$stamp"
  Write-Host "用户数据已备份：backups\data-before-build-$stamp"
}

& robocopy "dist-build\DSP蓝图库" "dist\DSP蓝图库" /MIR /XD data /NFL /NDL /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy 失败（exit $LASTEXITCODE），dist 可能没更新好。" }
Remove-Item -Recurse -Force dist-build, build -ErrorAction SilentlyContinue
Write-Host "打包完了：dist\DSP蓝图库\DSP蓝图库.exe（data 没动）"
exit 0
