function Select-Tarea54Terminal {
    param([AllowEmptyCollection()][object[]]$Terminals, [int]$SessionId)

    if ($Terminals.Count -eq 0) { throw 'No se encontro un terminal64.exe abierto.' }
    if ($Terminals.Count -ne 1) { throw 'Se requiere un solo terminal64.exe abierto.' }
    if ($Terminals[0].SessionId -ne $SessionId) { throw 'El terminal pertenece a otra sesion de Windows.' }
    return $Terminals[0]
}

function Get-Tarea54StopReason {
    param($Auxiliary, $Terminal, [double]$ElapsedSeconds, [long]$OutputBytes, [int]$MaxSeconds = 90)

    if ($Auxiliary.HasExited) { return }
    if ($Terminal.HasExited) { return 'terminal_original_terminado' }
    if ($ElapsedSeconds -ge $MaxSeconds) { return ('{0}_segundos' -f $MaxSeconds) }
    if ($Auxiliary.WorkingSet64 -gt 512MB -or $Auxiliary.PrivateMemorySize64 -gt 512MB) { return '512_MiB' }
    if ($OutputBytes -gt 4MB) { return '4_MiB_salida' }
}

function Stop-Tarea54Auxiliary {
    param($Auxiliary, [int]$TerminalId)

    if ($Auxiliary.Id -eq $TerminalId) { throw 'La supervision no puede terminar el terminal.' }
    if ($Auxiliary.HasExited) { return $true }
    Stop-Process -InputObject $Auxiliary -Force -ErrorAction SilentlyContinue
    return $Auxiliary.WaitForExit(2000)
}
