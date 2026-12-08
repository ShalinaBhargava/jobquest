<#
    Registers JobQuest as a Scheduled Task that starts at logon.

        powershell -ExecutionPolicy Bypass -File tools\install_autostart.ps1

    Remove it again with:

        Unregister-ScheduledTask -TaskName JobQuest -Confirm:$false

    Two things here are load-bearing rather than taste:

      * The task runs ONLY when this user is logged on, in the interactive session. The
        watcher reads the foreground window through user32, which does not exist in
        session 0 - "run whether the user is logged on or not" would start the server
        successfully and then silently track nothing.

      * pythonw.exe, not python.exe, so no console window lives in the taskbar forever.
        pythonw has no stderr at all, which is why the task passes --log-file: without it
        a crash would leave no trace anywhere.
#>

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'

if (-not (Test-Path $pythonw)) {
    throw "pythonw.exe not found at $pythonw - run install.ps1 first."
}

$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument 'run.py --log-file jobquest.log' -WorkingDirectory $root

# 40s of slack so Wi-Fi is actually up before the first calendar/mail sync fires.
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$trigger.Delay = 'PT40S'

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName 'JobQuest' -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal `
    -Description 'Starts the JobQuest dashboard, watcher and scheduler at logon.' `
    -Force | Out-Null

Write-Host "Registered scheduled task 'JobQuest'." -ForegroundColor Green
Write-Host "  Runs : $pythonw run.py --log-file jobquest.log"
Write-Host "  Log  : $(Join-Path $root 'data\jobquest.log')"
Write-Host ""
Write-Host "Start it now without logging out:  Start-ScheduledTask -TaskName JobQuest" -ForegroundColor Cyan
