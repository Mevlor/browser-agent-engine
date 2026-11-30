# 创建桌面快捷方式：双击即可启动 Browser Agent Engine 托盘（含服务）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\install-shortcut.ps1

$root = Split-Path -Parent $PSScriptRoot
$desktop = [Environment]::GetFolderPath('Desktop')
$target = Join-Path $root 'Start-Engine.bat'
$icon = Join-Path $root 'assets\icon.ico'

if (-not (Test-Path $target)) {
    Write-Host "[FAIL] 找不到 $target"
    exit 1
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $desktop 'Browser Agent Engine.lnk'))
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = $icon
$shortcut.Description = 'Browser Agent Engine 托盘启动器'
$shortcut.Save()

Write-Host "[OK] 已创建桌面快捷方式：$desktop\Browser Agent Engine.lnk"
Write-Host "双击它即可启动服务；托盘图标右下角绿色圆点表示服务正在运行。"
