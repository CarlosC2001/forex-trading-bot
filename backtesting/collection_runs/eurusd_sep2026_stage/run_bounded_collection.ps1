[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$StartDate,
    [Parameter(Mandatory = $true)][string]$EndDate,
    [ValidateSet("RatesOnly", "RatesAndTicks")][string]$Mode = "RatesAndTicks"
)

$ErrorActionPreference = "Stop"
$python = "C:\Users\carlo\AppData\Local\Programs\Python\Python310\python.exe"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$stage = $PSScriptRoot
$logs = Join-Path $stage "logs"
$null = New-Item -ItemType Directory -Path $logs -Force
$limitBytes = 512MB
$summaryPath = Join-Path $stage "collection_process_limits.csv"

if (-not (Test-Path -LiteralPath $python)) { throw "Python 3.10 executable not found: $python" }
$firstDate = [datetime]::ParseExact($StartDate, "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
$lastDate = [datetime]::ParseExact($EndDate, "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
if ($lastDate -lt $firstDate) { throw "EndDate must not precede StartDate." }

$dayDate = $firstDate
while ($dayDate -le $lastDate) {
    $day = $dayDate.ToString("yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
    $next = $dayDate.AddDays(1)
    $segment = if ($Mode -eq "RatesOnly") { "warmup_$day" } else { "day_$day" }
    $relativeOutput = "backtesting/collection_runs/eurusd_sep2026_stage/$segment"
    $absoluteOutput = Join-Path $repo ($relativeOutput -replace "/", "\")
    if (Test-Path -LiteralPath $absoluteOutput) { throw "Output already exists; refusing to repeat or overwrite $segment." }
    if (Test-Path -LiteralPath "$absoluteOutput.partial") { throw "Partial output already exists; refusing to repeat $segment." }

    $arguments = @(
        "-m", "backtesting.collect_mt5_history",
        "--start", "${day}T00:00:00+00:00",
        "--end", "$($next.ToString('yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture))T00:00:00+00:00",
        "--symbols", "EURUSD",
        "--output-dir", $relativeOutput
    )
    if ($Mode -eq "RatesOnly") { $arguments += "--rates-only" }
    else { $arguments += @("--ticks-chunk-hours", "24") }

    $stdoutPath = Join-Path $logs "$segment.stdout.log"
    $stderrPath = Join-Path $logs "$segment.stderr.log"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $repo `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath
    $peakBytes = 0L
    $timedOut = $false
    $memoryExceeded = $false
    while (-not $process.HasExited) {
        $process.Refresh()
        $peakBytes = [math]::Max($peakBytes, [long]$process.PeakWorkingSet64)
        if ($peakBytes -gt $limitBytes) {
            $memoryExceeded = $true
            Stop-Process -Id $process.Id -Force
            break
        }
        if ($watch.Elapsed.TotalSeconds -ge 90) {
            $timedOut = $true
            Stop-Process -Id $process.Id -Force
            break
        }
        Start-Sleep -Milliseconds 400
    }
    $watch.Stop()
    $process.Refresh()
    $peakBytes = [math]::Max($peakBytes, [long]$process.PeakWorkingSet64)
    $status = if ($timedOut) { "time_limit" } elseif ($memoryExceeded -or $peakBytes -gt $limitBytes) { "memory_limit" } elseif ($process.ExitCode -eq 0) { "ok" } else { "collector_error" }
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
