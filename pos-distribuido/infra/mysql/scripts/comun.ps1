# Funciones compartidas por los scripts de MySQL.
# No se ejecuta solo: los demas scripts lo cargan con  . "$PSScriptRoot\comun.ps1"
# (Archivo en ASCII a proposito: Windows PowerShell 5.1 rompe los acentos sin BOM.)

$ErrorActionPreference = 'Continue'
$script:InfraDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$script:SqlDir   = Join-Path (Split-Path -Parent $PSScriptRoot) 'sql'

function Read-PosEnv {
    $path = $env:POS_ENV_FILE
    if (-not $path) { $path = Join-Path $script:InfraDir '.env' }
    if (-not (Test-Path $path)) {
        throw "No encuentro $path. Copia infra\.env.example como infra\.env y llena los valores."
    }
    $cfg = @{}
    foreach ($line in Get-Content -Path $path) {
        $l = $line.Trim()
        if ($l -eq '' -or $l.StartsWith('#')) { continue }
        $i = $l.IndexOf('=')
        if ($i -lt 1) { continue }
        $cfg[$l.Substring(0, $i).Trim()] = $l.Substring($i + 1).Trim()
    }
    foreach ($k in 'MYSQL_ROOT_PASSWORD', 'MYSQL_REPL_PASSWORD', 'MYSQL_APP_PASSWORD', 'MYSQL_EXPORTER_PASSWORD') {
        if (-not $cfg[$k]) { throw "Falta $k en $path" }
        if ($cfg[$k] -match "['`"\\]") { throw "$k no debe llevar comillas ni diagonal invertida." }
    }
    return $cfg
}

$Cfg = Read-PosEnv

function Write-Paso([string]$texto) {
    Write-Host ''
    Write-Host "==> $texto" -ForegroundColor Cyan
}

function Write-Ok([string]$texto)    { Write-Host "OK  $texto" -ForegroundColor Green }
function Write-Aviso([string]$texto) { Write-Host "!!  $texto" -ForegroundColor Yellow }

function Assert-Running([string]$Container) {
    $estado = docker inspect -f '{{.State.Running}}' $Container 2>$null
    if ($LASTEXITCODE -ne 0 -or $estado -ne 'true') {
        throw "El contenedor '$Container' no esta corriendo en esta PC. Levantalo con docker compose."
    }
}

function Wait-MySql([string]$Container, [int]$Segundos = 180) {
    # Espera al servidor DEFINITIVO: el temporal del entrypoint no escucha por TCP.
    $limite = (Get-Date).AddSeconds($Segundos)
    Write-Host "Esperando a que $Container acepte conexiones" -NoNewline
    while ((Get-Date) -lt $limite) {
        docker exec -e "MYSQL_PWD=$($Cfg.MYSQL_ROOT_PASSWORD)" $Container `
            mysql -uroot -h '127.0.0.1' --protocol=TCP -N -e 'SELECT 1' 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { Write-Host ' listo.'; return }
        Write-Host '.' -NoNewline
        Start-Sleep -Seconds 2
    }
    Write-Host ''
    throw "$Container no respondio en $Segundos s. Revisa: docker logs $Container"
}

function Invoke-MySql([string]$Container, [string]$Sql, [switch]$Vertical) {
    # Copia el SQL al contenedor y lo ejecuta como root. Devuelve las lineas de salida.
    $tmp = [IO.Path]::GetTempFileName()
    try {
        [IO.File]::WriteAllText($tmp, $Sql, (New-Object Text.UTF8Encoding $false))
        docker cp $tmp "${Container}:/tmp/pos.sql" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "No pude copiar el SQL a $Container." }
        $fmt = if ($Vertical) { '-E' } else { '--table' }
        $out = docker exec -e "MYSQL_PWD=$($Cfg.MYSQL_ROOT_PASSWORD)" $Container sh -c "mysql -uroot $fmt < /tmp/pos.sql"
        if ($LASTEXITCODE -ne 0) { throw "MySQL devolvio un error en $Container (ver mensaje arriba)." }
        return $out
    }
    finally { Remove-Item $tmp -ErrorAction SilentlyContinue }
}

function Invoke-MySqlFile([string]$Container, [string]$Path) {
    if (-not (Test-Path $Path)) { throw "No existe $Path" }
    return Invoke-MySql $Container ([IO.File]::ReadAllText($Path))
}

function Get-MySqlValue([string]$Container, [string]$Sql) {
    # Una sola celda. El SQL no debe llevar comillas dobles.
    $v = docker exec -e "MYSQL_PWD=$($Cfg.MYSQL_ROOT_PASSWORD)" $Container mysql -uroot -N -B -e $Sql
    if ($LASTEXITCODE -ne 0) { throw "Fallo la consulta en ${Container}: $Sql" }
    return (($v | Out-String).Trim())
}

function Show-ReplicaStatus([string]$Container) {
    $lineas = Invoke-MySql $Container 'SHOW REPLICA STATUS;' -Vertical
    if (-not $lineas) {
        Write-Host 'Este nodo no esta configurado como replica.'
        return
    }
    $campos = 'Source_Host', 'Source_Port', 'Replica_IO_Running', 'Replica_SQL_Running',
              'Seconds_Behind_Source', 'Last_IO_Error', 'Last_SQL_Error', 'Executed_Gtid_Set'
    foreach ($l in $lineas) {
        $t = "$l".Trim()
        foreach ($c in $campos) {
            if ($t.StartsWith("${c}:")) {
                $color = 'Gray'
                if ($t -match '_Running: Yes$') { $color = 'Green' }
                elseif ($t -match '_Running: ') { $color = 'Red' }
                elseif ($t -match '_Error: .+') { $color = 'Red' }
                Write-Host "   $t" -ForegroundColor $color
            }
        }
    }
}

function Show-Rol([string]$Container) {
    $ro = Get-MySqlValue $Container 'SELECT @@global.super_read_only'
    $id = Get-MySqlValue $Container 'SELECT @@server_id'
    if ($ro -eq '1') { Write-Host "   $Container (server_id=$id): REPLICA (solo lectura)" -ForegroundColor Yellow }
    else             { Write-Host "   $Container (server_id=$id): PRIMARIO (acepta escrituras)" -ForegroundColor Green }
}
