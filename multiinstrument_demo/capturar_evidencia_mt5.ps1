# Diagnóstico de solo lectura; NO llama order_send, NO activa gestores.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$parent = Split-Path -Parent $PSScriptRoot
$helper = Join-Path $parent 'backtesting\diagnostics\tarea54_launcher_helpers.ps1'
if (-not (Test-Path -LiteralPath $helper -PathType Leaf)) {
    throw 'No se encontró el selector de terminal MT5 existente.'
}
. $helper
$terminal = Select-Tarea54Terminal -Terminals @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue) -SessionId (Get-Process -Id $PID).SessionId
if (-not $terminal.Path -or -not (Test-Path -LiteralPath $terminal.Path -PathType Leaf)) {
    throw 'No se pudo verificar la ruta del terminal MT5 abierto.'
}
$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Python 3.10 no está disponible.'
}
$script = Join-Path $PSScriptRoot 'capturar_evidencia_mt5.py'
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) {
    throw 'Falta capturar_evidencia_mt5.py en la carpeta multiinstrument_demo.'
}
& $python -B $script --terminal-path $terminal.Path
if ($LASTEXITCODE -ne 0) { throw "Falló el diagnóstico de lectura: salida $LASTEXITCODE" }
