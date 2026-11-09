# Register Antigravity Telegram Remote Controller in Windows Task Scheduler
$TaskName = "TelegramPCController"
$ProjectDir = "F:\Projects\antigravity-tg-bot"
$PythonExe = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
$ScriptPath = Join-Path $ProjectDir "src\main.py"

Write-Host "Updating Windows Task: $TaskName to new Antigravity bot..." -ForegroundColor Cyan

if (-not (Test-Path $PythonExe)) {
    Write-Host "Error: pythonw.exe not found at $PythonExe" -ForegroundColor Red
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $PythonExe -Argument "`"$ScriptPath`"" -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal | Out-Null

Write-Host "[OK] Task '$TaskName' registered successfully for F:\Projects\antigravity-tg-bot!" -ForegroundColor Green
