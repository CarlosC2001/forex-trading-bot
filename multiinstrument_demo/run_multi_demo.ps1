[CmdletBinding(DefaultParameterSetName = 'Run')]
param(
    [Parameter(ParameterSetName = 'Run')]
    [string]$ProfilePath = (Join-Path $PSScriptRoot 'MULTI_DEMO_PROFILE.json'),

    [Parameter(ParameterSetName = 'Run')]
    [switch]$ActivateDemo,

    [Parameter(ParameterSetName = 'Run')]
    [switch]$ProbeDealClock,

    [Parameter(Mandatory = $true, ParameterSetName = 'Stop')]
    [switch]$RequestStop
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($ActivateDemo -and $ProbeDealClock) { throw 'El diagnóstico de deals solo admite lectura.' }
$stopFile = Join-Path $PSScriptRoot 'STOP_MULTI_DEMO'
if ($RequestStop) {
    if (-not (Test-Path -LiteralPath $stopFile)) { [IO.File]::WriteAllText($stopFile, 'supervised stop requested') }
    Write-Output 'Parada solicitada al gestor multiinstrumento. La supervisión sigue hasta conciliar.'
    return
}
$profile = (Resolve-Path -LiteralPath $ProfilePath).Path
$parent = Split-Path -Parent $PSScriptRoot
. (Join-Path $parent 'backtesting\diagnostics\tarea54_launcher_helpers.ps1')
$terminal = Select-Tarea54Terminal -Terminals @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue) -SessionId (Get-Process -Id $PID).SessionId
if (-not $terminal.Path -or -not (Test-Path -LiteralPath $terminal.Path -PathType Leaf)) {
    throw 'La ruta del terminal MT5 abierto no se pudo verificar.'
}
$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Python 3.10 no está disponible.' }
$runner = Join-Path $PSScriptRoot 'continuous_demo.py'
$command = @(
    '-B', $runner, '--profile', $profile, '--pid', [string]$terminal.Id,
    '--started', [string]($terminal.StartTime.ToUniversalTime().ToFileTimeUtc()), '--terminal-path', $terminal.Path
)
if ($ActivateDemo) { $command += '--activate-demo' }
if ($ProbeDealClock) { $command += '--probe-deal-clock' }
& $python @command
exit $LASTEXITCODE
