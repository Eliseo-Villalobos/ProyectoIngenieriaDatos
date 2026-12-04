# Muestra el estado del MySQL de ESTA PC: rol, replicacion y conteos.
#
#   powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\estado.ps1
#
# Si no se indica -Container, revisa mysql-primary y mysql-replica (los que esten corriendo aqui).

param([string]$Container)
. "$PSScriptRoot\comun.ps1"

$lista = @()
if ($Container) { $lista = @($Container) }
else {
    foreach ($c in 'mysql-primary', 'mysql-replica') {
        $r = docker inspect -f '{{.State.Running}}' $c 2>$null
        if ($LASTEXITCODE -eq 0 -and $r -eq 'true') { $lista += $c }
    }
}
if ($lista.Count -eq 0) { throw 'No hay contenedores de MySQL corriendo en esta PC.' }

foreach ($c in $lista) {
    Write-Paso "Rol de $c"
    Show-Rol $c

    Write-Paso "Replicacion en $c"
    Show-ReplicaStatus $c

    $hay = Get-MySqlValue $c "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='pos_ventas'"
    if ($hay -eq '0') { Write-Aviso 'Todavia no existe pos_ventas.'; continue }

    Write-Paso "Conteos en $c"
    $sql = @"
SELECT 'empleados' AS tabla, COUNT(*) AS registros FROM pos_ventas.empleados
UNION ALL SELECT 'cliente_identidad', COUNT(*) FROM pos_ventas.cliente_identidad
UNION ALL SELECT 'cliente_contacto',  COUNT(*) FROM pos_ventas.cliente_contacto
UNION ALL SELECT 'turnos_caja',       COUNT(*) FROM pos_ventas.turnos_caja
UNION ALL SELECT 'ventas',            COUNT(*) FROM pos_ventas.ventas
UNION ALL SELECT 'detalle_venta',     COUNT(*) FROM pos_ventas.detalle_venta
UNION ALL SELECT 'pagos',             COUNT(*) FROM pos_ventas.pagos
UNION ALL SELECT 'TOTAL', (SELECT COUNT(*) FROM pos_ventas.empleados) + (SELECT COUNT(*) FROM pos_ventas.cliente_identidad)
  + (SELECT COUNT(*) FROM pos_ventas.cliente_contacto) + (SELECT COUNT(*) FROM pos_ventas.turnos_caja)
  + (SELECT COUNT(*) FROM pos_ventas.ventas) + (SELECT COUNT(*) FROM pos_ventas.detalle_venta)
  + (SELECT COUNT(*) FROM pos_ventas.pagos);
"@
    Invoke-MySql $c $sql | Out-Host
}
