# PASO 1 - Se corre en PC1, con el contenedor mysql-primary ya levantado.
# Limpia el historial de la inicializacion y crea el usuario de replicacion.
#
#   powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\1-preparar-primario.ps1

param(
    [string]$Container = 'mysql-primary',
    [switch]$Force
)
. "$PSScriptRoot\comun.ps1"

Write-Paso "Revisando $Container"
Assert-Running $Container
Wait-MySql $Container

$existe = Get-MySqlValue $Container "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='pos_ventas'"
if ($existe -ne '0' -and -not $Force) {
    throw "pos_ventas ya existe en $Container. Este paso borra el historial de binlogs y dejaria la replica inconsistente. Usa -Force solo si vas a reconstruir todo."
}

Write-Paso 'Reiniciando binlogs/GTID y creando el usuario repl'
$sql = @"
RESET BINARY LOGS AND GTIDS;
CREATE USER IF NOT EXISTS 'repl'@'%' IDENTIFIED BY '$($Cfg.MYSQL_REPL_PASSWORD)';
GRANT REPLICATION SLAVE ON *.* TO 'repl'@'%';
SELECT @@server_id AS server_id, @@gtid_mode AS gtid_mode, @@log_bin AS log_bin, @@global.gtid_executed AS gtid_executed;
"@
Invoke-MySql $Container $sql | Out-Host

Write-Ok 'Primario listo. Siguiente: en PC3 corre 2-preparar-replica.ps1'
