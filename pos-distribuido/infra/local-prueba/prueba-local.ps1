<#
  infra/local-prueba/prueba-local.ps1 — Levanta un clúster Mongo de prueba en esta PC (3 "PCs" simuladas
  en contenedores), lo inicia con los MISMOS scripts 01/02/03 y carga los datos con gen_mongo.py.

  Uso (desde la raíz del proyecto):
    .\infra\local-prueba\prueba-local.ps1             # todo
    .\infra\local-prueba\prueba-local.ps1 -SinDatos   # sin correr gen_mongo.py
    .\infra\local-prueba\prueba-local.ps1 -Borrar     # apaga y borra contenedores y datos

  Contraseñas de prueba: se generan solas en infra\local-prueba\.env.local (no se sube a GitHub).
#>
param([switch]$Borrar, [switch]$SinDatos)
$ErrorActionPreference = "Continue"
$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$raiz = Resolve-Path (Join-Path $aqui "..\..")
$compose = Join-Path $aqui "docker-compose.yml"

if ($Borrar) {
    docker compose -f $compose down -v
    Write-Host "Clúster de prueba borrado." -ForegroundColor Yellow
    return
}

# ---- 1) keyFile y contraseñas de prueba
$kf = Join-Path $aqui "keyfile\mongo-keyfile"
if (-not (Test-Path $kf)) {
    New-Item -ItemType Directory -Force (Split-Path $kf) | Out-Null
    $b = New-Object byte[] 756; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    $txt = (([Convert]::ToBase64String($b)) -split "(.{76})" | Where-Object { $_ }) -join "`n"
    [IO.File]::WriteAllText($kf, $txt + "`n", (New-Object Text.UTF8Encoding $false))
}
$envLocal = Join-Path $aqui ".env.local"
if (-not (Test-Path $envLocal)) {
    function New-Pwd { -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 20 | ForEach-Object { [char]$_ }) }
    @("MONGO_ADMIN_PASSWORD=$(New-Pwd)", "MONGO_APP_PASSWORD=$(New-Pwd)", "MONGO_EXPORTER_PASSWORD=$(New-Pwd)") |
        Set-Content -Encoding ascii $envLocal
}
$vars = @{ PC1_IP = "pc1"; PC2_IP = "pc2"; PC3_IP = "pc3" }
foreach ($l in Get-Content $envLocal) { if ($l -match "^(\w+)=(.*)$") { $vars[$Matches[1]] = $Matches[2] } }

# ---- 2) Levantar contenedores
Write-Host "==> Levantando pc1, pc2, pc3" -ForegroundColor Cyan
docker compose -f $compose up -d
if ($LASTEXITCODE) { throw "docker compose falló" }

function Wait-Puerto($contenedor, $puerto) {
    $ErrorActionPreference = "Continue"   # en PS 5.1, 2>$null + Stop truena
    for ($i = 0; $i -lt 60; $i++) {
        docker exec $contenedor mongosh --quiet --port $puerto --eval "db.hello().ok" 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { return }
        Start-Sleep 2
    }
    throw "$contenedor no respondió en el puerto $puerto"
}
foreach ($c in "pc1", "pc2", "pc3") { Wait-Puerto $c 27019; Wait-Puerto $c 27018 }

# ---- 3) Correr los mismos scripts que en las PCs reales
function Invoke-Script($script, $puerto) {
    Write-Host "==> $script (pc1:$puerto)" -ForegroundColor Cyan
    $e = @(); foreach ($k in $vars.Keys) { $e += @("-e", "$k=$($vars[$k])") }
    $e += @("-e", "SHARD_NAME=shardA", "-e", "SHARD_PORT=27018")
    docker cp (Join-Path $raiz "infra\mongo\$script") "pc1:/tmp/$script" | Out-Null
    docker exec @e pc1 mongosh --quiet --port $puerto --file "/tmp/$script"
    if ($LASTEXITCODE) { throw "$script falló" }
}
Invoke-Script "01-cfg.js" 27019
Invoke-Script "02-shard.js" 27018
Wait-Puerto "pc1" 27017; Wait-Puerto "pc2" 27017
Invoke-Script "03-mongos.js" 27017

# ---- 4) Cargar datos (gen_mongo.py contra los mongos publicados en localhost)
if (-not $SinDatos) {
    $py = Join-Path $raiz ".venv\Scripts\python.exe"
    if (-not (Test-Path $py)) { throw "No existe .venv (python -m venv .venv; pip install -r datagen\requirements.txt)" }
    Write-Host "==> gen_mongo.py --reset" -ForegroundColor Cyan
    $env:PC1_IP = "localhost"; $env:PC2_IP = "localhost"; $env:PYTHONIOENCODING = "utf-8"
    $env:MONGO_ADMIN_PASSWORD = $vars["MONGO_ADMIN_PASSWORD"]
    & $py (Join-Path $raiz "datagen\gen_mongo.py") --reset
    if ($LASTEXITCODE) { throw "gen_mongo.py falló" }
}

Write-Host "`nListo. mongos de prueba: localhost:27017 (pc1) y localhost:27117 (pc2)." -ForegroundColor Green
Write-Host "Usuario admin y contraseña en infra\local-prueba\.env.local (Compass: mongodb://admin:<pwd>@localhost:27017/?authSource=admin)"
