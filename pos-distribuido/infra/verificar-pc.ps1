<#
  infra/verificar-pc.ps1 - Revisa que ESTA PC este lista para el dia de integracion.
  No cambia nada: solo revisa y dice que falta.

  Uso, desde la carpeta pos-distribuido:
    powershell -ExecutionPolicy Bypass -File infra\verificar-pc.ps1 -PC 1     (o 2, o 3)

  Opcion -DiaIntegracion: ademas exige que infra\.env tenga las IP reales de esta red.
#>
param(
    [Parameter(Mandatory = $true)][ValidateSet(1, 2, 3)][int]$PC,
    [switch]$DiaIntegracion
)
$ErrorActionPreference = "Continue"
$infra = $PSScriptRoot
$raiz = Split-Path -Parent $infra
$faltan = 0

function Ok($msg)    { Write-Host "  OK     $msg" -ForegroundColor Green }
function Falta($msg) { Write-Host "  FALTA  $msg" -ForegroundColor Red; $script:faltan++ }
function Aviso($msg) { Write-Host "  AVISO  $msg" -ForegroundColor Yellow }

Write-Host "`n=== Verificando PC$PC ===" -ForegroundColor Cyan

# 1. Docker
Write-Host "`n[1] Docker"
$null = docker info 2>$null
if ($LASTEXITCODE -eq 0) { Ok "Docker Desktop esta corriendo" } else { Falta "Docker Desktop no responde (abrelo y espera a que diga Running)" }

# 2. Imagenes descargadas
Write-Host "`n[2] Imagenes de infra\pc$PC"
$compose = Join-Path $infra "pc$PC\docker-compose.yml"
$ejemplo = Join-Path $infra ".env.example"
$imagenes = docker compose -f $compose --env-file $ejemplo config --images 2>$null | Sort-Object -Unique
if (-not $imagenes) { Falta "No pude leer $compose" }
foreach ($img in $imagenes) {
    $null = docker image inspect $img 2>$null
    if ($LASTEXITCODE -eq 0) { Ok $img } else { Falta "$img no esta descargada (cd infra\pc$PC; docker compose --env-file ..\.env.example pull)" }
}

# 3. infra\.env
Write-Host "`n[3] infra\.env"
$envFile = Join-Path $infra ".env"
$vars = @{}
if (-not (Test-Path $envFile)) {
    Falta "No existe infra\.env (es el mismo para las 3 PCs; lo pasa el equipo por USB o chat privado)"
} else {
    foreach ($linea in Get-Content $envFile) {
        $l = $linea.Trim()
        if ($l -and -not $l.StartsWith("#") -and $l.Contains("=")) { $k, $v = $l.Split("=", 2); $vars[$k.Trim()] = $v.Trim() }
    }
    $claves = "PC1_IP", "PC2_IP", "PC3_IP", "MYSQL_ROOT_PASSWORD", "MYSQL_REPL_PASSWORD", "MYSQL_APP_PASSWORD",
              "MYSQL_EXPORTER_PASSWORD", "PG_SUPERUSER_PASSWORD", "PG_REPL_PASSWORD", "PG_APP_PASSWORD",
              "PG_EXPORTER_PASSWORD", "MONGO_ADMIN_PASSWORD", "MONGO_APP_PASSWORD", "MONGO_EXPORTER_PASSWORD",
              "GRAFANA_ADMIN_PASSWORD"
    $malas = @()
    foreach ($k in $claves) { if (-not $vars[$k] -or $vars[$k] -eq "cambia_esto") { $malas += $k } }
    if ($malas.Count -eq 0) { Ok "las $($claves.Count) variables tienen valor" } else { Falta ("sin valor o con 'cambia_esto': " + ($malas -join ", ")) }
    foreach ($f in "FAKE_MYSQL", "FAKE_POSTGRES", "FAKE_MONGO") {
        if ($vars[$f] -and $vars[$f] -notin @("0", "false", "False")) { Falta "$f=$($vars[$f]) (debe ser 0 para usar las BD reales)" }
    }
    $miIp = $vars["PC${PC}_IP"]
    $ipsLocales = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { $_.IPAddress })
    if ($miIp -and $ipsLocales -contains $miIp) { Ok "PC${PC}_IP=$miIp es una IP de esta PC" }
    elseif ($DiaIntegracion) { Falta "PC${PC}_IP=$miIp no es una IP de esta PC (ipconfig): $($ipsLocales -join ', ')" }
    else { Aviso "PC${PC}_IP=$miIp todavia no es una IP de esta PC (normal antes de estar en la misma red)" }
}

# 4. keyFile de Mongo
Write-Host "`n[4] keyFile de MongoDB"
$kf = Join-Path $infra "mongo\keyfile\mongo-keyfile"
if (Test-Path $kf) {
    $hash = (Get-FileHash $kf -Algorithm SHA256).Hash.Substring(0, 12)
    Ok "existe (huella $hash; debe ser LA MISMA en las 3 PCs)"
} else { Falta "no existe infra\mongo\keyfile\mongo-keyfile (lo genera Rodrigo una vez y lo copia igual a las 3)" }

# 5. Puertos libres
Write-Host "`n[5] Puertos que usaran los contenedores de PC$PC"
$grafana = if ($vars["GRAFANA_PORT"]) { [int]$vars["GRAFANA_PORT"] } else { 3000 }
$puertos = @{ 1 = @(3306, 27017, 27018, 27019, 9090, $grafana); 2 = @(5432, 27017, 27018, 27019, 8000); 3 = @(3306, 5432, 27018, 27019, 8000) }[$PC]
$nuestros = "mysql-primary", "mysql-replica", "pg-primary", "pg-standby", "mongo-cfg", "mongo-shard-a", "mongos", "prometheus", "grafana"
foreach ($p in $puertos) {
    # Docker Desktop publica los puertos sin que aparezcan en Get-NetTCPConnection: revisar Docker primero
    # (sin comillas dentro de --format: PowerShell 5.1 las rompe al pasarlas a docker)
    $cont = docker ps --filter "publish=$p" --format "{{.Names}}|{{.Labels}}" 2>$null | Select-Object -First 1
    if ($cont) {
        $nombre, $etiquetas = $cont.Split("|", 2)
        $proyecto = if ($etiquetas -match "com\.docker\.compose\.project=([^,]+)") { $Matches[1] } else { "ninguno" }
        if ($nombre -in $nuestros -and $proyecto -eq "pc$PC") { Ok "$p lo usa $nombre (ya es nuestro)" }
        else { Falta "$p lo ocupa el contenedor '$nombre' (proyecto '$proyecto'); detenlo: docker stop $nombre" }
        continue
    }
    $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { Ok "$p libre"; continue }
    $proc = (Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue).ProcessName
    $extra = if ($p -eq 8000) { " (si es la API de este equipo corriendo, esta bien)" }
             elseif ($proc -eq "mysqld") { " (MySQL instalado en Windows: Stop-Service con el nombre de Get-Service *mysql*, como administrador)" }
             elseif ($proc -like "postgres*") { " (PostgreSQL instalado en Windows: detener su servicio, como administrador)" }
             else { "" }
    Falta "$p lo ocupa el programa '$proc' (PID $($c.OwningProcess))$extra"
}

# 6. windows_exporter
Write-Host "`n[6] windows_exporter (puerto 9182)"
$svc = Get-Service windows_exporter -ErrorAction SilentlyContinue
if (-not $svc) { Falta "no esta instalado (windows_exporter-0.32.2-amd64.msi de GitHub)" }
elseif ($svc.Status -ne "Running") { Falta "instalado pero detenido (Start-Service windows_exporter como administrador)" }
else {
    try {
        $m = (Invoke-WebRequest http://localhost:9182/metrics -UseBasicParsing -TimeoutSec 5).Content
        if ($m -match "windows_cpu_time_seconds_total" -and $m -match "windows_memory_physical_free_bytes") { Ok "corriendo y con las metricas que usa el tablero" }
        else { Falta "corriendo, pero sin windows_cpu_time_seconds_total / windows_memory_physical_free_bytes (usa la 0.32.2)" }
    } catch { Falta "el servicio corre pero http://localhost:9182/metrics no responde" }
}

# 7. Firewall y red
Write-Host "`n[7] Firewall y red"
$regla = Get-NetFirewallRule -DisplayName "POS-Distribuido" -ErrorAction SilentlyContinue
if ($regla) {
    $abiertos = ($regla | Get-NetFirewallPortFilter).LocalPort -join ","
    $necesarios = $puertos + 9182
    $sinAbrir = @()
    foreach ($p in $necesarios) {
        $cubierto = $false
        foreach ($r in ($abiertos -split ",")) {
            if ($r -match "^(\d+)-(\d+)$") { if ($p -ge [int]$Matches[1] -and $p -le [int]$Matches[2]) { $cubierto = $true } }
            elseif ($r -eq "$p") { $cubierto = $true }
        }
        if (-not $cubierto) { $sinAbrir += $p }
    }
    if ($sinAbrir.Count -eq 0) { Ok "regla POS-Distribuido abre $abiertos" } else { Falta ("la regla POS-Distribuido no abre: " + ($sinAbrir -join ", ")) }
} else { Falta "no existe la regla de firewall POS-Distribuido (ver DIA-INTEGRACION, fase 1; requiere administrador)" }
# La red que importa es la de la IP de esta PC en .env; si no, la que tiene salida a Internet (no Tailscale/VPN)
$perfil = $null
if ($miIp) {
    $alias = (Get-NetIPAddress -IPAddress $miIp -ErrorAction SilentlyContinue).InterfaceAlias
    if ($alias) { $perfil = Get-NetConnectionProfile -InterfaceAlias $alias -ErrorAction SilentlyContinue }
}
if (-not $perfil) { $perfil = Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.IPv4Connectivity -eq "Internet" } | Select-Object -First 1 }
if ($perfil -and $perfil.NetworkCategory -eq "Private") { Ok "red '$($perfil.Name)' ($($perfil.InterfaceAlias)) es Privada" }
elseif ($perfil) {
    $msg = "red '$($perfil.Name)' ($($perfil.InterfaceAlias)) es $($perfil.NetworkCategory); debe ser Privada: Set-NetConnectionProfile -InterfaceAlias '$($perfil.InterfaceAlias)' -NetworkCategory Private (administrador)"
    if ($DiaIntegracion) { Falta $msg } else { Aviso $msg }
}

# 8. Python
Write-Host "`n[8] Python (.venv en pos-distribuido)"
$py = Join-Path $raiz ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Falta "no existe pos-distribuido\.venv (python -m venv .venv)" }
else {
    $mods = @{ 1 = "pymysql,faker,cryptography"; 2 = "psycopg,psycopg_pool,fastapi,uvicorn,pymongo,pymysql,prometheus_client,pydantic_settings,faker,pytest"; 3 = "pymongo,pymysql,psycopg,psycopg_pool,fastapi,uvicorn,prometheus_client,pydantic_settings,httpx,faker" }[$PC]
    $null = & $py -c "import $mods" 2>$null
    if ($LASTEXITCODE -eq 0) { Ok ".venv con los paquetes de PC$PC" } else { Falta ".venv sin todos los paquetes ($mods); ver la seccion de preparacion de tu md" }
}

Write-Host ""
if ($faltan -eq 0) { Write-Host "PC$PC LISTA" -ForegroundColor Green } else { Write-Host "PC${PC}: faltan $faltan cosas" -ForegroundColor Red }
exit $faltan
