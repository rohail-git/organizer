<#
.SYNOPSIS
    Creates a Desktop shortcut (.lnk) pointing to "Start Character Sort App.bat".
#>
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$targetBat = Join-Path $repoRoot "Start Character Sort App.bat"
if (-not (Test-Path -LiteralPath $targetBat)) {
    Write-Error "Could not find $targetBat"
    exit 1
}

$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "Character Sort App.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $targetBat
$shortcut.WorkingDirectory = $repoRoot
$shortcut.Description = "Start Character Sort App companion server and open in browser"
$shortcut.Save()

Write-Output "Created Desktop shortcut: $shortcutPath"
