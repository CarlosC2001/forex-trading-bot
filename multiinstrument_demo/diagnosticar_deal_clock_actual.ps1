# Consulta observacional de history_deals_get. No activa el gestor ni envia ordenes.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$parent = Split-Path -Parent $PSScriptRoot
$helper = Join-Path $parent 'backtesting\diagnostics\tarea54_launcher_helpers.ps1'
if (-not (Test-Path -LiteralPath $helper -PathType Leaf)) {
    throw 'No se encontro el selector de terminal MT5 existente.'
}
. $helper
$terminal = Select-Tarea54Terminal -Terminals @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue) -SessionId (Get-Process -Id $PID).SessionId
if (-not $terminal.Path -or -not (Test-Path -LiteralPath $terminal.Path -PathType Leaf)) {
    throw 'No se pudo verificar el terminal MT5 ya abierto.'
}
$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Python 3.10 no esta disponible.'
}
$script = Join-Path $PSScriptRoot 'diagnosticar_deal_clock_actual.py'
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw 'Falta diagnosticar_deal_clock_actual.py' }
& $python -B $script --terminal-path $terminal.Path
if ($LASTEXITCODE -ne 0) { throw "Diagnostico no concluyente: codigo $LASTEXITCODE" }
