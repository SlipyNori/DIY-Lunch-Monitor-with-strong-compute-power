# Registers the dock agent to start at logon.
#   -ServerArg passes arguments through to the server, e.g.
#   powershell -File install_autostart.ps1 -ServerArg "--trigger-method","manual"
param(
    [string]$RepoPath = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path,
    [string[]]$ServerArg = @(),
    [switch]$Uninstall
)
$TaskName = "DIY Launch Monitor Agent"
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed task '$TaskName'."
    return
}
$AgentArgs = ($ServerArg | ForEach-Object { "`"--server-arg=$_`"" }) -join " "
$action = New-ScheduledTaskAction -Execute "uv" `
    -Argument "run --extra agent --directory `"$RepoPath`" python -m diylm.agent $AgentArgs" `
    -WorkingDirectory $RepoPath
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -User $env:USERNAME -Force | Out-Null
Write-Host "Registered task '$TaskName' (runs at logon from $RepoPath)."
