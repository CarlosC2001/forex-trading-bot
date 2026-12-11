$ErrorActionPreference = "Stop"

$project = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$python = "C:\Users\carlo\AppData\Local\Programs\Python\Python310\python.exe"
$probe = Join-Path $PSScriptRoot "tarea44_bind_demo_readonly.py"
$helpers = Join-Path $PSScriptRoot "tarea44_wrapper_helpers.ps1"
. $helpers

$configPath = Join-Path $project 'config.py'
$configContent = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8
if (Test-Tarea44ConfiguredBinding $configContent) {
    Write-Host "La identidad DEMO ya está vinculada y su namespace coincide con config.py; no se consultará MT5 ni se repetirá la vinculación."
    return
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Python 3.10 configurado no está disponible: $python"
}

$terminals = @(Get-Process -Name "terminal64" -ErrorAction SilentlyContinue)
if ($terminals.Count -ne 1) {
    throw "Se esperaba exactamente un terminal64.exe ya abierto; no se iniciará ni seleccionará otro terminal."
}

try {
    $terminalPath = $terminals[0].MainModule.FileName
} catch {
    throw "No se pudo identificar la ruta del terminal abierto; no se intentará conectar."
}

if (-not (Test-Path -LiteralPath $terminalPath -PathType Leaf)) {
    throw "La ruta del terminal abierto no es legible; no se intentará conectar."
}

$confirmation = Read-Host "Confirme que el terminal visible muestra la nueva cuenta ICMarketsSC-Demo Standard/USD escribiendo VINCULAR"
if ($confirmation -cne "VINCULAR") {
    throw "Vinculación cancelada; no se consultó MT5 ni se modificó config.py."
}

$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssfffZ")
$runSuffix = [guid]::NewGuid().ToString('N')
$stdoutPath = Join-Path $PSScriptRoot "tarea44_local_${stamp}_$runSuffix.stdout.json"
$stderrPath = Join-Path $PSScriptRoot "tarea44_local_${stamp}_$runSuffix.stderr.txt"
$summaryPath = Join-Path $PSScriptRoot "tarea44_local_${stamp}_$runSuffix.summary.json"
$env:FOREX_BOT_T44_CONFIRM_BIND = "YES"

try {
    $arguments = @("`"$probe`"", "`"$terminalPath`"")
    $helper = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $project `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath

    $deadline = [DateTime]::UtcNow.AddSeconds(90)
    $timedOut = $false
    $memoryExceeded = $false
    while (-not $helper.HasExited) {
        if ([DateTime]::UtcNow -ge $deadline) {
            $timedOut = $true
            break
        }
        try {
            $current = Get-Process -Id $helper.Id -ErrorAction Stop
            if ($current.WorkingSet64 -gt 512MB) {
                $memoryExceeded = $true
                break
            }
        } catch {
            break
        }
        Start-Sleep -Milliseconds 250
        $helper.Refresh()
    }

    if ($timedOut -or $memoryExceeded) {
        Stop-Process -Id $helper.Id -Force -ErrorAction SilentlyContinue
        if ($memoryExceeded) {
            throw "Consulta detenida: el auxiliar superó 512 MiB. terminal64.exe no fue terminado."
        }
        throw "Consulta detenida por timeout de 90 s. terminal64.exe no fue terminado; no repetir automáticamente."
    }

    $helper.WaitForExit()
    $helper.Refresh()
    $processExitCode = [int]$helper.ExitCode
    $jsonText = if (Test-Path -LiteralPath $stdoutPath) { Get-Content -LiteralPath $stdoutPath -Raw -Encoding UTF8 } else { '' }
    $configAfter = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8
    $validation = Test-Tarea44BindingResult $jsonText $processExitCode $configAfter
    $summary = [ordered]@{
        persisted_binding_verified = [bool]$validation.Success
        validation = $validation.Reason
        helper_exit_code = $processExitCode
        helper_exit_anomaly = $validation.Warning
        namespace_verified = [bool]$validation.Success
        mt5_requeried = $false
        orders_sent_or_modified = $false
    }
    $summary | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $summaryPath -Encoding UTF8

    if (-not $validation.Success) {
        throw "No se pudo verificar la vinculación persistida ($($validation.Reason)). Evidencia: $stdoutPath"
    }
    if ($validation.Warning) {
        Write-Warning "La configuración y el namespace están persistidos y verificados, aunque el proceso auxiliar terminó con código $processExitCode. Revisar el resumen: $summaryPath"
    }
    Write-Host "Vinculación persistida y verificada. Resultado: $stdoutPath"
    Write-Host "Resumen de PowerShell: $summaryPath"
} finally {
    Remove-Item Env:FOREX_BOT_T44_CONFIRM_BIND -ErrorAction SilentlyContinue
}
