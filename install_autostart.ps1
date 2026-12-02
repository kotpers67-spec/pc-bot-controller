$TaskName = "TelegramPCController"
$ProjectDir = $PSScriptRoot
$PythonExe = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
$ScriptPath = Join-Path $ProjectDir "src\main.py"
$VbsPath = Join-Path $ProjectDir "start_background.vbs"
Write-Host "Configuring autostart for Antigravity Telegram Bot..." -ForegroundColor Cyan
if (-not (Test-Path $PythonExe)) {
    Write-Host "Error: pythonw.exe not found at $PythonExe" -ForegroundColor Red
    exit 1
}
$Action = New-ScheduledTaskAction -Execute $PythonExe -Argument "`"$ScriptPath`"" -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Trigger.Delay = "PT15S" # 15 seconds delay to allow network & services to initialize
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal | Out-Null
Write-Host "[OK] Task '$TaskName' registered in Task Scheduler (with 15s boot delay & auto-restart)!" -ForegroundColor Green
$StartupFolder = [System.Environment]::GetFolderPath('Startup')
$ShortcutPath = Join-Path $StartupFolder "TelegramPCController.lnk"
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = "`"$VbsPath`""
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = "Antigravity Telegram Remote Controller Background Runner"
$Shortcut.Save()
Write-Host "[OK] Redundant startup shortcut created at: $ShortcutPath" -ForegroundColor Green
Start-ScheduledTask -TaskName $TaskName
Write-Host "[OK] Bot initiated via Task Scheduler!" -ForegroundColor Green
