# Persona 1 — Lo que tienes listo y cómo usarlo

Todo esto ya se probó en una sola PC (primario y réplica en Docker): replicación, carga de 92,713 registros,
el repositorio de la API, el failover completo (caída, promoción y reincorporación) y las métricas de
Prometheus.

## Tus archivos

| Archivo | Para qué |
|---|---|
| `infra/pc1/docker-compose.yml` | MySQL primario + Prometheus + Grafana + todos los exporters (PC1) |
| `infra/pc3/docker-compose.yml` | MySQL réplica (PC3). Persona 2 y 3 agregan ahí sus servicios |
| `infra/mysql/sql/schema.sql` | 7 tablas + vista `v_clientes` (fragmentación vertical) |
| `infra/mysql/sql/usuarios.sql` | Usuarios `pos_app` y `exporter` con mínimo privilegio |
| `infra/mysql/sql/consultas-demo.sql` | Consultas para la demo y la defensa |
| `infra/mysql/scripts/1-preparar-primario.ps1` | PC1: usuario de replicación y GTID en cero |
| `infra/mysql/scripts/2-preparar-replica.ps1` | PC3: conecta la réplica al primario |
| `infra/mysql/scripts/3-crear-esquema.ps1` | PC1: crea esquema y usuarios |
| `infra/mysql/scripts/estado.ps1` | Cualquier PC: rol, replicación y conteos |
| `infra/mysql/scripts/promover-replica.ps1` | PC3: failover, la réplica pasa a primario |
| `infra/mysql/scripts/reincorporar-como-replica.ps1` | PC1: el primario viejo vuelve como réplica |
| `infra/monitoring/prometheus.template.yml` + `generar-prometheus.ps1` | Configuración de Prometheus con las IP de `.env` |
| `infra/monitoring/grafana/...` | Datasource y tablero "POS - Vista general" (se cargan solos) |
| `datagen/gen_mysql.py` | Carga ~92,700 registros |
| `datagen/common.py` | Datos compartidos (de Persona 3; solo le agregué `leer_env()`) |
| `api/app/db/mysql_repo.py` | Tu parte de la API, con failover automático |
| `api/pruebas/probar_mysql_repo.py` | Prueba del repositorio sin el resto de la API |
| `infra/prueba-local/` | Ensayo de todo en una sola PC |

`mysql_repo.py` usa el `config.py` y `errores.py` de Persona 2. `MYSQL_HOSTS` y `MYSQL_APP_USER` son
opcionales: si no existen usa `PC1_IP`/`PC3_IP` en el puerto 3306 y el usuario `pos_app`.

---

## ⚠️ Antes del día de integración en TU laptop (PC1)

Tu laptop ya tiene **un MySQL instalado ocupando el puerto 3306** y algo usando el **3000**. El primario
tiene que estar en 3306 porque así lo esperan las otras PCs. Ese día detén tu MySQL local:

```powershell
Get-Service *mysql*
```

```powershell
Stop-Service MySQL80
```

(Usa el nombre que te salga en el primer comando; necesita PowerShell como administrador.) Para Grafana
agrega `GRAFANA_PORT=3030` en `infra\.env` y entra por `http://<PC1_IP>:3030`.

---

## Día de integración: paso a paso

Antes: `infra\.env` copiado y lleno en las 3 PCs, red y firewall listos (guía 00, sección 5).

**1. PC1: levantar el primario**

```powershell
cd infra\pc1
```

```powershell
docker compose --env-file ..\.env up -d mysql-primary
```

```powershell
cd ..\..
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\1-preparar-primario.ps1
```

**2. PC3: levantar la réplica y conectarla** (en la laptop de Persona 3, con el repo clonado)

```powershell
cd infra\pc3
```

```powershell
docker compose --env-file ..\.env up -d mysql-replica
```

```powershell
cd ..\..
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\2-preparar-replica.ps1
```

Debe terminar con `Replica_IO_Running: Yes` y `Replica_SQL_Running: Yes` en verde.

**3. PC1: esquema, usuarios y datos**

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\3-crear-esquema.ps1
```

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\pip install -r datagen\requirements.txt pydantic-settings
```

```powershell
.\.venv\Scripts\python datagen\gen_mysql.py
```

**4. Verificar en ambas PCs** (deben dar el mismo TOTAL, ~92,713)

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\estado.ps1
```

**5. Probar el repositorio de la API contra el clúster real**

```powershell
cd api
```

```powershell
..\.venv\Scripts\python pruebas\probar_mysql_repo.py
```

**6. PC1: monitoreo**

Instala `windows_exporter` en las 3 PCs (el `.msi` de los releases de prometheus-community/windows_exporter en
GitHub). Luego en PC1:

```powershell
powershell -ExecutionPolicy Bypass -File infra\monitoring\generar-prometheus.ps1
```

```powershell
cd infra\pc1
```

```powershell
docker compose --env-file ..\.env up -d
```

Revisa `http://<PC1_IP>:9090/targets`. Los de MySQL y hosts deben estar UP. Los de PostgreSQL, Mongo y API
quedan DOWN hasta que Persona 2 y 3 levanten lo suyo y creen sus usuarios `exporter`. En Grafana el tablero
está en **Dashboards → POS Distribuido → POS - Vista general**.

---

## Failover (prueba F1 de la evaluación)

| Momento | Dónde | Comando |
|---|---|---|
| Se cae el primario | PC1 | `docker stop mysql-primary` |
| Promover la réplica | PC3 | `powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\promover-replica.ps1` |
| La API sigue sola | — | `mysql_repo.py` encuentra el nodo con `super_read_only = 0` |
| Regresa PC1 | PC1 | `docker start mysql-primary` |
| Reincorporarlo | PC1 | `powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\reincorporar-como-replica.ps1` |

El script de reincorporación revisa primero si PC1 tiene transacciones que PC3 no tiene (GTID errantes). Si
las tiene, se detiene y explica cómo reconstruirlo. Después de esto **PC3 queda como primario**; para volver
al esquema original repite la promoción al revés (`promover-replica.ps1 -Container mysql-primary` en PC1 y
`reincorporar-como-replica.ps1 -Container mysql-replica -SourceHost <PC1_IP>` en PC3).

En Grafana se ve en vivo: el panel **Rol de cada nodo** cambia de REPLICA a PRIMARIO y los hilos de
replicación aparecen DETENIDOS hasta la reincorporación.

---

## Ensayo en una sola PC (para practicar la defensa)

Usa los puertos 3316 (primario) y 3317 (réplica) y Grafana en 3030, para no chocar con tu MySQL local.

```powershell
Copy-Item infra\prueba-local\.env.example infra\prueba-local\.env
```

(o crea `infra\prueba-local\.env` con contraseñas de prueba, ver el ejemplo). Después:

```powershell
cd infra\prueba-local
```

```powershell
docker compose --env-file .env up -d
```

```powershell
cd ..\..
```

```powershell
$env:POS_ENV_FILE = (Resolve-Path infra\prueba-local\.env).Path
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\1-preparar-primario.ps1
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\2-preparar-replica.ps1 -SourceHost mysql-primary
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\3-crear-esquema.ps1
```

```powershell
.\.venv\Scripts\python datagen\gen_mysql.py --host 127.0.0.1 --port 3316
```

Para el failover en el ensayo, `reincorporar-como-replica.ps1` lleva `-SourceHost mysql-replica`. Para borrar
todo y empezar de cero:

```powershell
cd infra\prueba-local; docker compose --env-file .env down -v
```

---

## Problemas que ya encontré y resolví (van a la bitácora)

| Problema | Causa | Solución |
|---|---|---|
| Un `.cnf` montado no se aplicaba | En Windows el archivo montado aparece con permisos 777 y MySQL lo ignora | Parámetros en `command:` del compose |
| El script esperaba para siempre a MySQL | PowerShell partía `-h127.0.0.1` en el punto | Pasar `-h` y la IP como argumentos separados |
| El panel de replicación salía vacío | `mysqld_exporter` v0.16 no lee `SHOW REPLICA STATUS` de MySQL 8.4 | Usar v0.17.2; las métricas se llaman `mysql_slave_status_replica_io_running`, `..._replica_sql_running` y `..._seconds_behind_source` |
| Puerto 3306 ocupado en la laptop | MySQL instalado localmente | Detener el servicio el día de la demo; en el ensayo usar 3316/3317 |
| Puerto 3000 ocupado | Otra aplicación local | `GRAFANA_PORT` en `.env` |
