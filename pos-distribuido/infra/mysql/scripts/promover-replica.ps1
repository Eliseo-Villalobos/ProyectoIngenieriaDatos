# FAILOVER - Se corre en PC3 cuando el primario (PC1) se cayo.
# Convierte la replica en el nuevo primario. La API lo detecta sola
# (busca el nodo con super_read_only = 0).
#
#   powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\promover-replica.ps1

param([string]$Container = 'mysql-replica')
. "$PSScriptRoot\comun.ps1"

Assert-Running $Container

Write-Paso 'Estado antes de promover'
Show-ReplicaStatus $Container
Show-Rol $Container

Write-Paso "Promoviendo $Container a PRIMARIO"
$sql = @"
STOP REPLICA;
RESET REPLICA ALL;
SET PERSIST super_read_only = OFF;
SET PERSIST read_only = OFF;
SELECT NOW() AS promovido_en, @@global.gtid_executed AS gtid_executed;
"@
Invoke-MySql $Container $sql | Out-Host

Write-Paso 'Estado despues'
Show-Rol $Container
Write-Ok 'Promovido. Cuando PC1 regrese, en PC1 corre reincorporar-como-replica.ps1 (NO lo uses como primario otra vez).'
