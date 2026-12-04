# RECUPERACION - Se corre en la PC del primario VIEJO cuando regresa despues de un failover.
# Lo convierte en replica del nuevo primario. GTID calcula solo desde donde seguir.
#
#   En PC1 (despues de promover PC3):
#   powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\reincorporar-como-replica.ps1
#
# -SourceHost por defecto es PC3_IP (el nuevo primario).

param(
    [string]$Container = 'mysql-primary',
    [string]$SourceHost,
    [int]$SourcePort = 3306
)
. "$PSScriptRoot\comun.ps1"
if (-not $SourceHost) { $SourceHost = $Cfg.PC3_IP }

Assert-Running $Container
Wait-MySql $Container

# 1) Que este nodo no se vuelva a usar como primario mientras se reincorpora
Invoke-MySql $Container 'SET PERSIST read_only = ON; SET PERSIST super_read_only = ON;' | Out-Null

# 2) Revisar transacciones "errantes": cosas que este nodo tiene y el nuevo primario no
Write-Paso "Comparando GTID con ${SourceHost}:$SourcePort"
$local = Get-MySqlValue $Container 'SELECT @@global.gtid_executed'
$remoto = docker exec -e "MYSQL_PWD=$($Cfg.MYSQL_ROOT_PASSWORD)" $Container `
    mysql -uroot -h $SourceHost -P $SourcePort --protocol=TCP -N -B -e 'SELECT @@global.gtid_executed'
if ($LASTEXITCODE -ne 0) { throw "No pude conectarme al nuevo primario ${SourceHost}:$SourcePort." }
$remoto = (($remoto | Out-String).Trim()) -replace '\s', ''
$local = $local -replace '\s', ''
$subset = Get-MySqlValue $Container "SELECT GTID_SUBSET('$local', '$remoto')"
if ($subset -ne '1') {
    Write-Aviso 'Este nodo tiene transacciones que el nuevo primario NO tiene (GTID errantes).'
    Write-Aviso "Local:  $local"
    Write-Aviso "Remoto: $remoto"
    throw 'No es seguro reincorporarlo asi. Reconstruyelo: borra su volumen, levantalo vacio y repite 2-preparar-replica.ps1 apuntando al nuevo primario. Anotalo en la bitacora.'
}
Write-Ok 'Sin GTID errantes.'

# 3) Conectarlo como replica
Write-Paso "Conectando $Container como replica de ${SourceHost}:$SourcePort"
$sql = @"
STOP REPLICA;
RESET REPLICA ALL;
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
"@
Invoke-MySql $Container $sql | Out-Host
Start-Sleep -Seconds 4
Show-ReplicaStatus $Container
Show-Rol $Container
Write-Ok 'Reincorporado como replica.'
