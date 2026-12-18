param([switch]$Test,[switch]$LocalOnly,[switch]$Temporary)
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$here=(Get-Location).Path
$ErrorActionPreference='Stop'
# Check before rebuilding so an active Next server keeps its assets.
$busy = @(foreach ($port in 3460,3461,8460) {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$port)
    try { $listener.Start() } catch { $port } finally { $listener.Stop() }
})
if ($busy.Count) {
    $ready = $false
    if ($busy.Count -eq 3) {
        try {
            $health = Invoke-RestMethod 'http://127.0.0.1:8460/health' -TimeoutSec 4 -MaximumRedirection 0
            $config = Invoke-RestMethod 'http://127.0.0.1:8460/api/v1/auth/options' -TimeoutSec 4 -MaximumRedirection 0
            $shop = Invoke-WebRequest 'http://127.0.0.1:3460/' -UseBasicParsing -TimeoutSec 4 -MaximumRedirection 0
            $staff = Invoke-WebRequest 'http://127.0.0.1:3461/' -UseBasicParsing -TimeoutSec 4 -MaximumRedirection 0
            $ready = $health.service -eq 'loomcommerce-v2-api' -and $health.status -eq 'ok' -and $config.demo -and !$config.samples -and $config.shopper -eq 'http://localhost:3460' -and $config.staff -eq 'http://localhost:3461' -and $shop.Content -match 'Shopping Concierge' -and $staff.Content -match 'Learning Console'
        } catch { $ready = $false }
    }
    if ($ready -and !$Test) {
        if ($LocalOnly -and !$config.localEnglish) {Write-Warning "Cloud voice is running. Stop that preview before using -LocalOnly."; exit 1}
        if ($Temporary -and $health.storage -ne 'sqlite') {Write-Warning 'Stop the current persistent preview before starting a temporary one.'; exit 1}
        Write-Host "LoomCommerce preview is already running. Storage $($health.storage). Your session is unchanged."
        Write-Host 'Shopper  http://localhost:3460'
        Write-Host 'Admin    http://localhost:3461'
        exit 0
    }
    Write-Warning "Preview ports in use: $($busy -join ', '). Stop the previous preview in its original terminal before starting a new run. No processes were stopped."
    exit 1
}
$target="data/isolated-demo-3460"
$env:NEXT_PUBLIC_API_URL='http://localhost:8460'
$env:NEXT_TELEMETRY_DISABLED='1'
New-Item -ItemType Directory -Force -Path "$target/apps"|Out-Null
Copy-Item "apps/shared" "$target/apps/" -Recurse -Force
foreach($app in 'web','admin'){
 $path="$target/apps/$app"
 New-Item -ItemType Directory -Force -Path $path | Out-Null
 Copy-Item "apps/$app/src" "$path/" -Recurse -Force
 Copy-Item "apps/$app/*.json","apps/$app/*.ts","apps/$app/*.mjs" "$path/"
 if(!(Test-Path "$path/node_modules")){ New-Item -ItemType Junction -Path "$path/node_modules" -Target (Resolve-Path "apps/$app/node_modules").Path|Out-Null }
 npm.cmd --prefix $path run build *> "$here/data/isolated-demo-3460/build-$app.log"
 if($LASTEXITCODE){Get-Content "$here/data/isolated-demo-3460/build-$app.log" -Tail 12;exit 1}
}

$options=@('--preview','--retailer')
if (!$Test) {
    $options+='--serve'
    if ($LocalOnly) { $options+='--local-only' }
    $storage = 'temporary'
    if (!$Temporary) {
        $storage = & .\.venv\Scripts\python.exe -m scripts.neon_local --status
        if ($LASTEXITCODE -ne 0) { throw 'Check your local .env.preview configuration.' }
    }
    if ($storage -eq 'ready') {
        $options+='--neon'
        Write-Host 'Storage: Neon development branch (persistent).'
    } else {
        Write-Host 'Storage: temporary local SQLite. Data ends with this session.'
    }
}
.\.venv\Scripts\python.exe scripts/check_demo.py @options
exit $LASTEXITCODE
