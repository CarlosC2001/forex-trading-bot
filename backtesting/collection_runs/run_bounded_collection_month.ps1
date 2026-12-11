[CmdletBinding()]
param(
    [string]$StartDate,
    [string]$EndDate,
    [ValidatePattern('^eurusd_[a-z0-9]+_stage$')][string]$StageName,
    [ValidateSet("RatesOnly", "RatesAndTicks")][string]$Mode = "RatesAndTicks",
    [switch]$SelfTestSupervisor
)

function Write-StageRecord {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Operation,
        [Parameter(Mandatory = $true)][string]$State,
        [double]$ElapsedSeconds = 0,
        [Nullable[int]]$RecordsCount = $null,
        [object]$ErrorCode = $null,
        [hashtable]$Extra = @{}
    )
    $record = @{
        timestamp_utc = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ss.fffffffZ", [Globalization.CultureInfo]::InvariantCulture)
        elapsed_seconds = [math]::Round($ElapsedSeconds, 3)
        operation = $Operation
        state = $State
    }
    if ($null -ne $RecordsCount) { $record.records_count = [int]$RecordsCount }
    if ($null -ne $ErrorCode) { $record.error_code = $ErrorCode }
    foreach ($key in $Extra.Keys) { $record[$key] = $Extra[$key] }
    $bytes = [Text.UTF8Encoding]::new($false).GetBytes(($record | ConvertTo-Json -Compress -Depth 8) + [Environment]::NewLine)
    $stream = [IO.FileStream]::new($Path, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite, 4096, [IO.FileOptions]::WriteThrough)
    try {
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    }
    finally { $stream.Dispose() }
}

function Get-LastStageRecord {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $lines = [IO.File]::ReadAllLines($Path, [Text.Encoding]::UTF8)
    $lastSupervisorRecord = $null
    for ($index = $lines.Length - 1; $index -ge 0; $index--) {
        if ([string]::IsNullOrWhiteSpace($lines[$index])) { continue }
        try { $candidate = $lines[$index] | ConvertFrom-Json -ErrorAction Stop }
        catch { continue }
        if ($candidate.source -eq "external_supervisor" -or $candidate.operation -eq "external_supervisor") {
            if ($null -eq $lastSupervisorRecord) { $lastSupervisorRecord = $candidate }
            continue
        }
        return $candidate
    }
    return $lastSupervisorRecord
}

if ($SelfTestSupervisor) {
    $testLog = Join-Path $env:TEMP ("forexbot_stage_supervisor_test_" + [Guid]::NewGuid().ToString("N") + ".jsonl")
    try {
        Write-StageRecord -Path $testLog -Operation "copy_rates_range" -State "started" -ElapsedSeconds 1.25
        $last = Get-LastStageRecord -Path $testLog
        if ($null -eq $last -or $last.operation -ne "copy_rates_range" -or $last.state -ne "started") {
            throw "Supervisor self-test could not recover the last in-flight stage."
        }
        Write-StageRecord -Path $testLog -Operation "external_supervisor" -State "timeout" -ElapsedSeconds 90 `
            -Extra @{ last_stage_operation = $last.operation; last_stage_state = $last.state; termination_scope = "collector_process_only" }
        $testLines = [IO.File]::ReadAllLines($testLog, [Text.Encoding]::UTF8)
        $final = $testLines[$testLines.Length - 1] | ConvertFrom-Json
        if ($final.operation -ne "external_supervisor" -or $final.last_stage_operation -ne "copy_rates_range" -or $final.termination_scope -ne "collector_process_only") {
            throw "Supervisor self-test did not persist the timed-out stage and termination scope."
        }
        Write-Output ($final | ConvertTo-Json -Compress -Depth 8)
    }
    finally {
        if (Test-Path -LiteralPath $testLog) { Remove-Item -LiteralPath $testLog -Force }
    }
    return
}

$ErrorActionPreference = "Stop"
$python = "C:\Users\carlo\AppData\Local\Programs\Python\Python310\python.exe"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$stage = Join-Path $repo (Join-Path "backtesting\collection_runs" $StageName)
$logs = Join-Path $stage "logs"
$null = New-Item -ItemType Directory -Path $logs -Force
$limitBytes = 512MB
$summaryPath = Join-Path $stage "collection_process_limits.csv"

if ([string]::IsNullOrWhiteSpace($StartDate) -or [string]::IsNullOrWhiteSpace($EndDate) -or [string]::IsNullOrWhiteSpace($StageName)) {
    throw "StartDate, EndDate, and StageName are required for a collection run."
}
if (-not (Test-Path -LiteralPath $python)) { throw "Python 3.10 executable not found: $python" }
$firstDate = [datetime]::ParseExact($StartDate, "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
$lastDate = [datetime]::ParseExact($EndDate, "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
if ($lastDate -lt $firstDate) { throw "EndDate must not precede StartDate." }

$dayDate = $firstDate
while ($dayDate -le $lastDate) {
    $day = $dayDate.ToString("yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
    $next = $dayDate.AddDays(1)
    $segment = "day_$day"
    $relativeOutput = "backtesting/collection_runs/$StageName/$segment"
    $absoluteOutput = Join-Path $repo ($relativeOutput -replace "/", "\")
    if (Test-Path -LiteralPath $absoluteOutput) { throw "Output already exists; refusing to repeat or overwrite $segment." }
    if (Test-Path -LiteralPath "$absoluteOutput.partial") { throw "Partial output already exists; refusing to repeat $segment." }

    $arguments = @(
        "-u", "-m", "backtesting.collect_mt5_history",
        "--start", "${day}T00:00:00+00:00",
        "--end", "$($next.ToString('yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture))T00:00:00+00:00",
        "--symbols", "EURUSD",
        "--output-dir", $relativeOutput
    )
    if ($Mode -eq "RatesOnly") { $arguments += "--rates-only" }
    else { $arguments += @("--ticks-chunk-hours", "24") }

    $stdoutPath = Join-Path $logs "$segment.stdout.log"
    $stderrPath = Join-Path $logs "$segment.stderr.log"
    $stageLogPath = Join-Path $logs "$segment.stages.jsonl"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    Write-StageRecord -Path $stageLogPath -Operation "python_process" -State "launch_requested" `
        -Extra @{ source = "external_supervisor"; target = "bounded_history_collector" }
    $previousStageLog = $env:FOREX_BOT_COLLECTION_STAGE_LOG
    try {
        $env:FOREX_BOT_COLLECTION_STAGE_LOG = $stageLogPath
        $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $repo `
            -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath
    }
    catch {
        Write-StageRecord -Path $stageLogPath -Operation "python_process" -State "launch_failed" `
            -ElapsedSeconds $watch.Elapsed.TotalSeconds -Extra @{ error_type = $_.Exception.GetType().Name }
        throw
    }
    finally { $env:FOREX_BOT_COLLECTION_STAGE_LOG = $previousStageLog }
    Write-StageRecord -Path $stageLogPath -Operation "python_process" -State "started" `
        -ElapsedSeconds $watch.Elapsed.TotalSeconds -Extra @{ source = "external_supervisor"; child_process_id = $process.Id }
    $peakBytes = 0L
    $timedOut = $false
    $memoryExceeded = $false
    while (-not $process.HasExited) {
        $process.Refresh()
        $peakBytes = [math]::Max($peakBytes, [long]$process.PeakWorkingSet64)
        if ($peakBytes -gt $limitBytes) {
            $memoryExceeded = $true
            Stop-Process -Id $process.Id -Force
            try { Wait-Process -Id $process.Id -Timeout 5 -ErrorAction Stop } catch { }
            break
        }
        if ($watch.Elapsed.TotalSeconds -ge 90) {
            $timedOut = $true
            Stop-Process -Id $process.Id -Force
            try { Wait-Process -Id $process.Id -Timeout 5 -ErrorAction Stop } catch { }
            break
        }
        Start-Sleep -Milliseconds 400
    }
    $watch.Stop()
    $process.Refresh()
    $peakBytes = [math]::Max($peakBytes, [long]$process.PeakWorkingSet64)
    $status = if ($timedOut) { "time_limit" } elseif ($memoryExceeded -or $peakBytes -gt $limitBytes) { "memory_limit" } elseif ($process.ExitCode -eq 0) { "ok" } else { "collector_error" }
    $lastStage = Get-LastStageRecord -Path $stageLogPath
    $lastStageOperation = if ($null -ne $lastStage) { [string]$lastStage.operation } else { "unknown" }
    $lastStageState = if ($null -ne $lastStage) { [string]$lastStage.state } else { "unknown" }
    $terminationConfirmed = $process.HasExited
    $supervisorState = if ($timedOut) { "timeout" } elseif ($memoryExceeded) { "memory_limit" } else { "process_observed_exit" }
    Write-StageRecord -Path $stageLogPath -Operation "external_supervisor" -State $supervisorState `
        -ElapsedSeconds $watch.Elapsed.TotalSeconds -Extra @{
            last_stage_operation = $lastStageOperation
            last_stage_state = $lastStageState
            child_exit_code = $process.ExitCode
            auxiliary_process_termination_confirmed = $terminationConfirmed
            termination_scope = "collector_process_only"
        }
    $m15Count = $null
    $ticksCount = $null
    $emptyM15Chunks = $null
    $emptyTickChunks = $null
    $manifestPath = Join-Path $absoluteOutput "market_data_manifest.json"
    if (Test-Path -LiteralPath $manifestPath) {
        $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
        $m15Count = $manifest.symbols.EURUSD.m15.count
        $emptyM15Chunks = $manifest.symbols.EURUSD.m15.empty_chunks
        if ($manifest.ticks_requested) {
            $ticksCount = $manifest.symbols.EURUSD.ticks.count
            $emptyTickChunks = $manifest.symbols.EURUSD.ticks.empty_chunks
        }
    }
    $record = [pscustomobject]@{
        segment = $segment
        mode = $Mode
        status = $status
        exit_code = $process.ExitCode
        elapsed_seconds = [math]::Round($watch.Elapsed.TotalSeconds, 2)
        peak_working_set_bytes = $peakBytes
        stage_log_path = $stageLogPath
        last_stage_operation = $lastStageOperation
        last_stage_state = $lastStageState
        auxiliary_process_termination_confirmed = $terminationConfirmed
        m15_count = $m15Count
        empty_m15_chunks = $emptyM15Chunks
        ticks_count = $ticksCount
        empty_tick_chunks = $emptyTickChunks
    }
    if (Test-Path -LiteralPath $summaryPath) { $record | Export-Csv -LiteralPath $summaryPath -Append -NoTypeInformation -Encoding UTF8 }
    else { $record | Export-Csv -LiteralPath $summaryPath -NoTypeInformation -Encoding UTF8 }
    Write-Output ($record | ConvertTo-Json -Compress)

    if ($status -ne "ok") {
        if (Test-Path -LiteralPath $stderrPath) { Get-Content -LiteralPath $stderrPath }
        throw "Stopped after $segment with status=$status; this date will not be retried by this script."
    }
    $dayDate = $next
}
