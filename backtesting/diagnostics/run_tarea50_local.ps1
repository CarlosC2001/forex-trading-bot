param(
    [string]$ReplayReportPath = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# Run from the Windows desktop session that already contains the authorized
# terminal. This wrapper never starts, terminates, or switches MetaTrader 5.
$terminalProcesses = @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue)
if ($terminalProcesses.Count -ne 1) {
    Write-Output "BLOCKED: expected exactly one already-running terminal64.exe; found $($terminalProcesses.Count). No MT5 API call was made."
    exit 2
}

$currentSession = (Get-Process -Id $PID).SessionId
$terminal = $terminalProcesses[0]
if ($terminal.SessionId -ne $currentSession) {
    Write-Output 'BLOCKED: terminal64.exe is in another Windows session. Run this from the desktop session containing MT5. No MT5 API call was made.'
    exit 3
}
if ([string]::IsNullOrWhiteSpace($terminal.Path) -or -not (Test-Path -LiteralPath $terminal.Path)) {
    Write-Output 'BLOCKED: could not resolve the existing terminal executable. No MT5 API call was made.'
    exit 4
}

$python = 'C:\Users\carlo\AppData\Local\Programs\Python\Python310\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Output 'BLOCKED: the validated Python 3.10 interpreter is unavailable. No MT5 API call was made.'
    exit 5
}

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$diagnosticScript = Join-Path $PSScriptRoot 'tarea50_tick_compare.py'
$runRoot = Join-Path $PSScriptRoot 'tarea50_runs'
if ($ReplayReportPath) {
    if (-not (Test-Path -LiteralPath $ReplayReportPath -PathType Leaf)) {
        Write-Output 'BLOCKED: replay report does not exist. No MT5 API call was made.'
        exit 7
    }
    $resolvedReplayReport = (Resolve-Path -LiteralPath $ReplayReportPath).Path
    $runRootFull = [IO.Path]::GetFullPath($runRoot).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    if (-not $resolvedReplayReport.StartsWith($runRootFull, [StringComparison]::OrdinalIgnoreCase)) {
        Write-Output 'BLOCKED: replay report must be under backtesting\diagnostics\tarea50_runs. No MT5 API call was made.'
        exit 8
    }
} else {
    $resolvedReplayReport = ''
}
$runId = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') + '_' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
$runDirectory = Join-Path $runRoot $runId
New-Item -ItemType Directory -Path $runDirectory -Force | Out-Null
$stdoutFile = Join-Path $runDirectory 'stdout.txt'
$stderrFile = Join-Path $runDirectory 'stderr.txt'

try {
    $env:TAREA50_PROJECT_ROOT = $projectRoot
    $env:TAREA50_EXISTING_TERMINAL_PATH = $terminal.Path
    $env:TAREA50_OUTPUT_DIR = $runDirectory
    $env:TAREA50_REPLAY_REPORT_PATH = $resolvedReplayReport
    $arguments = '-u "' + $diagnosticScript + '"'
    $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $projectRoot `
        -PassThru -WindowStyle Hidden -RedirectStandardOutput $stdoutFile -RedirectStandardError $stderrFile

    $watch = [Diagnostics.Stopwatch]::StartNew()
    $limitReason = $null
    while (-not $process.HasExited) {
        Start-Sleep -Milliseconds 250
        $process.Refresh()
        if ($process.HasExited) { break }
        if ($watch.Elapsed.TotalSeconds -ge 90) {
            $limitReason = '90-second timeout'
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            break
        }
        try {
            if ($process.WorkingSet64 -gt 512MB) {
                $limitReason = '512-MiB memory limit'
                Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
                break
            }
        } catch {
            if (-not $process.HasExited) { throw }
        }
    }

    if ($limitReason) {
        Write-Output "BLOCKED: Python diagnostic stopped at $limitReason. Only the helper process was stopped; terminal64.exe was left running. No automatic retry was made."
        if (Test-Path -LiteralPath $stderrFile) { Get-Content -LiteralPath $stderrFile }
        if (Test-Path -LiteralPath (Join-Path $runDirectory 'stages.jsonl')) {
            Write-Output 'Last flushed diagnostic stages:'
            Get-Content -LiteralPath (Join-Path $runDirectory 'stages.jsonl')
        }
        Write-Output "Evidence directory: $runDirectory"
        exit 6
    }

    $process.WaitForExit()
    if (Test-Path -LiteralPath $stderrFile) { Get-Content -LiteralPath $stderrFile }
    if (Test-Path -LiteralPath $stdoutFile) { Get-Content -LiteralPath $stdoutFile }
    Write-Output "Evidence directory: $runDirectory"
    exit $process.ExitCode
}
finally {
    Remove-Item Env:\TAREA50_PROJECT_ROOT -ErrorAction SilentlyContinue
    Remove-Item Env:\TAREA50_EXISTING_TERMINAL_PATH -ErrorAction SilentlyContinue
    Remove-Item Env:\TAREA50_OUTPUT_DIR -ErrorAction SilentlyContinue
    Remove-Item Env:\TAREA50_REPLAY_REPORT_PATH -ErrorAction SilentlyContinue
}
