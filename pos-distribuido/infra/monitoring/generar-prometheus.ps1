# Genera infra\monitoring\prometheus.yml a partir de la plantilla y de infra\.env.
# Correr en PC1 antes de levantar Prometheus (y cada vez que cambien las IP).
#
#   powershell -ExecutionPolicy Bypass -File infra\monitoring\generar-prometheus.ps1
#
# Si Prometheus ya esta corriendo, despues recarga la configuracion con:
#   Invoke-RestMethod -Method Post http://localhost:9090/-/reload

$ErrorActionPreference = 'Stop'
$infra = Split-Path -Parent $PSScriptRoot
$envPath = $env:POS_ENV_FILE
if (-not $envPath) { $envPath = Join-Path $infra '.env' }
if (-not (Test-Path $envPath)) { throw "No encuentro $envPath" }

$cfg = @{}
foreach ($line in Get-Content $envPath) {
    $l = $line.Trim()
    if ($l -eq '' -or $l.StartsWith('#')) { continue }
    $i = $l.IndexOf('=')
    if ($i -gt 0) { $cfg[$l.Substring(0, $i).Trim()] = $l.Substring($i + 1).Trim() }
}

$texto = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'prometheus.template.yml'))
foreach ($k in 'PC1_IP', 'PC2_IP', 'PC3_IP') {
    if (-not $cfg[$k]) { throw "Falta $k en $envPath" }
    $texto = $texto.Replace("__${k}__", $cfg[$k])
}
$destino = Join-Path $PSScriptRoot 'prometheus.yml'
[IO.File]::WriteAllText($destino, $texto, (New-Object Text.UTF8Encoding $false))
Write-Host "Generado $destino con PC1=$($cfg.PC1_IP) PC2=$($cfg.PC2_IP) PC3=$($cfg.PC3_IP)" -ForegroundColor Green
