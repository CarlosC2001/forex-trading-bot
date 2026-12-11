$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'backtesting\diagnostics\tarea54_launcher_helpers.ps1')
$terminal = Select-Tarea54Terminal -Terminals @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue) -SessionId (Get-Process -Id $PID).SessionId
if (-not $terminal.Path -or -not (Test-Path -LiteralPath $terminal.Path -PathType Leaf)) { throw 'Terminal abierto no verificado.' }
$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'
& $python -B (Join-Path $PSScriptRoot 'observe_demo.py') --terminal-path $terminal.Path
exit $LASTEXITCODE
