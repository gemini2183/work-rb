# Wrapper for Task Scheduler: one offline-calls upload run (gads_offline_unique_calls.py), then exit. Pattern: run_clarity_daily.ps1.
# Usage: powershell -NoProfile -File run_offline_calls.ps1 -CustomerId <id> -ClientFolder <folder> [-Days 90] [-UniqueRule window]
#        [-WindowDays 60] [-Recover visits] [-RepeatFallback [-FallbackAfterAdsCall]] [-HistoryFrom yyyy-MM-dd]
#        [-Streams calls,static] [-Execute]
# -Streams: calls|forms|static, comma separated, no spaces; passed as --streams. Empty (default) = --streams is not added.
#        Use with powershell -File (as Task Scheduler does). From an interactive PowerShell quote it: -Streams 'calls,static'.
# WITHOUT -Execute nothing is sent (validateOnly): safe to test the task by hand.
# Script output goes to Scripts\logs\offline_calls_<ClientFolder>.log (gitignored, rotated at 1 MB); exit code is passed to the task
# (Task Scheduler "Last Run Result": 0 = ok). Keys are read by the python script from its configs, nothing secret here.
# Telegram alert (job_alert.py), on by default: upload exit code != 0 -> alert; exit 0 of a real run -> read-only check of
# earlier batches (--status), alert on FAILED / unusual rejection reasons. Messages are SENT only with -Execute; otherwise the
# text is just written to <log name>_alert.log. The alert step never changes the exit code of the upload.
#   -NoAlert       skip the alert step completely
#   -AlertDryRun   run the alert step but send nothing (also runs the batch check without -Execute)
#   -LogPath       testing only: other log file (alert log and state are created next to it)
# ASCII-only on purpose (PowerShell 5.1).
param(
    [Parameter(Mandatory = $true)][ValidatePattern('^[0-9-]+$')][string]$CustomerId,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_]+$')][string]$ClientFolder,
    [int]$Days = 90,
    [ValidateSet('ringostat', 'window')][string]$UniqueRule = 'window',
    [int]$WindowDays = 60,
    [ValidatePattern('^[a-z,]*$')][string]$Recover = '',
    [switch]$RepeatFallback,          # excludes windows with an earlier call-from-ads call (python default)
    [switch]$FallbackAfterAdsCall,    # turns that exclusion off; only with -RepeatFallback
    [ValidatePattern('^(\d{4}-\d{2}-\d{2})?$')][string]$HistoryFrom = '',
    [ValidatePattern('^((calls|forms|static)(,(calls|forms|static))*)?$', Options = 'None')][string]$Streams = '',
    [switch]$Execute,
    [switch]$NoAlert,
    [switch]$AlertDryRun,
    [ValidatePattern('^[^"]*$')][string]$LogPath = ''
)

$python = 'D:\Programs\Python\python.exe'
$root   = $PSScriptRoot
$logDir = Join-Path $root 'logs'
$log    = Join-Path $logDir ("offline_calls_{0}.log" -f $ClientFolder)
if ($LogPath) {
    if (-not [IO.Path]::IsPathRooted($LogPath)) { $LogPath = Join-Path $root $LogPath }
    $log    = $LogPath
    $logDir = Split-Path -Parent $log
}
$alertLog = Join-Path $logDir ([IO.Path]::GetFileNameWithoutExtension($log) + '_alert.log')

Set-Location $root
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 1MB)) { Move-Item -Force $log "$log.old" }

function Write-Log([string]$msg) {
    try { Add-Content -Path $log -Value ("[{0}] {1}" -f (Get-Date -Format 's'), $msg) -Encoding ASCII -ErrorAction Stop } catch { }
}

$argList = "--customer-id $CustomerId --client-folder $ClientFolder --upload --days $Days --unique-rule $UniqueRule --window-days $WindowDays"
if ($Recover)        { $argList += " --recover $Recover" }
if ($RepeatFallback) { $argList += " --repeat-fallback" }
if ($FallbackAfterAdsCall) { $argList += " --fallback-after-ads-call" }
if ($HistoryFrom)    { $argList += " --history-from $HistoryFrom" }
if ($Streams)        { $argList += " --streams $Streams" }
if ($Execute)       { $argList += " --execute" }

Write-Log "start gads_offline_unique_calls.py $argList"
# cmd handles redirection, so Python's UTF-8 output is written to the log as is
& cmd.exe /c "`"$python`" -u gads_offline_unique_calls.py $argList >> `"$log`" 2>&1"
$code = $LASTEXITCODE
Write-Log "exit $code"

# Alert step. $code is already taken and everything here is inside try, so it cannot change the result of the upload.
# Time is limited inside job_alert.py (--timeout-sec, 360 s by default).
function Invoke-Alert([string]$mode, [string]$modeArgs) {
    try {
        if ((Test-Path $alertLog) -and ((Get-Item $alertLog).Length -gt 1MB)) { Move-Item -Force $alertLog "$alertLog.old" }
        $alertArgs = "$mode $modeArgs --client-folder $ClientFolder --log `"$log`""
        if ($Execute -and -not $AlertDryRun) { $alertArgs += " --execute" }
        & cmd.exe /c "`"$python`" -u job_alert.py $alertArgs >> `"$alertLog`" 2>&1"
        Write-Log "alert $mode rc=$LASTEXITCODE"
    } catch {
        Write-Log "alert $mode failed to start"
    }
}

if (-not $NoAlert) {
    if ($code -ne 0) { Invoke-Alert 'exit' "--exit-code=$([int]$code)" }
    elseif ($Execute -or $AlertDryRun) { Invoke-Alert 'status' "--customer-id $CustomerId" }
}
exit $code
