# 4.5.0, Lot 7: what THIS Windows can run from the Task Scheduler, measured before anything of the product is installed.
# Called first by .github/workflows/windows-task.yml. It uses the cmdlets of Windows, not our COM code: when the two
# disagree, the fault is ours. It never fails: each measure is a line starting with L7-DIAGNOSTIC.
param([string]$Work = (Join-Path $env:RUNNER_TEMP 'l7-probe'))
$ErrorActionPreference = 'Continue'
function Say([string]$Name, $Value) { 'L7-DIAGNOSTIC ' + (@{ measure = $Name; value = $Value } | ConvertTo-Json -Compress -Depth 5) }
function Try-It([scriptblock]$Block) {
  try { & $Block } catch { 'error ' + $_.Exception.GetType().Name + (' 0x{0:x8}' -f $_.Exception.HResult) + ' ' + $_.Exception.Message.Trim() }
}
Say 'system' (Try-It { $os = Get-CimInstance Win32_OperatingSystem; "$($os.Caption) $($os.Version)" })
Say 'session_of_this_process' ([System.Diagnostics.Process]::GetCurrentProcess().SessionId)
Say 'user_interactive' ([Environment]::UserInteractive)
Say 'query_session' ((& "$env:SystemRoot\System32\query.exe" session 2>&1 | Out-String).Trim())
Say 'uac_enabled' (Try-It { (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System').EnableLUA })
Say 'scheduler_service' (Try-It { $s = Get-Service Schedule; "$($s.Status) $($s.StartType)" })
# 2 interactive, 3 network, 4 batch, 5 service, 10 remote interactive
Say 'logon_sessions' @(Try-It { Get-CimInstance Win32_LogonSession | ForEach-Object { "$($_.LogonType) $($_.AuthenticationPackage)" } })
'L7-DIAGNOSTIC token (groups: S-1-5-4 is INTERACTIVE, S-1-5-3 BATCH, S-1-5-6 SERVICE; privileges; integrity level)'
& "$env:SystemRoot\System32\whoami.exe" /all
& "$env:SystemRoot\System32\wevtutil.exe" set-log 'Microsoft-Windows-TaskScheduler/Operational' /enabled:true
Say 'operational_log_enabled' ($LASTEXITCODE -eq 0)

New-Item -ItemType Directory -Force $Work | Out-Null
foreach ($logon in 'Interactive', 'S4U') {
  $name = 'mos-probe-' + $logon
  $mark = Join-Path $Work ($logon + '.txt')
  $facts = [ordered]@{ logon = $logon; registered = $null; started = $null; ran = $false; session = $null; state = $null; last_result = $null }
  $facts.registered = Try-It {
    $inner = "[IO.File]::WriteAllText('$mark', [string][Diagnostics.Process]::GetCurrentProcess().SessionId); exit 7"
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
      -Argument ('-NoProfile -EncodedCommand ' + [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner)))
    $who = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $principal = New-ScheduledTaskPrincipal -UserId $who -LogonType $logon -RunLevel Limited
    Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -ErrorAction Stop | Out-Null
    'yes'
  }
  if ($facts.registered -eq 'yes') {
    $facts.started = Try-It { Start-ScheduledTask -TaskName $name -ErrorAction Stop; 'yes' }
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-Path $mark) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    Start-Sleep -Seconds 2
    if (Test-Path $mark) { $facts.ran = $true; $facts.session = Get-Content $mark }
    $facts.state = Try-It { [string](Get-ScheduledTask -TaskName $name -ErrorAction Stop).State }
    $facts.last_result = Try-It { '0x{0:x8}' -f (Get-ScheduledTaskInfo -TaskName $name -ErrorAction Stop).LastTaskResult }
    Try-It { Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction Stop }
  }
  Say 'windows_cmdlets_probe' $facts
}
exit 0
