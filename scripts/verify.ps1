$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

function Step($Name, $Cmd) {
    Write-Host "==> $Name" -ForegroundColor Cyan
    Invoke-Expression $Cmd
    if ($LASTEXITCODE -ne 0) { throw "Failed at: $Name" }
}

Step "Ruff lint" ".\.venv\Scripts\ruff.exe check ."
Step "Ruff format check" ".\.venv\Scripts\ruff.exe format --check ."
Step "Unit, integration & security tests" ".\.venv\Scripts\python.exe -m pytest tests/unit tests/integration tests/security --cov=core --cov=gateway --cov=learning --cov=providers --cov=apps/api"
Step "Section 11.4 experiment" ".\.venv\Scripts\python.exe -m evals.experiment_11_4"
Step "Section 11.2 eval gates" ".\.venv\Scripts\python.exe -m evals.metrics"
Step "Web typecheck & build" "npm --prefix apps/web run typecheck; if (`$LASTEXITCODE -eq 0) { npm --prefix apps/web run build }"
Step "Admin typecheck & build" "npm --prefix apps/admin run typecheck; if (`$LASTEXITCODE -eq 0) { npm --prefix apps/admin run build }"

Write-Host "ALL VERIFICATION CHECKS PASSED!" -ForegroundColor Green
