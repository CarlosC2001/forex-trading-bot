[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$StartDate,
    [Parameter(Mandatory = $true)][string]$EndDate,
    [Parameter(Mandatory = $true)][ValidatePattern('^eurusd_[a-z0-9]+_stage$')][string]$StageName
)

$ErrorActionPreference = "Stop"
$python = "C:\Users\carlo\AppData\Local\Programs\Python\Python310\python.exe"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$runner = Join-Path $PSScriptRoot "run_bounded_collection_month.ps1"
$firstDate = [datetime]::ParseExact($StartDate, "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
$lastDate = [datetime]::ParseExact($EndDate, "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
$stageRoot = Join-Path $repo (Join-Path "backtesting\collection_runs" $StageName)
$limitBytes = 2GB

function Convert-ParsedTimestampToUtcText {
    param([object]$Value)
    if ($null -eq $Value) { return $null }
    return ([datetime]$Value).ToUniversalTime().ToString(
        "yyyy-MM-ddTHH:mm:ss.ffffff+00:00",
        [Globalization.CultureInfo]::InvariantCulture
    )
}

if (-not (Test-Path -LiteralPath $python)) { throw "Python 3.10 executable not found: $python" }
if ($lastDate -lt $firstDate -or ($lastDate - $firstDate).Days -ge 5) {
    throw "A batch must cover one to five calendar days."
}
if ($firstDate -lt [datetime]::ParseExact("2026-10-02", "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture) -or
    $lastDate -gt [datetime]::ParseExact("2026-10-31", "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)) {
    throw "This collector is limited to the authorized pending EURUSD interval 2026-10-02 through 2026-10-31."
}
if (Test-Path -LiteralPath $stageRoot) { throw "Stage name is already in use; refusing to overwrite $stageRoot." }

$results = [System.Collections.Generic.List[object]]::new()
$dayDate = $firstDate
while ($dayDate -le $lastDate) {
    $day = $dayDate.ToString("yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
    $outputDir = Join-Path $stageRoot "day_$day"
    if ((Test-Path -LiteralPath $outputDir) -or (Test-Path -LiteralPath "$outputDir.partial")) {
        throw "Output already exists; refusing to repeat $day."
    }
    $currentBytes = if (Test-Path -LiteralPath $stageRoot) {
        (Get-ChildItem -LiteralPath $stageRoot -File -Recurse -Force | Measure-Object -Property Length -Sum).Sum
    } else { 0 }
    if ($currentBytes -ge $limitBytes) { throw "Batch reached the 2 GiB file limit before $day." }

    Write-Output ("COLLECT_START " + $day + " UTC")
    & $runner -StartDate $day -EndDate $day -StageName $StageName -Mode RatesAndTicks | Out-Null
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { throw "Bounded collector returned exit code $LASTEXITCODE for $day." }

    $pythonOutput = & $python -u -m backtesting.validate_collection_day --day-dir $outputDir --expected-date $day
    $validatorExit = $LASTEXITCODE
    if ($validatorExit -ne 0) { throw "Daily data validation failed for $day; no following day was requested." }
    $validation = ($pythonOutput | ConvertFrom-Json -ErrorAction Stop)
    $results.Add([pscustomobject]@{
        date_utc = $day
        status = $validation.status
        m15_count = $validation.m15.count
        tick_count = $validation.ticks.count
        m15_first_utc = Convert-ParsedTimestampToUtcText $validation.m15.first_utc
        m15_last_utc = Convert-ParsedTimestampToUtcText $validation.m15.last_utc
        ticks_first_utc = Convert-ParsedTimestampToUtcText $validation.ticks.first_utc
        ticks_last_utc = Convert-ParsedTimestampToUtcText $validation.ticks.last_utc
        bid_ask_invalid = $validation.ticks.invalid_bid_ask_rows
        m15_out_of_order = $validation.m15.out_of_order_steps
        ticks_out_of_order = $validation.ticks.out_of_order_steps
        m15_duplicate_rows = $validation.m15.complete_duplicate_rows
        tick_duplicate_rows = $validation.ticks.complete_duplicate_rows
        ohlc_bars_compared = $validation.ohlc_bid_tick_comparison.bars_compared
        ohlc_mismatch_count = $validation.ohlc_bid_tick_comparison.mismatch_count
        errors = $validation.errors
        warnings = $validation.warnings
    })

    $batchBytes = (Get-ChildItem -LiteralPath $stageRoot -File -Recurse -Force | Measure-Object -Property Length -Sum).Sum
    if ($batchBytes -ge $limitBytes) { throw "Batch reached the 2 GiB file limit after $day; later days were not requested." }
    $rangeStartUtc = $firstDate.ToString("yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture) + "T00:00:00+00:00"
    $rangeEndUtc = $lastDate.AddDays(1).ToString("yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture) + "T00:00:00+00:00"
    $summary = [pscustomobject]@{
        symbol = "EURUSD"
        mode = "RatesAndTicks"
        authorized_interval_utc_half_open = [string[]]@($rangeStartUtc, $rangeEndUtc)
        daily_results = @($results)
        batch_file_bytes = [long]$batchBytes
        batch_file_limit_bytes = [long]$limitBytes
        generated_at_utc = [DateTime]::UtcNow.ToString("o")
    }
    $summaryPath = Join-Path $stageRoot "batch_validation_summary.json"
    $temporaryPath = "$summaryPath.tmp"
    for ($writePass = 0; $writePass -lt 3; $writePass++) {
        [IO.File]::WriteAllText($temporaryPath, ($summary | ConvertTo-Json -Depth 20), [Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath $temporaryPath -Destination $summaryPath -Force
        $actualBytes = (Get-ChildItem -LiteralPath $stageRoot -File -Recurse -Force | Measure-Object -Property Length -Sum).Sum
        if ($actualBytes -ge $limitBytes) { throw "Batch reached the 2 GiB file limit after $day; later days were not requested." }
        if ([long]$summary.batch_file_bytes -eq [long]$actualBytes) { break }
        $summary.batch_file_bytes = [long]$actualBytes
    }
    Write-Output ("DAY_VALIDATED " + ($validation | ConvertTo-Json -Compress -Depth 12))
    $dayDate = $dayDate.AddDays(1)
}

Write-Output ("BATCH_COMPLETE " + (Get-Content -LiteralPath (Join-Path $stageRoot "batch_validation_summary.json") -Raw))
