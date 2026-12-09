#!/usr/bin/env pwsh
# Thin wrapper: all verification logic lives in scripts/python/flow_forward.py.
# Compatible with Windows PowerShell 5.1 and PowerShell 7+.
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PassThruArgs
)

$ErrorActionPreference = "Stop"

$pyDir = Join-Path $PSScriptRoot ".."
$pyDir = Join-Path $pyDir "python"
$py = Join-Path $pyDir "flow_forward.py"

$pythonCmd = $null
$pythonPrefix = @()

$candidate = Get-Command python3 -ErrorAction SilentlyContinue
if ($candidate) {
    $pythonCmd = $candidate.Source
} else {
    $candidate = Get-Command python -ErrorAction SilentlyContinue
    if ($candidate) {
        $pythonCmd = $candidate.Source
    } else {
        $candidate = Get-Command py -ErrorAction SilentlyContinue
        if ($candidate) {
            $pythonCmd = $candidate.Source
            $pythonPrefix = @("-3")
        }
    }
}

if (-not $pythonCmd) {
    [Console]::Error.WriteLine('{"error": "python3 is required (3.9 or newer)"}')
    exit 1
}

$forwardArgs = @()
if ($null -eq $PassThruArgs -or $PassThruArgs.Count -eq 0) {
    $forwardArgs = @("check")
} else {
    $first = $PassThruArgs[0]
    $known = @("check", "lock", "verify-immutable", "graph", "report", "-h", "--help")
    if ($known -contains $first) {
        $forwardArgs = $PassThruArgs
    } else {
        $forwardArgs = @("check") + $PassThruArgs
    }
}

$allArgs = $pythonPrefix + @($py) + $forwardArgs
& $pythonCmd @allArgs
exit $LASTEXITCODE
