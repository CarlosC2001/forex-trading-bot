[CmdletBinding(DefaultParameterSetName='Default')]
param(
    [Parameter(ParameterSetName='MissingOnly')][switch]$Task58MissingOnly,
    [Parameter(ParameterSetName='Shadow')][switch]$Task60Shadow,
    [Parameter(ParameterSetName='Economics')][switch]$Task63Economics,
    [Parameter(ParameterSetName='Preflight')][switch]$Task66Preflight,
    [Parameter(ParameterSetName='Watch',Mandatory=$true)][switch]$Task61Watch,
    [Parameter(ParameterSetName='Watch')][ValidateRange(1,240)][int]$WatchMinutes = 60
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'tarea54_launcher_helpers.ps1')
$terminals = @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue)
try {
    $terminal = Select-Tarea54Terminal -Terminals $terminals -SessionId (Get-Process -Id $PID).SessionId
    $terminalPath = $terminal.Path
    $terminalStarted = $terminal.StartTime.ToUniversalTime().ToFileTimeUtc()
} catch {
    Write-Output ('Terminal no verificado. ' + $_.Exception.Message)
    exit 2
}
$python = 'C:\Users\carlo\AppData\Local\Programs\Python\Python310\python.exe'
if (-not $terminalPath -or -not (Test-Path -LiteralPath $terminalPath -PathType Leaf) -or
    -not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Output 'No se pudo verificar la ruta del terminal abierto o de Python 3.10.'
    exit 2
}
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$runId = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') + '_' + [Guid]::NewGuid().ToString('N')
$runRoot = if ($Task66Preflight) { 'tarea66_runs' } elseif ($Task63Economics) { 'tarea63_runs' } elseif ($Task60Shadow -or $Task61Watch) { 'tarea60_runs' } elseif ($Task58MissingOnly) { 'tarea58_runs' } else { 'tarea54_runs' }
if ($Task61Watch) { $runId = 'watch_' + $runId }
$out = Join-Path (Join-Path $PSScriptRoot $runRoot) $runId
New-Item -ItemType Directory -Path $out | Out-Null
$stopMarker = Join-Path $out 'stop.request'
$maxSeconds = if ($Task61Watch) { ($WatchMinutes * 60) + 30 } else { 90 }
$pollMilliseconds = if ($Task61Watch) { 500 } else { 100 }
if ($Task61Watch) {
    Write-Host "Seguimiento Shadow en $out"
    Write-Host "Para parar, pulse Ctrl+C o cree el archivo $stopMarker"
}
$oldTerminal = $env:TAREA54_EXISTING_TERMINAL
$oldTerminalPid = $env:TAREA54_EXISTING_TERMINAL_PID
$oldTerminalStart = $env:TAREA54_EXISTING_TERMINAL_START
$oldOutput = $env:TAREA54_OUTPUT
$process = $null
$reason = $null
$helperStopped = $null
$watch = [Diagnostics.Stopwatch]::StartNew()
try {
    $terminal.Refresh()
    if ($terminal.HasExited) { throw 'El terminal se cerró antes de iniciar el auxiliar.' }
    $env:TAREA54_EXISTING_TERMINAL = $terminalPath
    $env:TAREA54_EXISTING_TERMINAL_PID = [string]$terminal.Id
    $env:TAREA54_EXISTING_TERMINAL_START = [string]$terminalStarted
    $env:TAREA54_OUTPUT = $out
    $arguments = '-u -B -m backtesting.diagnostics.tarea54_readonly'
    if ($Task58MissingOnly) { $arguments += ' --task58-missing-only' }
    if ($Task60Shadow) { $arguments += ' --task60-shadow' }
    if ($Task63Economics) { $arguments += ' --task63-economics' }
    if ($Task66Preflight) { $arguments += ' --task66-preflight' }
    if ($Task61Watch) { $arguments += " --task61-watch $WatchMinutes" }
    $process = Start-Process -FilePath $python -ArgumentList $arguments `
        -WorkingDirectory $project -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $out 'stdout.txt') -RedirectStandardError (Join-Path $out 'stderr.txt')
    # Poll the helper only. Python additionally caps rows and serialized reports.
    while (-not $process.HasExited) {
        $terminal.Refresh()
        $process.Refresh()
        if ($process.HasExited) { break }
        $bytes = (Get-ChildItem -LiteralPath $out -File | Measure-Object -Property Length -Sum).Sum
        $reason = Get-Tarea54StopReason -Auxiliary $process -Terminal $terminal -ElapsedSeconds $watch.Elapsed.TotalSeconds -OutputBytes $bytes -MaxSeconds $maxSeconds
        if ($reason) { break }
        Start-Sleep -Milliseconds $pollMilliseconds
    }
} catch {
    $reason = 'supervisor_error'
    Write-Output $_.Exception.Message
} finally {
    try {
        if ($process -and -not $process.HasExited) {
            try {
                if ($Task61Watch -and -not $reason) {
                    [System.IO.File]::WriteAllText($stopMarker, 'stop')
                    $null = $process.WaitForExit(8000)
                }
            } finally {
                $helperStopped = Stop-Tarea54Auxiliary -Auxiliary $process -TerminalId $terminal.Id
            }
        }
    } finally {
        $env:TAREA54_EXISTING_TERMINAL = $oldTerminal
        $env:TAREA54_EXISTING_TERMINAL_PID = $oldTerminalPid
        $env:TAREA54_EXISTING_TERMINAL_START = $oldTerminalStart
        $env:TAREA54_OUTPUT = $oldOutput
    }
}
Write-Output $out
if ($reason) {
    [ordered]@{ status = $reason; elapsed_seconds = $watch.Elapsed.TotalSeconds; auxiliary_stop_confirmed = $helperStopped } |
        ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $out 'supervisor.json') -Encoding UTF8
    Write-Output "Diagnóstico interrumpido por $reason. Consulte las etapas y los informes ya guardados."
    exit 6
}
$process.WaitForExit()
$summaryPath = Join-Path $out 'summary.json'
if ($process.ExitCode -ne 0 -and (Test-Path -LiteralPath $summaryPath -PathType Leaf)) {
    Get-Content -LiteralPath $summaryPath
}
exit $process.ExitCode
