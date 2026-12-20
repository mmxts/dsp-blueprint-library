# 重新编译戴森球一键应用 BepInEx 插件（csc，.NET Framework 4.x）
# 用法： powershell -File tools\build_mod.ps1  [-GameDir "G:\...\Dyson Sphere Program"]
param([string]$GameDir = "")
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not $GameDir) {
  $found = (& python -c "from dspm.paths import find_game_dir; print(find_game_dir() or '')").Trim()
  if ($found) { $GameDir = $found }
}
if (-not $GameDir -or -not (Test-Path (Join-Path $GameDir 'DSPGAME_Data\Managed\Assembly-CSharp.dll'))) {
  throw "没找到游戏目录。用 -GameDir 指定。"
}

$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw "找不到 .NET Framework 的 csc.exe" }
$managed = Join-Path $GameDir 'DSPGAME_Data\Managed'
$refs = @(
  (Join-Path $GameDir 'BepInEx\core\BepInEx.dll'),
  (Join-Path $managed 'Assembly-CSharp.dll'),
  (Join-Path $managed 'UnityEngine.CoreModule.dll'),
  (Join-Path $managed 'UnityEngine.JSONSerializeModule.dll'),
  (Join-Path $managed 'UnityEngine.dll'),
  (Join-Path $managed 'netstandard.dll')
)
$src = 'mod\DSPMDysonApply\DSPMDysonApply.cs'
$out = 'mod\DSPMDysonApply\DSPMDysonApply.dll'
& $csc /nologo /target:library /out:$out @($refs | ForEach-Object { "/r:$_" }) $src
if ($LASTEXITCODE -ne 0) { throw "csc 编译失败" }
Copy-Item $out 'dspm\mod\DSPMDysonApply.dll' -Force
Write-Host "插件编译好了：$out （已同步 dspm\mod\）"
