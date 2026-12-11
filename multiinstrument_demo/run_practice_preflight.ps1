$ErrorActionPreference = 'Stop'
$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Python 3.10 no disponible.' }
& $python -B (Join-Path $PSScriptRoot 'practice_preflight.py')
exit $LASTEXITCODE
