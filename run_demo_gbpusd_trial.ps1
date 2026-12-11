[CmdletBinding()]
param(
    [switch]$AuthorizeVirtualDemo,
    [Parameter(Mandatory=$true)]
    [string]$CalendarPath,
    [switch]$Recover
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $AuthorizeVirtualDemo) { throw 'Hace falta autorización final expresa para este ensayo virtual.' }
if (-not (Test-Path -LiteralPath $CalendarPath -PathType Leaf)) { throw 'Falta el calendario fechado de GBPUSD.' }
$calendar = (Resolve-Path -LiteralPath $CalendarPath).Path

. (Join-Path $PSScriptRoot 'backtesting\diagnostics\tarea54_launcher_helpers.ps1')
$terminals = @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue)
$terminal = Select-Tarea54Terminal -Terminals $terminals -SessionId (Get-Process -Id $PID).SessionId
$terminalPath = $terminal.Path
if (-not $terminalPath -or -not (Test-Path -LiteralPath $terminalPath -PathType Leaf)) {
    throw 'La ruta del terminal MT5 abierto no se pudo verificar.'
}
$terminalStarted = $terminal.StartTime.ToUniversalTime().ToFileTimeUtc()
$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Python 3.10 no está disponible.' }
$trialArgs = @(
    '-B', (Join-Path $PSScriptRoot 'demo_gbpusd_trial.py'), '--authorize-virtual-demo',
    '--calendar-path', $calendar,
    '--pid', [string]$terminal.Id, '--started', [string]$terminalStarted, '--terminal-path', $terminalPath
)
if ($Recover) { $trialArgs += '--recover' }
Push-Location -LiteralPath $PSScriptRoot
try {
    & $python @trialArgs
    $result = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $result
