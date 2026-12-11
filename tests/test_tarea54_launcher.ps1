$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot '..\backtesting\diagnostics\tarea54_launcher_helpers.ps1')

function Assert-Equal ($Actual, $Expected, $Label) {
    if ($Actual -ne $Expected) { throw "$Label esperado=$Expected obtenido=$Actual" }
}

function Assert-Throws ([scriptblock]$Action, [string]$Pattern) {
    $message = $null
    try { & $Action | Out-Null } catch { $message = $_.Exception.Message }
    if ($message -notmatch $Pattern) { throw "Excepcion esperada: $Pattern, obtenida: $message" }
}

$terminal = [pscustomobject]@{ Id = 123; SessionId = 4; HasExited = $false }
$helper = [pscustomobject]@{ Id = 456; HasExited = $false; WorkingSet64 = 64MB; PrivateMemorySize64 = 96MB }
$script:waited = $null
$script:stopped = @()
$helper | Add-Member ScriptMethod WaitForExit {
    $script:waited = $args[0]
    return $true
}
function Stop-Process {
    [CmdletBinding()]
    param($InputObject, [switch]$Force)
    $script:stopped += $InputObject.Id
}

Assert-Equal (Select-Tarea54Terminal -Terminals @($terminal) -SessionId 4).Id 123 'terminal unico'
Assert-Throws { Select-Tarea54Terminal -Terminals @() -SessionId 4 } 'No se encontro'
Assert-Throws { Select-Tarea54Terminal -Terminals @($terminal, $terminal) -SessionId 4 } 'un solo'
Assert-Throws { Select-Tarea54Terminal -Terminals @($terminal) -SessionId 5 } 'otra sesion'
Assert-Equal (Get-Tarea54StopReason $helper $terminal 89.99 0) $null 'auxiliar todavia valido'
Assert-Equal (Get-Tarea54StopReason $helper $terminal 90 0) '90_segundos' 'timeout externo'
Assert-Equal (Get-Tarea54StopReason $helper $terminal 10 5MB) '4_MiB_salida' 'limite de archivos'
$helper.PrivateMemorySize64 = 513MB
Assert-Equal (Get-Tarea54StopReason $helper $terminal 10 0) '512_MiB' 'limite de memoria'
$terminal.HasExited = $true
Assert-Equal (Get-Tarea54StopReason $helper $terminal 10 0) 'terminal_original_terminado' 'terminal cerrado'
Assert-Equal (Stop-Tarea54Auxiliary $helper $terminal.Id) $true 'terminacion confirmada'
Assert-Equal $script:waited 2000 'espera acotada de terminacion'
Assert-Equal ($script:stopped -join ',') '456' 'solo se detiene auxiliar'
Assert-Throws { Stop-Tarea54Auxiliary $terminal $terminal.Id } 'no puede terminar'
$helper.HasExited = $true
Assert-Equal (Get-Tarea54StopReason $helper $terminal 100 0) $null 'terminacion del auxiliar ya observada'
Assert-Equal ($script:stopped -join ',') '456' 'terminal sigue intacto'
Write-Output '15 comprobaciones PowerShell con mocks aprobadas.'
