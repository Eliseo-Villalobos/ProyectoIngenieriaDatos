<#
  infra/mongo/ejecutar.ps1 — Corre un script de Mongo dentro del contenedor correcto, pasándole las
  variables de infra/.env (IPs y contraseñas) SIN escribirlas en el script. Persona 3.

  Uso (desde la raíz del proyecto, en PC1):
    .\infra\mongo\ejecutar.ps1 01-cfg.js
    .\infra\mongo\ejecutar.ps1 02-shard.js
    .\infra\mongo\ejecutar.ps1 03-mongos.js
    .\infra\mongo\ejecutar.ps1 02-shard.js -Shard B      # opcional: segundo shard
    .\infra\mongo\ejecutar.ps1 03-mongos.js -Shard B

  Si PowerShell no deja correr scripts:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
#>
param(
    [Parameter(Mandatory = $true)][ValidateSet("01-cfg.js", "02-shard.js", "03-mongos.js")][string]$Script,
    [ValidateSet("A", "B")][string]$Shard = "A"
)
$ErrorActionPreference = "Stop"
$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$envFile = Join-Path $aqui "..\.env"
if (-not (Test-Path $envFile)) { throw "No existe infra\.env (copia infra\.env.example y llénalo)." }

# Leer infra/.env
$vars = @{}
foreach ($linea in Get-Content $envFile) {
    $l = $linea.Trim()
    if ($l -and -not $l.StartsWith("#") -and $l.Contains("=")) {
        $k, $v = $l.Split("=", 2); $vars[$k.Trim()] = $v.Trim()
    }
}

$shardName = "shard$Shard"
$shardPort = if ($Shard -eq "A") { "27018" } else { "27020" }
switch ($Script) {
    "01-cfg.js"    { $contenedor = "mongo-cfg";  $puerto = "27019" }
    "02-shard.js"  { $contenedor = if ($Shard -eq "A") { "mongo-shard-a" } else { "mongo-shard-b" }; $puerto = $shardPort }
    "03-mongos.js" { $contenedor = "mongos";     $puerto = "27017" }
}

$envArgs = @()
foreach ($k in "PC1_IP", "PC2_IP", "PC3_IP", "MONGO_ADMIN_PASSWORD", "MONGO_APP_PASSWORD", "MONGO_EXPORTER_PASSWORD") {
    if ($vars.ContainsKey($k)) { $envArgs += @("-e", "$k=$($vars[$k])") }
}
$envArgs += @("-e", "SHARD_NAME=$shardName", "-e", "SHARD_PORT=$shardPort")

Write-Host "==> $Script en $contenedor (puerto $puerto)" -ForegroundColor Cyan
docker cp (Join-Path $aqui $Script) "${contenedor}:/tmp/$Script"
docker exec @envArgs $contenedor mongosh --quiet --port $puerto --file "/tmp/$Script"
