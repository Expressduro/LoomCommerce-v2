param([switch]$Retailer, [switch]$Offline, [switch]$Rebuild)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

foreach ($app in @('web','admin')) {
    if ($Rebuild -or !(Test-Path -LiteralPath "apps/$app/.next/BUILD_ID")) {
        npm.cmd --prefix "apps/$app" run build
        if ($LASTEXITCODE -ne 0) { throw "Build failed for $app" }
    }
}
if ($Retailer) {
    .\.venv\Scripts\python.exe scripts/check_demo.py --serve --retailer
    exit $LASTEXITCODE
}
if ($Offline) {
    .\.venv\Scripts\python.exe scripts/check_demo.py --serve
    exit $LASTEXITCODE
}

Write-Host "Starting FastAPI Edge API on http://localhost:8000 ..." -ForegroundColor Cyan
$api = Start-Process -WindowStyle Hidden -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "-m uvicorn apps.api.main:app --host 127.0.0.1 --port 8000 --ws-max-size 6100000 --no-access-log" -PassThru

Write-Host "Starting Customer App (apps/web) on http://localhost:3000 ..." -ForegroundColor Cyan
$web = Start-Process -WindowStyle Hidden -FilePath "npm.cmd" -ArgumentList "--prefix apps/web run start -- -H 127.0.0.1" -PassThru

Write-Host "Starting Admin Console (apps/admin) on http://localhost:3001 ..." -ForegroundColor Cyan
$admin = Start-Process -WindowStyle Hidden -FilePath "npm.cmd" -ArgumentList "--prefix apps/admin run start -- -H 127.0.0.1" -PassThru

Write-Host ""
Write-Host "LoomCommerce v2 is running:" -ForegroundColor Green
Write-Host "  Customer App : http://localhost:3000"
Write-Host "  Admin Console: http://localhost:3001"
Write-Host "  API / OpenAPI: http://localhost:8000/docs"
Write-Host ""
Write-Host "Press Enter to stop all services..."
Read-Host | Out-Null

foreach ($p in @($api, $web, $admin)) {
    if ($p -and !$p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
}
