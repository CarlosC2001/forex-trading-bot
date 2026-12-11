$ErrorActionPreference = 'Stop'
$helperPath = Join-Path $PSScriptRoot '..\backtesting\diagnostics\tarea44_wrapper_helpers.ps1'
. (Resolve-Path $helperPath).Path

function New-Tarea44MockCase {
    $server = 'ICMarketsSC-Demo'
    $login = 12345001
    $previous = 12345000
    $material = [System.Text.Encoding]::UTF8.GetBytes("$server`0$login")
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash($material) } finally { $sha.Dispose() }
    $namespace = ([BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()).Substring(0, 20)
    $config = @"
EXPECTED_ACCOUNT_LOGIN = $login
PREVIOUS_DEMO_ACCOUNT_LOGIN = $previous
EXPECTED_SERVER = '$server'
ACCOUNT_STATE_NAMESPACE = '$namespace'
"@
    $report = [ordered]@{
        ok = $true
        identity_bound = $true
        account_state_namespace_set = $true
        orders_sent_or_modified = $false
        server_expected = $server
        state_migration = 'none; prior files and latches remain untouched'
        state_namespace_suffix = $namespace
        identity = [ordered]@{
            account_is_demo = $true
            server_matches = $true
            currency_is_usd = $true
            is_new_identity_vs_current_config = $true
            user_confirmation_present = $true
        }
        exposure = [ordered]@{ positions = 0; pending_orders = 0 }
        quote = [ordered]@{ valid = $true }
    }
    return [pscustomobject]@{ Config = $config; Report = $report; Namespace = $namespace }
}

Describe 'Tarea 44 PowerShell binding result validation' {
    It 'accepts a successful Python result only when config persistence matches' {
        $case = New-Tarea44MockCase
        $json = $case.Report | ConvertTo-Json -Depth 6
        $result = Test-Tarea44BindingResult $json 0 $case.Config
        $result.Success | Should Be $true
        $result.Reason | Should Be 'binding_persisted_and_verified'
    }

    It 'recognizes persisted binding and reports a nonzero helper exit as an anomaly' {
        $case = New-Tarea44MockCase
        $json = $case.Report | ConvertTo-Json -Depth 6
        $result = Test-Tarea44BindingResult $json 7 $case.Config
        $result.Success | Should Be $true
        $result.Warning | Should Be 'python_exit_code_nonzero_after_binding_persistence_verified'
    }

    It 'rejects a failed helper result' {
        $case = New-Tarea44MockCase
        $case.Report.ok = $false
        $json = $case.Report | ConvertTo-Json -Depth 6
        $result = Test-Tarea44BindingResult $json 1 $case.Config
        $result.Success | Should Be $false
    }

    It 'rejects invalid JSON' {
        $case = New-Tarea44MockCase
        $result = Test-Tarea44BindingResult '{"ok":' 1 $case.Config
        $result.Success | Should Be $false
        $result.Reason | Should Be 'invalid_json'
    }

    It 'rejects incomplete persistence' {
        $case = New-Tarea44MockCase
        $json = $case.Report | ConvertTo-Json -Depth 6
        $brokenConfig = $case.Config -replace "ACCOUNT_STATE_NAMESPACE = '[0-9a-f]{20}'", "ACCOUNT_STATE_NAMESPACE = ''"
        $result = Test-Tarea44BindingResult $json 0 $brokenConfig
        $result.Success | Should Be $false
    }

    It 'rejects an absent or mismatched namespace' {
        $case = New-Tarea44MockCase
        $json = $case.Report | ConvertTo-Json -Depth 6
        $wrongNamespace = $case.Config -replace $case.Namespace, '00000000000000000000'
        $result = Test-Tarea44BindingResult $json 0 $wrongNamespace
        $result.Success | Should Be $false
        $result.Reason | Should Be 'namespace_missing_or_mismatched'
    }

    It 'recognizes a correctly persisted binding so the wrapper can skip MT5 and avoid rebinding' {
        $case = New-Tarea44MockCase
        (Test-Tarea44ConfiguredBinding $case.Config) | Should Be $true
    }

    It 'rejects the wrong account identity' {
        $case = New-Tarea44MockCase
        $case.Report.identity.account_is_demo = $false
        $json = $case.Report | ConvertTo-Json -Depth 6
        $result = Test-Tarea44BindingResult $json 0 $case.Config
        $result.Success | Should Be $false
        $result.Reason | Should Be 'report_identity_or_preconditions_failed'
    }

    It 'does not change old latches or create new-account state files' {
        $case = New-Tarea44MockCase
        $tempRoot = [System.IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
        $sandbox = [System.IO.Path]::GetFullPath((Join-Path $env:TEMP ([guid]::NewGuid().ToString('N'))))
        if (-not $sandbox.StartsWith($tempRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'El directorio temporal de prueba quedó fuera de TEMP.'
        }
        New-Item -ItemType Directory -Path $sandbox | Out-Null
        try {
            $oldLatch = Join-Path $sandbox 'demo_test_state.json'
            $newLatch = Join-Path $sandbox "demo_test_state.acct-$($case.Namespace).json"
            Set-Content -LiteralPath $oldLatch -Value '{"attempted":true,"blocked":true}' -Encoding UTF8
            $before = Get-Content -LiteralPath $oldLatch -Raw
            $json = $case.Report | ConvertTo-Json -Depth 6
            $null = Test-Tarea44BindingResult $json 0 $case.Config
            (Get-Content -LiteralPath $oldLatch -Raw) | Should Be $before
            (Test-Path -LiteralPath $newLatch) | Should Be $false
        } finally {
            if (Test-Path -LiteralPath $oldLatch) { Remove-Item -LiteralPath $oldLatch -Force }
            if (Test-Path -LiteralPath $sandbox) { Remove-Item -LiteralPath $sandbox -Force }
        }
    }
}
