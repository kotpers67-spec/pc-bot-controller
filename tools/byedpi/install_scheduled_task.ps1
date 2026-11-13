# Registers TelegramLocalProxy Scheduled Task in Windows
$TaskName = "TelegramLocalProxy"
$Action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"F:\Projects\telegram-pc-controller\tools\byedpi\start_byedpi_hidden.vbs`"" -WorkingDirectory "F:\Projects\telegram-pc-controller\tools\byedpi"
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

try {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Runs ByeDPI standalone SOCKS5 proxy on port 10800 for Telegram Bot 24/7" | Out-Null
    Write-Output "SUCCESS: Scheduled Task $TaskName registered successfully."
} catch {
    Write-Error "Failed to register scheduled task: $_"
}
