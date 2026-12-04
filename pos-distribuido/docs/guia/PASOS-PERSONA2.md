# Persona 2 — Pasos para arrancar (PostgreSQL + API)

Este repositorio ya trae **toda tu parte** lista y probada contra PostgreSQL 16 real:
esquema particionado, scripts de inicio, primario, standby, failover, reincorporación y la API con su
proceso de venta. Para MySQL y Mongo trae **repos falsos**, así que puedes trabajar sin esperar a nadie.

```
pos-distribuido/
├── .gitattributes / .gitignore / README.md
├── infra/
│   ├── .env.example
│   ├── pc2/docker-compose.yml        pg-primary  (+ pg-standby-pc2 para reincorporar tras failover)
│   ├── pc3/docker-compose.yml        pg-standby
│   └── postgres/
│       ├── pg_hba.conf
│       ├── initdb/01-roles.sh        roles, slot, base (corre solo en el 1er arranque)
│       ├── initdb/02-schema.sh       ejecuta schema.sql dentro de pos_inventario
│       ├── schema.sql                7 tablas, inventario y movimientos particionados
│       ├── datos_prueba.sql          20 productos para probar mientras no hay generador
│       └── standby-entrypoint.sh     clona el primario y arranca como réplica
├── api/
│   ├── requirements.txt / requirements-dev.txt
│   ├── app/
│   │   ├── main.py  config.py  errores.py  metrics.py  disponibilidad.py  cola_reintentos.py
│   │   ├── db/__init__.py            elige repo REAL o FALSO
│   │   ├── db/pg_repo.py             ← el real, tuyo
│   │   ├── db/fake/                  mysql_repo, pg_repo, mongo_repo falsos (en memoria)
│   │   └── services/                 venta_service, reabasto_service, comun
│   ├── scripts/probar_pg_real.py     verifica pg_repo contra la BD de verdad
│   └── tests/                        14 pruebas con repos falsos (fallas incluidas)
└── docs/guia/
```

---

## Paso 1 — Crear el repositorio en GitHub

1. En GitHub: **New repository** → nombre `pos-distribuido` → privado → **sin** README (ya lo trae).
2. Descomprime el zip, entra a la carpeta y súbelo:

```powershell
cd pos-distribuido
```

```powershell
git init -b main
```

```powershell
git add .
```

```powershell
git commit -m "Estructura inicial: PostgreSQL + esqueleto de la API"
```

```powershell
git remote add origin https://github.com/<tu-usuario>/pos-distribuido.git
```

```powershell
git push -u origin main
```

3. **Settings → Collaborators** → invita a Persona 1 y Persona 3.
4. Tu rama de trabajo:

```powershell
git checkout -b p2-postgres-api
```

5. Copia en `docs/guia/` las guías 01, 03 y 04 del equipo (la 00 y la 02 ya vienen).

---

## Paso 2 — El archivo `.env`

```powershell
copy infra\.env.example infra\.env
```

Edita `infra\.env`: pon contraseñas **solo con letras y números** y las IP reales cuando tengan la red.
Mientras trabajas solo en tu laptop puedes dejar las IP de ejemplo (en el Paso 4 se dice cómo).

---

## Paso 3 — Levantar PostgreSQL primario (tu PC = PC2)

Requisito: Docker Desktop abierto. Si tienes PostgreSQL instalado en Windows, detén su servicio
(usa el puerto 5432).

```powershell
cd infra\pc2
```

```powershell
docker compose --env-file ..\.env up -d pg-primary
```

```powershell
docker logs pg-primary
```

Debes ver `>> Roles, slot y base pos_inventario creados` y `>> Esquema de pos_inventario creado`.

Carga los datos de prueba (desde la raíz del repo):

```powershell
cd ..\..
```

```powershell
Get-Content infra\postgres\datos_prueba.sql | docker exec -i pg-primary psql -U postgres -d pos_inventario
```

O, para cargar los datos completos (~71,000 registros; sustituye a `datos_prueba.sql`, no uses ambos):

```powershell
pip install -r datagen\requirements.txt
```

```powershell
python datagen\gen_postgres.py --simular      # solo muestra los conteos, no se conecta
```

```powershell
python datagen\gen_postgres.py                # carga en PC2_IP:5432; usa --limpiar para empezar de cero
```

Comprueba la fragmentación:

```powershell
docker exec -it pg-primary psql -U postgres -d pos_inventario -c "SELECT tableoid::regclass AS fragmento, count(*) FROM inventario GROUP BY 1 ORDER BY 1;"
```

> ⚠️ Los scripts de `initdb/` solo corren cuando el volumen está vacío. Si cambias `schema.sql` y quieres
> empezar de cero: `docker compose --env-file ..\.env down -v` (desde `infra\pc2`) **borra todos los datos**.

---

## Paso 4 — La API

```powershell
cd api
```

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\Activate.ps1
```

```powershell
pip install -r requirements-dev.txt
```

**a) Pruebas con repos falsos** (no necesitan ninguna BD):

```powershell
python -m pytest -v
```

**b) Probar `pg_repo` contra tu PostgreSQL.** Mientras no tengas red, apunta a tu propia máquina:

```powershell
$env:PG_HOSTS = "127.0.0.1"
```

```powershell
python -m scripts.probar_pg_real
```

Debe terminar con `Todo bien: 9 verificaciones OK` (atomicidad, concurrencia, *partition pruning*,
permisos mínimos).

**c) Correr la API** (PostgreSQL real; MySQL y Mongo falsos porque sus archivos aún no existen):

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Abre `http://127.0.0.1:8000/docs`. Prueba en este orden:
1. `POST /turnos` con `{"empleado_id": 1, "sucursal_id": 1, "caja_num": 1}`.
2. `POST /ventas` con `{"turno_id": <el que te dio>, "sucursal_id": 1, "items": [{"producto_id": 2, "cantidad": 3}]}`.
3. `POST /ventas` con el producto 1 y cantidad 10: debe dar **409 sin stock** (solo tiene 3).
4. `GET /estado`: muestra a qué servidor PostgreSQL está conectada la API y qué repos son falsos.

Cuando haya red, quita `$env:PG_HOSTS` (o cierra la terminal) y la API usará `PC2_IP,PC3_IP` del `.env`.

---

## Paso 5 — Standby en PC3 (siéntate con Persona 3)

En PC3: el repo clonado, el mismo `infra\.env` y las reglas de firewall de la guía 00 (§5.2).
Primero verifica desde PC3 que llegas al primario:

```powershell
Test-NetConnection 192.168.1.102 -Port 5432
```

```powershell
cd infra\pc3
```

```powershell
docker compose --env-file ..\.env up -d pg-standby
```

```powershell
docker logs -f pg-standby
```

Verás `>> Clonando...` y `>> Clon terminado`. Verifica:

```powershell
docker exec pg-primary psql -U postgres -c "SELECT application_name, client_addr, state, replay_lag FROM pg_stat_replication;"
```
(en PC2: debe decir `standby_pc3 | streaming`)

```powershell
docker exec pg-standby psql -U postgres -c "SELECT pg_is_in_recovery();"
```
(en PC3: debe decir `t`)

---

## Paso 6 — Failover (prueba de falla)

**Cae PC2 → se promueve PC3:**

```powershell
docker exec pg-standby psql -U postgres -c "SELECT pg_promote();"
```

La API se reconecta sola (`target_session_attrs=read-write`). En la prueba, mientras el pool se
reconectaba fallaron ~2 ventas con 503 y las siguientes entraron a PC3. `GET /estado` mostrará la IP de PC3.

> 🚨 **Split-brain:** `pg-primary` tiene `restart: unless-stopped`. Si PC2 vuelve a encenderse, PostgreSQL
> arranca **otra vez como primario** y la API (que prueba PC2 primero) escribiría ahí mientras PC3 también
> acepta escrituras. Antes de que PC2 vuelva a la red, o en cuanto encienda:
> ```powershell
> docker stop pg-primary
> ```

**Reincorporar PC2 como standby de PC3:**

1. En PC3:
```powershell
docker exec pg-standby psql -U postgres -c "SELECT pg_create_physical_replication_slot('standby_pc2');"
```
2. En PC2 (desde `infra\pc2`), borra los datos viejos y clona desde PC3:
```powershell
docker compose --env-file ..\.env rm -sf pg-primary
```
```powershell
docker volume rm pc2_pg_primary_data
```
```powershell
docker compose --env-file ..\.env --profile rejoin up -d pg-standby-pc2
```
3. Verifica en PC3 que aparece `standby_pc2 | streaming` en `pg_stat_replication`.

(Revisa el nombre exacto del volumen con `docker volume ls`.) Todo este ciclo se probó completo.

---

## Paso 7 — Avisar al equipo (afecta el contrato)

**A Persona 3 (`mongo_repo.py`):**
- `MongoClient(..., serverSelectionTimeoutMS=2000)`: con el valor por defecto (30 s) la API se congela si Mongo cae.
- Si no hay conexión, lanzar `BDNoDisponible("mongo")` (o dejar pasar los errores de `pymongo`, también se detectan).
- `guardar_ticket` → `replace_one({"_id": ticket["_id"]}, ticket, upsert=True)`. Si usa `insert_one`, un reintento choca con `DuplicateKeyError`.
- Agregar `registrar_evento_dict(evento: dict)` (un solo argumento). Los eventos traen `evento_id`; si lo usan como `_id` o con upsert, los reintentos no duplican.
- Las alertas traen `alerta_id`.

**A Persona 1 (`mysql_repo.py`):**
- Devolver solo tipos simples (`int`, `float`, `str`, `None`) en los dicts; un `Decimal` no se puede guardar en Mongo.
- `turno_abierto` debe devolver `None` si el turno está cerrado.
- Nueva etiqueta en la métrica `pos_ventas_total`: `rechazada` (turno o producto inválido), además de `ok | sin_stock | bd_caida | error`.
- Métricas nuevas para Grafana: `pos_compensaciones_total{accion,resultado}`, `pos_compras_reabasto_total`, `pos_cola_reintentos_ok_total`.

**Cómo conectan sus repos reales:** solo crean `api/app/db/mysql_repo.py` o `mongo_repo.py` con las firmas
del contrato. La API los detecta sola y deja de usar el falso. Para forzar el falso: `FAKE_MYSQL=1` en el `.env`.

---

## Para la bitácora: diferencias con la guía original y por qué

| # | Problema en la guía | Corrección |
|---|---|---|
| 1 | El standby no arranca: `max_connections = 100 is a lower setting than on the primary server, where its value was 300` | El standby repite los mismos parámetros que el primario (`standby-entrypoint.sh`) |
| 2 | `_con()` nunca lanzaba `BDNoDisponible` (`pool.connection()` pide la conexión al entrar al `with`): la API daba 500 en vez de 503 | `_con()` es un `@contextmanager` que traduce `PoolTimeout` y `OperationalError` |
| 3 | Con Mongo caído, cada llamada esperaba 30 s y la cola bloqueaba las ventas (candado tomado mientras hablaba con Mongo) | Interruptor (`disponibilidad.py`) y cola que solo usa el candado para el archivo |
| 4 | Una operación inválida en la cola bloqueaba todo para siempre | Se aparta a `cola_reintentos_errores.jsonl` |
| 5 | Las fechas se volvían texto al pasar por la cola | Se serializan como `{"__dt__": ...}` y se restauran |
| 6 | Contraseñas escritas en `init.sql` | `initdb/01-roles.sh` las toma de variables de entorno |
| 7 | Un slot sin consumidor puede llenar el disco del primario | `max_slot_wal_keep_size=4GB` |
| 8 | Dos ventas simultáneas podían generar compra doble | `crear_compra` usa `SELECT ... FOR UPDATE` y vuelve a revisar el mínimo |
| 9 | `/turnos` y `/resenas` daban 500 con una BD caída | Manejador global de `BDNoDisponible` → 503 |
| 10 | Sumar puntos o el reabasto podían tumbar una venta ya cobrada | Se ejecutan sin propagar errores |
| 11 | `@app.on_event` está obsoleto en FastAPI 0.115 | `lifespan` |

---

## Problemas comunes

- **`bad interpreter` o `\r: command not found` en los logs:** algún `.sh` quedó con CRLF. El `.gitattributes` lo evita; si editaste en Notepad, en VS Code cambia "CRLF" → "LF" (esquina inferior derecha).
- **`password authentication failed`:** cambiaste el `.env` después del primer arranque. Las contraseñas se fijan solo la primera vez → `down -v` y vuelve a levantar.
- **`port is already allocated`:** hay otro PostgreSQL en el 5432 (servicio de Windows).
- **El standby se queda en `esperando a 192.168.1.102:5432`:** firewall de PC2 o IP mal escrita en el `.env`.
