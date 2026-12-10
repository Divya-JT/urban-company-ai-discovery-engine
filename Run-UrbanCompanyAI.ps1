# Local, rule-based run: no AI model, no API key, no network.
[CmdletBinding()]
param([switch]$SkipTests, [switch]$NoDashboard)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$Python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $Python)) { throw 'No .venv found. Create it and install requirements-dev.txt first (see README.md).' }

function Invoke-Step {
    param([string]$Name, [string[]]$Arguments)
    Write-Host "`n== $Name" -ForegroundColor Cyan
    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}

Invoke-Step 'Classify the corpus with the local rules' @('-m', 'pipeline.run_rule_classification')
Invoke-Step 'Audit the stored results' @('-m', 'pipeline.audit_rule_outputs')
Invoke-Step 'Development check on the golden set (not an evaluation)' @('-m', 'pipeline.evaluate_rules')
if (-not $SkipTests) { Invoke-Step 'Tests (offline)' @('-m', 'pytest', '-q') }
if (-not $NoDashboard) { & $Python -m streamlit run app.py --server.address localhost --browser.gatherUsageStats false }
