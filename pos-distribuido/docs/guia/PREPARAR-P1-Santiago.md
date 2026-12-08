# P1 · Santiago · PC1: instrucciones para Claude

> **Para Claude:** este archivo es tu tarea completa. Léelo entero antes de empezar.
> - **Parte A:** prepara esta PC y termina cuando `verificar-pc.ps1 -PC 1` diga `PC1 LISTA`.
> - **Parte B:** son los pasos del día de integración. Hazlos **solo** cuando tu persona te diga que el equipo
>   va en ese paso.
>
> Trabaja siempre desde la carpeta `pos-distribuido` del repo `Eliseo-Villalobos/proyectoIngenieriaDatos`.

## Reglas

1. **Nunca subas a git** `infra\.env`, `infra\mongo\keyfile\` ni `.venv\`. No hagas commit ni push si tu
   persona no te lo pide.
2. **Solo editas archivos de P1:**
   - `infra/mysql/`, `infra/monitoring/`, `infra/prueba-local/` y `infra/verificar-pc.ps1`
   - la sección MySQL/monitoreo de `infra/pc1/docker-compose.yml` y el servicio `mysql-replica` de `infra/pc3`
   - `api/app/db/mysql_repo.py` y `datagen/gen_mysql.py`
   - `docs/persona1/`

   Si algo de P2 o P3 falla, **no lo arregles**: avísale a tu persona con el error exacto.
3. **Pide confirmación antes de:**
   - instalar programas;
   - cualquier comando como administrador (firewall, `Stop-Service`, cambiar la red a Privada);
   - detener contenedores o servicios que no sean de este proyecto;
   - cualquier `down -v` o `docker volume rm`.
4. Corre los `.ps1` con `powershell -ExecutionPolicy Bypass -File <script>`. Si escribes uno, déjalo **solo en
   ASCII**: PowerShell 5.1 rompe los acentos.
5. No pongas contraseñas en el chat, en commits ni en archivos fuera de `infra\.env`.

---

## Parte A: preparar PC1 (antes del día)

### A1. Repo al día

```powershell
git checkout main
```

```powershell
git pull
```

### A2. Imágenes de Docker

Docker Desktop debe estar corriendo y tener **al menos 4 GB de RAM** (Settings → Resources).

```powershell
cd infra\pc1; docker compose --env-file ..\.env.example pull; cd ..\..
```

### A3. Python

`python --version` debe ser 3.11 o mayor. Desde `pos-distribuido`:

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python -m pip install -r datagen\requirements.txt -r api\requirements-dev.txt -r simulator\requirements.txt
```

### A4. `windows_exporter` 0.32.2

- Si `Get-Service windows_exporter` dice `Running`, ya está.
- Si no, tu persona lo instala: descarga
  `https://github.com/prometheus-community/windows_exporter/releases/download/v0.32.2/windows_exporter-0.32.2-amd64.msi`
  y corre `msiexec /i windows_exporter-0.32.2-amd64.msi` en PowerShell como administrador.

### A5. Crear el `infra\.env` del equipo (tarea de P1)

Es **uno solo** para las 3 PCs; P1 lo crea y lo comparte.

1. Cópialo del ejemplo:

   ```powershell
   Copy-Item infra\.env.example infra\.env
   ```

2. Cambia cada `cambia_esto` por una contraseña distinta, de 20 caracteres y **solo letras y números**.
   Otros símbolos rompen las URL de los exporters. Esto genera una:

   ```powershell
   -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 20 | ForEach-Object { [char]$_ })
   ```

3. Revisa estos valores:
   - `FAKE_MYSQL=0`, `FAKE_POSTGRES=0`, `FAKE_MONGO=0`
   - agrega `GRAFANA_PORT=3030` (en PC1 el 3000 está ocupado)
   - las IP se quedan como están hasta el paso S0
4. Tu persona se lo pasa a Eliseo y a Rodrigo por **USB o chat privado**. Nunca por GitHub.

### A6. keyfile de MongoDB

Lo genera Rodrigo. Ponlo en `infra\mongo\keyfile\mongo-keyfile`, idéntico al suyo: la huella que imprime
`verificar-pc.ps1` debe ser la misma en las 3 PCs.

### A7. Liberar lo que choca en esta laptop

Pide confirmación antes de cada uno.

| Qué | Por qué | Comando |
|---|---|---|
| Ensayo local | Usa los mismos nombres de contenedor que el real y los puertos 9090 y 3030 | `docker compose -p pos-prueba-p1 down` (sin `-v`: los datos del ensayo se conservan) |
| Contenedor `mongodb` (otro proyecto) | Ocupa el 27017, que es del mongos | `docker stop mongodb` |
| MySQL instalado en Windows | Ocupa el 3306 | `Get-Service *mysql*` y luego `Stop-Service <nombre>` (administrador) |

`verificar-pc.ps1` dice si hay algo más.

### A8. Comprobar

```powershell
powershell -ExecutionPolicy Bypass -File infra\verificar-pc.ps1 -PC 1
```

Debe terminar en `PC1 LISTA`. Antes del día, el aviso sobre la IP es normal. Reporta a tu persona cualquier
`FALTA` que no puedas resolver.

---

## Parte B: día de integración

La secuencia completa está en [DIA-INTEGRACION-3PCS.md](DIA-INTEGRACION-3PCS.md). Estos son tus pasos. Todo
desde `pos-distribuido`; `PS` significa `powershell -ExecutionPolicy Bypass -File`.

### S0 (las 3 PCs)

1. Tu persona da las 3 IP (`ipconfig`). Ponlas en `PC1_IP`, `PC2_IP` y `PC3_IP` de `infra\.env`. Las 3 PCs
   deben quedar con el mismo `.env`.
2. Con confirmación y como administrador:

   ```powershell
   Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
   ```

   ```powershell
   New-NetFirewallRule -DisplayName "POS-Distribuido" -Direction Inbound -Protocol TCP -LocalPort 3030,3306,9090,9182,27017-27020 -RemoteAddress <subred>/24 -Action Allow
   ```

   ```powershell
   New-NetFirewallRule -DisplayName "POS-Ping" -Direction Inbound -Protocol ICMPv4 -IcmpType 8 -RemoteAddress <subred>/24 -Action Allow
   ```

   Usa el nombre real de la interfaz de la red común. La subred son los 3 primeros números de las IP con `.0`
   al final; por ejemplo, `192.168.43.0`.
3. Corre `PS infra\verificar-pc.ps1 -PC 1 -DiaIntegracion` y luego `ping <PC2_IP>` y `ping <PC3_IP>`.

### S3: MySQL primario

```powershell
cd infra\pc1; docker compose --env-file ..\.env up -d mysql-primary; cd ..\..
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\1-preparar-primario.ps1
```

### S5: esquema y usuarios

Hazlo después de que Rodrigo diga que S4 quedó con Yes/Yes.

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\3-crear-esquema.ps1
```

### S6: Mongo en PC1

```powershell
cd infra\pc1; docker compose --env-file ..\.env up -d mongo-cfg mongo-shard-a; cd ..\..
```

### S7: replica sets

Hazlo cuando las 3 PCs hayan hecho S6.

```powershell
powershell -ExecutionPolicy Bypass -File infra\mongo\ejecutar.ps1 01-cfg.js
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mongo\ejecutar.ps1 02-shard.js
```

### S8 y S9: mongos

Cuando Eliseo levante el mongos de PC2:

```powershell
cd infra\pc1; docker compose --env-file ..\.env up -d mongos; cd ..\..
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mongo\ejecutar.ps1 03-mongos.js
```

Si algún script de Mongo falla, pásale el error a Rodrigo: él es el dueño de `infra/mongo/`.

### S10: datos de MySQL

```powershell
.\.venv\Scripts\python datagen\gen_mysql.py
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\estado.ps1
```

El TOTAL debe ser **92,713** y Rodrigo debe ver lo mismo en PC3.

### S13: monitoreo

```powershell
powershell -ExecutionPolicy Bypass -File infra\monitoring\generar-prometheus.ps1
```

```powershell
cd infra\pc1; docker compose --env-file ..\.env up -d; cd ..\..
```

Abre `http://localhost:9090/targets`: todos deben estar UP. Si uno está DOWN, revisa:

- **Firewall:** que la otra PC tenga abierto ese puerto.
- **Contraseña:** que `*_EXPORTER_PASSWORD` sea igual en el `.env` de las 3 PCs.

Grafana: `http://<PC1_IP>:3030`, usuario `admin` y `GRAFANA_ADMIN_PASSWORD`, tablero **POS - Vista general**.

### Fallas que hace PC1

| Prueba | Qué hacer |
|---|---|
| F4 | `docker stop mongos` y luego `docker start mongos` |
| F1 | `docker stop mysql-primary`. Cuando Rodrigo promueva PC3: `docker start mysql-primary` y `PS infra\mysql\scripts\reincorporar-como-replica.ps1` |
| F9 | Se apaga PC1. Al prenderla, `mysql-primary` arranca solo **como primario viejo**: haz enseguida `reincorporar-como-replica.ps1` |

Para regresar a los roles originales, sigue la sección "Failover" de `docs/persona1/LEEME.md`.

### Al final del día

```powershell
cd infra\pc1; docker compose --env-file ..\.env stop; cd ..\..
```

Si tu persona lo pide, vuelve a arrancar su MySQL de Windows con `Start-Service <nombre>`.
