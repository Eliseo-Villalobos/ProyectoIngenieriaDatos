# PASO 2 - Se corre en PC3, con el contenedor mysql-replica ya levantado
# y DESPUES del paso 1 en PC1. Conecta la replica al primario con GTID.
#
#   powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\2-preparar-replica.ps1
#
# -SourceHost por defecto es PC1_IP de infra\.env

param(
    [string]$Container = 'mysql-replica',
    [string]$SourceHost,
    [int]$SourcePort = 3306,
    [switch]$Force
)
. "$PSScriptRoot\comun.ps1"
if (-not $SourceHost) { $SourceHost = $Cfg.PC1_IP }

Write-Paso "Revisando $Container"
Assert-Running $Container
Wait-MySql $Container

$existe = Get-MySqlValue $Container "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='pos_ventas'"
if ($existe -ne '0' -and -not $Force) {
    throw "La replica ya tiene pos_ventas: ya estaba configurada. Para revisarla usa estado.ps1. Usa -Force solo si la vas a rehacer desde cero (borra el volumen antes)."
}

Write-Paso "Conectando la replica a ${SourceHost}:$SourcePort"
$sql = @"
STOP REPLICA;
RESET REPLICA ALL;
RESET BINARY LOGS AND GTIDS;
CHANGE REPLICATION SOURCE TO
  SOURCE_HOST = '$SourceHost',
  SOURCE_PORT = $SourcePort,
  SOURCE_USER = 'repl',
  SOURCE_PASSWORD = '$($Cfg.MYSQL_REPL_PASSWORD)',
  SOURCE_AUTO_POSITION = 1,
  GET_SOURCE_PUBLIC_KEY = 1,
  SOURCE_CONNECT_RETRY = 10,
  SOURCE_RETRY_COUNT = 8640;
START REPLICA;
SET PERSIST read_only = ON;
SET PERSIST super_read_only = ON;
"@
Invoke-MySql $Container $sql | Out-Host

Start-Sleep -Seconds 4
Write-Paso 'Estado de la replicacion'
Show-ReplicaStatus $Container
Show-Rol $Container

Write-Host ''
Write-Host 'Debe decir Replica_IO_Running: Yes y Replica_SQL_Running: Yes.'
Write-Host 'Si IO dice Connecting: revisa firewall/IP de PC1 (Test-NetConnection <PC1_IP> -Port 3306).'
Write-Ok 'Siguiente: en PC1 corre 3-crear-esquema.ps1'
