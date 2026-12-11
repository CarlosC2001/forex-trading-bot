function Get-Tarea44ConfigAssignment {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Content,
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Kind
    )

    $pattern = switch ($Kind) {
        'Integer' { "(?m)^\s*$([regex]::Escape($Name))\s*=\s*(\d+)\s*(?:#.*)?$" }
        'String'  { '(?m)^\s*' + [regex]::Escape($Name) + '\s*=\s*(["''])(.*?)\1\s*(?:#.*)?$' }
        default { throw "Tipo de asignación no admitido." }
    }
    $match = [regex]::Match($Content, $pattern)
    if (-not $match.Success) { return $null }
    if ($Kind -eq 'Integer') { return [long]$match.Groups[1].Value }
    return $match.Groups[2].Value
}

function Get-Tarea44ConfigBindingEvidence {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$ConfigContent,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$ReportedNamespace
    )

    $login = Get-Tarea44ConfigAssignment $ConfigContent 'EXPECTED_ACCOUNT_LOGIN' 'Integer'
    $previousLogin = Get-Tarea44ConfigAssignment $ConfigContent 'PREVIOUS_DEMO_ACCOUNT_LOGIN' 'Integer'
    $server = Get-Tarea44ConfigAssignment $ConfigContent 'EXPECTED_SERVER' 'String'
    $namespace = Get-Tarea44ConfigAssignment $ConfigContent 'ACCOUNT_STATE_NAMESPACE' 'String'
    if ($null -eq $login -or $null -eq $previousLogin -or -not $server -or -not $namespace) {
        return [pscustomobject]@{ Valid = $false; Reason = 'config_binding_incomplete'; Namespace = $null }
    }
    if ($server -cne 'ICMarketsSC-Demo' -or $login -eq $previousLogin) {
        return [pscustomobject]@{ Valid = $false; Reason = 'config_identity_not_new_demo'; Namespace = $null }
    }
    if ($namespace -notmatch '^[0-9a-f]{20}$' -or $namespace -cne $ReportedNamespace) {
        return [pscustomobject]@{ Valid = $false; Reason = 'namespace_missing_or_mismatched'; Namespace = $null }
    }

    $material = [System.Text.Encoding]::UTF8.GetBytes("$server`0$login")
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash($material) } finally { $sha.Dispose() }
    $computed = ([BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()).Substring(0, 20)
    if ($computed -cne $namespace) {
        return [pscustomobject]@{ Valid = $false; Reason = 'namespace_hash_does_not_match_config_identity'; Namespace = $null }
    }
    return [pscustomobject]@{ Valid = $true; Reason = 'persisted'; Namespace = $namespace }
}

function Test-Tarea44ConfiguredBinding {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$ConfigContent)
    $namespace = Get-Tarea44ConfigAssignment $ConfigContent 'ACCOUNT_STATE_NAMESPACE' 'String'
    if (-not $namespace) { return $false }
    return (Get-Tarea44ConfigBindingEvidence $ConfigContent $namespace).Valid
}

function Test-Tarea44BindingResult {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$JsonText,
        [Parameter(Mandatory = $true)][int]$ProcessExitCode,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$ConfigContent
    )

    try { $report = $JsonText | ConvertFrom-Json -ErrorAction Stop }
    catch {
        return [pscustomobject]@{ Success = $false; Reason = 'invalid_json'; ExitCode = $ProcessExitCode; Warning = $null; Namespace = $null }
    }
    if ($report.ok -ne $true -or $report.identity_bound -ne $true -or
        $report.account_state_namespace_set -ne $true -or $report.orders_sent_or_modified -ne $false -or
        $report.server_expected -cne 'ICMarketsSC-Demo' -or
        $report.state_migration -cne 'none; prior files and latches remain untouched') {
        return [pscustomobject]@{ Success = $false; Reason = 'report_did_not_confirm_safe_binding'; ExitCode = $ProcessExitCode; Warning = $null; Namespace = $null }
    }
    if ($report.identity.account_is_demo -ne $true -or $report.identity.server_matches -ne $true -or
        $report.identity.currency_is_usd -ne $true -or $report.identity.is_new_identity_vs_current_config -ne $true -or
        $report.identity.user_confirmation_present -ne $true -or
        $report.exposure.positions -ne 0 -or $report.exposure.pending_orders -ne 0 -or
        $report.quote.valid -ne $true) {
        return [pscustomobject]@{ Success = $false; Reason = 'report_identity_or_preconditions_failed'; ExitCode = $ProcessExitCode; Warning = $null; Namespace = $null }
    }
    $evidence = Get-Tarea44ConfigBindingEvidence $ConfigContent ([string]$report.state_namespace_suffix)
    if (-not $evidence.Valid) {
        return [pscustomobject]@{ Success = $false; Reason = $evidence.Reason; ExitCode = $ProcessExitCode; Warning = $null; Namespace = $null }
    }

    $warning = $null
    if ($ProcessExitCode -ne 0) {
        # The JSON and current config independently prove that the atomic bind
        # persisted. Preserve that evidence while making the process anomaly visible.
        $warning = 'python_exit_code_nonzero_after_binding_persistence_verified'
    }
    return [pscustomobject]@{ Success = $true; Reason = 'binding_persisted_and_verified'; ExitCode = $ProcessExitCode; Warning = $warning; Namespace = $evidence.Namespace }
}
