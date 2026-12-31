# 本机 Windows 打包脚本（GitHub Actions 的 release.yml 跑的是同一套命令）。
# 用法（仓库根目录）：
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
# 产物：dist\ItemForge-windows-x64.zip，解压后双击 ItemForge\ItemForge.exe
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --quiet --upgrade pip
& $py -m pip install --quiet -r requirements.txt pyinstaller

& $py -m PyInstaller packaging\ItemForge.spec --noconfirm
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

$zip = "dist\ItemForge-windows-x64.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path "dist\ItemForge" -DestinationPath $zip
Write-Host "完成：$zip"
