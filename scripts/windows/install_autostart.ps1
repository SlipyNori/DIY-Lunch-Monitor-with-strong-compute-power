param(
    [string]$RepoPath = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path,
    [switch]$Uninstall
)
$TaskName = "DIY Launch Monitor Agent"
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed task '$TaskName'."
    return
}
$action = New-ScheduledTaskAction -Execute "uv" `
    -Argument "run --directory `"$RepoPath`" python -m diylm.agent" `
    -WorkingDirectory $RepoPath
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -User $env:USERNAME -Force | Out-Null
Write-Host "Registered task '$TaskName' (runs at logon from $RepoPath)."
