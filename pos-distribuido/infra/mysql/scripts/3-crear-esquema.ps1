# PASO 3 - Se corre en PC1 (primario), DESPUES de que la replica este conectada.
# Crea pos_ventas (7 tablas + vista) y los usuarios pos_app y exporter.
# Todo llega a la replica por replicacion.
#
#   powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\3-crear-esquema.ps1

param([string]$Container = 'mysql-primary')
. "$PSScriptRoot\comun.ps1"

Assert-Running $Container
Wait-MySql $Container

$ro = Get-MySqlValue $Container 'SELECT @@global.super_read_only'
if ($ro -eq '1') { throw "$Container es de solo lectura (replica). El esquema se crea en el PRIMARIO." }

Write-Paso 'Creando esquema pos_ventas'
Invoke-MySqlFile $Container (Join-Path $script:SqlDir 'schema.sql') | Out-Host

Write-Paso 'Creando usuarios pos_app y exporter'
$usuarios = [IO.File]::ReadAllText((Join-Path $script:SqlDir 'usuarios.sql'))
$usuarios = $usuarios.Replace('__MYSQL_APP_PASSWORD__', $Cfg.MYSQL_APP_PASSWORD)
$usuarios = $usuarios.Replace('__MYSQL_EXPORTER_PASSWORD__', $Cfg.MYSQL_EXPORTER_PASSWORD)
Invoke-MySql $Container $usuarios | Out-Host

Write-Paso 'Tablas creadas'
Invoke-MySql $Container "SELECT table_name AS tabla, table_type AS tipo FROM information_schema.tables WHERE table_schema='pos_ventas' ORDER BY table_type, table_name;" | Out-Host

Write-Ok 'Esquema listo. Siguiente: cargar datos con  python datagen\gen_mysql.py'
