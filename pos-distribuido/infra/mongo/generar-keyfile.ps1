<#
  infra/mongo/generar-keyfile.ps1 — Genera el keyFile de autenticación interna del clúster Mongo.

  Córrelo UNA sola vez (en una PC) y copia el MISMO archivo a infra\mongo\keyfile\ en las otras dos
  por USB o chat privado. La carpeta keyfile/ está en .gitignore: NUNCA se sube a GitHub.

  Equivale a:  openssl rand -base64 756 > infra/mongo/keyfile/mongo-keyfile   (Git Bash)
#>
$ErrorActionPreference = "Stop"
$dir = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "keyfile"
$archivo = Join-Path $dir "mongo-keyfile"
if (Test-Path $archivo) { throw "Ya existe $archivo. Bórralo a mano si de verdad quieres uno nuevo (y cópialo a las 3 PCs)." }
New-Item -ItemType Directory -Force $dir | Out-Null

$bytes = New-Object byte[] 756
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$b64 = [Convert]::ToBase64String($bytes)
# Sin BOM y con saltos LF (mongod solo acepta caracteres base64 y espacios)
$lineas = ($b64 -split "(.{76})" | Where-Object { $_ }) -join "`n"
[System.IO.File]::WriteAllText($archivo, $lineas + "`n", (New-Object System.Text.UTF8Encoding $false))
Write-Host "keyFile creado en $archivo ($((Get-Item $archivo).Length) bytes). Cópialo IGUAL a las otras 2 PCs." -ForegroundColor Green
