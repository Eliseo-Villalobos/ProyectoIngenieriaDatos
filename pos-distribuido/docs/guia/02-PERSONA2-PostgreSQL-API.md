# Persona 2 — PostgreSQL (fragmentación horizontal + Streaming Replication) y la API

**Tus servicios:** PostgreSQL primario (PC2), PostgreSQL standby (PC3), API principal (PC2) y secundaria (PC3).
**Tu código:** `infra/postgres/*`, `datagen/gen_postgres.py`, `api/` (esqueleto, `pg_repo.py`, `services/`).
**Rama:** `p2-postgres-api`. **Tú creas el repositorio en GitHub** el día 1 con la estructura de la guía 00.

Lee primero [00-PLAN-GENERAL.md](00-PLAN-GENERAL.md) (sobre todo el *contrato*, sección 6).

---

## Parte A — PostgreSQL

### Paso 1 — `infra/postgres/pg_hba.conf`

```
# TYPE  DATABASE     USER         ADDRESS        METHOD
local   all          all                         trust
host    all          all          127.0.0.1/32   trust
host    replication  replicator   0.0.0.0/0      scram-sha-256
host    all          all          0.0.0.0/0      scram-sha-256
```

(El porqué de `0.0.0.0/0` está en la nota de seguridad de la guía 00, sección 5.2: lo restringe el firewall.)
Asegúrate de que este archivo tenga finales de línea **LF** (lo garantiza el `.gitattributes`).

### Paso 2 — Primario en PC2 (`infra/pc2/docker-compose.yml`)

Usa `postgres:16` (la 18 cambió la ruta de datos; no la usen).

```yaml
services:
  # ===== PostgreSQL primario (Persona 2) =====
  pg-primary:
    image: postgres:16
    container_name: pg-primary
    restart: unless-stopped
    environment:
      POSTGRES_PASSWORD: ${PG_SUPERUSER_PASSWORD}
    command:
      - postgres
      - -c
      - wal_level=replica
      - -c
      - max_wal_senders=10
      - -c
      - max_replication_slots=10
      - -c
      - wal_keep_size=512MB
      - -c
      - hot_standby=on
      - -c
      - max_connections=300
      - -c
      - hba_file=/etc/postgresql/pg_hba.conf
    ports: ["5432:5432"]
    volumes:
      - pg_primary_data:/var/lib/postgresql/data
      - ../postgres/pg_hba.conf:/etc/postgresql/pg_hba.conf:ro

volumes:
  pg_primary_data:
```

```powershell
cd infra\pc2
```

```powershell
docker compose --env-file ..\.env up -d pg-primary
```

```powershell
docker exec -it pg-primary psql -U postgres
```

### Paso 3 — Roles y slot de replicación (`infra/postgres/init.sql`, en el primario)

```sql
CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD '<PG_REPL_PASSWORD>';
SELECT pg_create_physical_replication_slot('standby_pc3');

CREATE ROLE pos_app  LOGIN PASSWORD '<PG_APP_PASSWORD>';
CREATE ROLE exporter LOGIN PASSWORD '<PG_EXPORTER_PASSWORD>';
GRANT pg_monitor TO exporter;           -- lo usa el monitoreo de Persona 1

CREATE DATABASE pos_inventario;
```

El slot hace que el primario **no borre WAL** que el standby aún no recibe (si PC3 se apaga un rato, al volver
se pone al día solo).

### Paso 4 — Standby en PC3 (siéntate con Persona 3)

La primera vez que arranca, el contenedor clona el primario con `pg_basebackup`; después solo arranca.

```yaml
  # ===== PostgreSQL standby (Persona 2) =====
  pg-standby:
    image: postgres:16
    container_name: pg-standby
    restart: unless-stopped
    user: postgres
    entrypoint: ["bash", "-c"]
    command:
      - |
        if [ ! -s /var/lib/postgresql/data/PG_VERSION ]; then
          echo ">> Clonando el primario ${PC2_IP}..."
          PGPASSWORD='${PG_REPL_PASSWORD}' pg_basebackup -h ${PC2_IP} -p 5432 -U replicator \
            -D /var/lib/postgresql/data -Fp -Xs -P -R -S standby_pc3
          echo "primary_conninfo = 'host=${PC2_IP} port=5432 user=replicator password=${PG_REPL_PASSWORD} application_name=standby_pc3'" \
            >> /var/lib/postgresql/data/postgresql.auto.conf
          chmod 700 /var/lib/postgresql/data
        fi
        exec postgres -c hot_standby=on -c wal_level=replica -c max_wal_senders=10 \
          -c max_replication_slots=10 -c hba_file=/etc/postgresql/pg_hba.conf
    ports: ["5432:5432"]
    volumes:
      - pg_standby_data:/var/lib/postgresql/data
      - ../postgres/pg_hba.conf:/etc/postgresql/pg_hba.conf:ro
# (agrega pg_standby_data en volumes:)
```

```powershell
docker compose --env-file ..\.env up -d pg-standby
```

```powershell
docker logs -f pg-standby
```

**Verificar:**

```sql
-- En el PRIMARIO (PC2): debe aparecer standby_pc3 en estado streaming
SELECT application_name, client_addr, state, sync_state, replay_lag FROM pg_stat_replication;
-- En el STANDBY (PC3): debe decir t (true)
SELECT pg_is_in_recovery();
```

### Paso 5 — Esquema con fragmentación horizontal (`infra/postgres/schema.sql`)

Ejecútalo en el primario, dentro de `pos_inventario`:

```powershell
Get-Content infra\postgres\schema.sql | docker exec -i pg-primary psql -U postgres -d pos_inventario
```

```sql
CREATE TABLE sucursales (
  sucursal_id  INT PRIMARY KEY,
  nombre       VARCHAR(80) NOT NULL,
  region       VARCHAR(20) NOT NULL,
  ciudad       VARCHAR(80) NOT NULL
);

CREATE TABLE proveedores (
  proveedor_id  INT PRIMARY KEY,
  nombre        VARCHAR(120) NOT NULL,
  rfc           VARCHAR(13),
  telefono      VARCHAR(20),
  dias_entrega  INT NOT NULL DEFAULT 3
);

-- Copia transaccional de precio y costo (respaldo si Mongo no responde)
CREATE TABLE productos (
  producto_id   INT PRIMARY KEY,
  sku           VARCHAR(20) UNIQUE NOT NULL,
  nombre        VARCHAR(150) NOT NULL,
  precio        NUMERIC(10,2) NOT NULL,
  costo         NUMERIC(10,2) NOT NULL,
  proveedor_id  INT NOT NULL REFERENCES proveedores
);

-- ===== FRAGMENTACIÓN HORIZONTAL: inventario por sucursal =====
CREATE TABLE inventario (
  sucursal_id   INT NOT NULL REFERENCES sucursales,
  producto_id   INT NOT NULL REFERENCES productos,
  existencia    INT NOT NULL CHECK (existencia >= 0),
  stock_minimo  INT NOT NULL DEFAULT 20,
  actualizado   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (sucursal_id, producto_id)
) PARTITION BY LIST (sucursal_id);

CREATE TABLE inventario_s1 PARTITION OF inventario FOR VALUES IN (1);
CREATE TABLE inventario_s2 PARTITION OF inventario FOR VALUES IN (2);
CREATE TABLE inventario_s3 PARTITION OF inventario FOR VALUES IN (3);
CREATE TABLE inventario_s4 PARTITION OF inventario FOR VALUES IN (4);
CREATE TABLE inventario_s5 PARTITION OF inventario FOR VALUES IN (5);
CREATE TABLE inventario_otras PARTITION OF inventario DEFAULT;

-- ===== FRAGMENTACIÓN HORIZONTAL: movimientos por sucursal =====
CREATE TABLE movimientos_inventario (
  mov_id       BIGSERIAL,
  sucursal_id  INT NOT NULL,
  producto_id  INT NOT NULL,
  tipo         VARCHAR(12) NOT NULL CHECK (tipo IN ('VENTA','DEVOLUCION','COMPRA','AJUSTE')),
  cantidad     INT NOT NULL,              -- negativa = salida
  venta_id     BIGINT,                    -- referencia lógica a MySQL.ventas
  compra_id    INT,
  fecha        TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (sucursal_id, mov_id),
  FOREIGN KEY (sucursal_id, producto_id) REFERENCES inventario (sucursal_id, producto_id)
) PARTITION BY LIST (sucursal_id);

CREATE TABLE movimientos_s1 PARTITION OF movimientos_inventario FOR VALUES IN (1);
CREATE TABLE movimientos_s2 PARTITION OF movimientos_inventario FOR VALUES IN (2);
CREATE TABLE movimientos_s3 PARTITION OF movimientos_inventario FOR VALUES IN (3);
CREATE TABLE movimientos_s4 PARTITION OF movimientos_inventario FOR VALUES IN (4);
CREATE TABLE movimientos_s5 PARTITION OF movimientos_inventario FOR VALUES IN (5);
CREATE TABLE movimientos_otras PARTITION OF movimientos_inventario DEFAULT;
CREATE INDEX ON movimientos_inventario (venta_id);

CREATE TABLE compras_proveedor (
  compra_id     SERIAL PRIMARY KEY,
  proveedor_id  INT NOT NULL REFERENCES proveedores,
  sucursal_id   INT NOT NULL REFERENCES sucursales,
  fecha         TIMESTAMPTZ NOT NULL DEFAULT now(),
  estado        VARCHAR(12) NOT NULL DEFAULT 'SOLICITADA',
  total         NUMERIC(12,2) NOT NULL DEFAULT 0
);

CREATE TABLE detalle_compra (
  compra_id       INT REFERENCES compras_proveedor ON DELETE CASCADE,
  producto_id     INT REFERENCES productos,
  cantidad        INT NOT NULL,
  costo_unitario  NUMERIC(10,2) NOT NULL,
  PRIMARY KEY (compra_id, producto_id)
);

-- Permisos mínimos para la API
GRANT USAGE ON SCHEMA public TO pos_app;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO pos_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO pos_app;
```

**Justificación (para el documento):** cada sucursal opera casi siempre con *su* inventario. Con particiones por
`sucursal_id`, toda consulta `WHERE sucursal_id = X` lee solo un fragmento (*partition pruning*), los índices son
más chicos, y las ventas concurrentes de distintas sucursales no compiten por las mismas páginas. Las nuevas
sucursales se agregan con `CREATE TABLE ... PARTITION OF`. **Demuéstralo en la defensa:**

```sql
EXPLAIN SELECT * FROM inventario WHERE sucursal_id = 3 AND producto_id = 10;
-- Debe mostrar solo "inventario_s3"
SELECT tableoid::regclass AS fragmento, count(*) FROM inventario GROUP BY 1 ORDER BY 1;
```

*(Mejora opcional, suma puntos: colocar dos fragmentos en otro servidor con `postgres_fdw`.)*

### Paso 6 — Generador (`datagen/gen_postgres.py`)

| Tabla | Registros |
|---|---|
| sucursales | 5 |
| proveedores | 100 |
| productos | 2,000 |
| inventario | 10,000 (5 × 2000) |
| movimientos_inventario | ~45,000 (uno por renglón de venta histórica) + compras |
| compras_proveedor | 2,000 |
| detalle_compra | ~6,000 |
| **Total** | **~65,000** |

```python
# datagen/gen_postgres.py
import os, psycopg
from faker import Faker
from common import (SEED, N_SUCURSALES, N_PRODUCTOS, N_PROVEEDORES, SUCURSALES,
                    producto_base, generar_ventas, rnd)

fake = Faker("es_MX"); Faker.seed(SEED)
dsn = (f"host={os.environ['PC2_IP']} dbname=pos_inventario user=postgres "
       f"password={os.environ['PG_SUPERUSER_PASSWORD']}")

with psycopg.connect(dsn) as conn, conn.cursor() as cur:
    cur.executemany("INSERT INTO sucursales VALUES (%s,%s,%s,%s)", SUCURSALES)
    cur.executemany("INSERT INTO proveedores VALUES (%s,%s,%s,%s,%s)",
                    [(p, fake.company(), fake.rfc(), fake.phone_number()[:20], rnd(3).randint(1, 7))
                     for p in range(1, N_PROVEEDORES + 1)])
    prods = [producto_base(pid) for pid in range(1, N_PRODUCTOS + 1)]
    cur.executemany("INSERT INTO productos VALUES (%s,%s,%s,%s,%s,%s)",
                    [(p["producto_id"], p["sku"], p["nombre"], p["precio"], p["costo"], p["proveedor_id"])
                     for p in prods])
    r = rnd(4)
    with cur.copy("COPY inventario (sucursal_id, producto_id, existencia, stock_minimo) FROM STDIN") as cp:
        for s in range(1, N_SUCURSALES + 1):
            for pid in range(1, N_PRODUCTOS + 1):
                cp.write_row((s, pid, r.randint(80, 600), r.choice([10, 20, 30])))
    with cur.copy("COPY movimientos_inventario (sucursal_id, producto_id, tipo, cantidad, venta_id, fecha) "
                  "FROM STDIN") as cp:
        for v in generar_ventas():
            for it in v["items"]:
                cp.write_row((v["sucursal_id"], it["producto_id"], "VENTA", -it["cantidad"],
                              v["venta_id"], v["fecha"]))
    # compras_proveedor + detalle_compra: 2000 compras con 3 productos cada una, y su movimiento 'COMPRA'
    # ... (mismo patrón; al final reinicia la secuencia:)
    cur.execute("SELECT setval('compras_proveedor_compra_id_seq', (SELECT max(compra_id) FROM compras_proveedor))")
print("PostgreSQL listo")
```

Verifica conteos en primario **y** standby (`SELECT count(*) FROM ...`): deben coincidir.

### Paso 7 — Failover de PostgreSQL

**Si cae el primario (PC2) → promover el standby (PC3):**

```powershell
docker exec pg-standby psql -U postgres -c "SELECT pg_promote();"
```

```powershell
docker exec pg-standby psql -U postgres -c "SELECT pg_is_in_recovery();"
```

(Debe decir `f`.) La API se reconecta **sola** gracias a `target_session_attrs=read-write` (Paso 9).

**Reincorporar PC2 como standby del nuevo primario (PC3):**

1. En PC3: `SELECT pg_create_physical_replication_slot('standby_pc2');`
2. En PC2 borra los datos viejos y clona desde PC3. Agrega este servicio con *profile* a `infra/pc2/docker-compose.yml`
   (es el mismo bloque del Paso 4 cambiando `${PC2_IP}` → `${PC3_IP}`, el slot a `standby_pc2`, el volumen a
   `pg_primary_data` y `profiles: ["rejoin"]`, `container_name: pg-standby-pc2`).
3. Ejecuta:

```powershell
docker compose --env-file ..\.env rm -sf pg-primary
```

```powershell
docker volume rm pc2_pg_primary_data
```

```powershell
docker compose --env-file ..\.env --profile rejoin up -d pg-standby-pc2
```

(Revisa el nombre exacto del volumen con `docker volume ls`.) *Alternativa más rápida para investigar:
`pg_rewind`.* Anota en la bitácora cómo les fue.

---

## Parte B — La API (FastAPI)

La API es **el punto donde todo se une**. Arranca el esqueleto el día 1 con repos *falsos* (que devuelven datos
fijos) para que puedas programar el proceso completo sin esperar a nadie; cuando lleguen los repos reales se
reemplazan sin cambiar nada más, porque respetan el contrato.

### Paso 8 — Esqueleto

`api/requirements.txt`:

```
fastapi==0.115.*
uvicorn[standard]==0.30.*
pydantic-settings==2.*
pymysql==1.1.*
cryptography
psycopg[binary,pool]==3.2.*
pymongo==4.8.*
prometheus-client==0.20.*
```

`api/app/config.py`:

```python
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file="../infra/.env", extra="ignore")
    PC1_IP: str; PC2_IP: str; PC3_IP: str
    MYSQL_APP_PASSWORD: str
    PG_APP_PASSWORD: str
    MONGO_APP_PASSWORD: str

settings = Settings()
```

`api/app/errores.py`:

```python
class BDNoDisponible(Exception):
    def __init__(self, db: str):
        super().__init__(f"{db} no disponible"); self.db = db
```

`api/app/metrics.py`:

```python
from prometheus_client import Counter, Histogram, Gauge
import time
from contextlib import contextmanager

VENTAS = Counter("pos_ventas_total", "Ventas procesadas", ["resultado"])       # ok|sin_stock|error|bd_caida
LATENCIA = Histogram("pos_db_latencia_segundos", "Latencia por BD y operación", ["db", "operacion"],
                     buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5))
DB_UP = Gauge("pos_db_disponible", "1 si la BD responde", ["db"])
COLA = Gauge("pos_cola_reintentos", "Operaciones de Mongo pendientes de reintento")

@contextmanager
def medir(db, operacion):
    t = time.perf_counter()
    try:
        yield
    finally:
        LATENCIA.labels(db, operacion).observe(time.perf_counter() - t)
```

### Paso 9 — `api/app/db/pg_repo.py` (failover automático con libpq multi-host)

```python
from psycopg_pool import ConnectionPool
from app.config import settings
from app.errores import BDNoDisponible

CONNINFO = (f"host={settings.PC2_IP},{settings.PC3_IP} port=5432,5432 dbname=pos_inventario "
            f"user=pos_app password={settings.PG_APP_PASSWORD} "
            f"target_session_attrs=read-write connect_timeout=3")
pool = ConnectionPool(CONNINFO, min_size=2, max_size=20, open=False,
                      check=ConnectionPool.check_connection)   # descarta conexiones muertas tras un failover

class StockInsuficiente(Exception):
    def __init__(self, producto_id): super().__init__(f"sin stock {producto_id}"); self.producto_id = producto_id

def _con():
    try:
        return pool.connection(timeout=5)
    except Exception as e:
        raise BDNoDisponible("postgres") from e

def descontar_stock(sucursal_id, venta_id, items):
    with _con() as conn, conn.transaction():
        for it in sorted(items, key=lambda x: x["producto_id"]):      # orden fijo → sin deadlocks
            cur = conn.execute("""UPDATE inventario SET existencia = existencia - %s, actualizado = now()
                                  WHERE sucursal_id = %s AND producto_id = %s AND existencia >= %s""",
                               (it["cantidad"], sucursal_id, it["producto_id"], it["cantidad"]))
            if cur.rowcount == 0:
                raise StockInsuficiente(it["producto_id"])          # rollback automático
            conn.execute("""INSERT INTO movimientos_inventario (sucursal_id, producto_id, tipo, cantidad, venta_id)
                            VALUES (%s, %s, 'VENTA', %s, %s)""",
                         (sucursal_id, it["producto_id"], -it["cantidad"], venta_id))

# Implementa igual: devolver_stock (UPDATE +cantidad, movimiento 'DEVOLUCION'), precios,
# productos_bajo_minimo (existencia < stock_minimo), crear_compra (compras_proveedor + detalle_compra +
# UPDATE inventario + movimiento 'COMPRA', todo en una transacción), ping ("SELECT 1").
```

En `main.py` abre el pool al iniciar: `pg_repo.pool.open(wait=False)`.

### Paso 10 — Cola de reintentos (`api/app/cola_reintentos.py`)

Si Mongo no responde, el ticket/evento **no se pierde**: se guarda en un archivo y un hilo lo reintenta.

```python
import json, threading, time, os
from app.metrics import COLA
ARCHIVO = "cola_reintentos.jsonl"
_lock = threading.Lock()

def encolar(tipo, datos):
    with _lock, open(ARCHIVO, "a", encoding="utf-8") as f:
        f.write(json.dumps({"tipo": tipo, "datos": datos}, default=str) + "\n")

def _procesar(mongo_repo):
    while True:
        time.sleep(5)
        with _lock:
            if not os.path.exists(ARCHIVO): COLA.set(0); continue
            with open(ARCHIVO, encoding="utf-8") as f: pendientes = [json.loads(l) for l in f if l.strip()]
            restantes = []
            for p in pendientes:
                try:
                    getattr(mongo_repo, p["tipo"])(p["datos"])
                except Exception:
                    restantes.append(p)
            with open(ARCHIVO, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(p, default=str) + "\n" for p in restantes)
            COLA.set(len(restantes))

def iniciar(mongo_repo):
    threading.Thread(target=_procesar, args=(mongo_repo,), daemon=True).start()
```

### Paso 11 — El proceso de venta (`api/app/services/venta_service.py`) — el corazón del proyecto

```python
from decimal import Decimal, ROUND_HALF_UP
from fastapi import HTTPException
from app.db import mysql_repo, pg_repo, mongo_repo
from app.errores import BDNoDisponible
from app.metrics import VENTAS, medir
from app import cola_reintentos
from app.services import reabasto_service

IVA = Decimal("0.16")
q = lambda x: Decimal(x).quantize(Decimal("0.01"), ROUND_HALF_UP)

def mongo_seguro(tipo, datos):
    try:
        with medir("mongo", tipo):
            getattr(mongo_repo, tipo)(datos)
    except Exception:
        cola_reintentos.encolar(tipo, datos)

def evento(tipo, **datos):
    mongo_seguro("registrar_evento_dict", {"tipo": tipo, **datos})

def procesar_venta(req):
    try:
        # 1) Turno abierto (MySQL: turnos_caja + empleados)
        with medir("mysql", "turno_abierto"):
            turno = mysql_repo.turno_abierto(req.turno_id)
        if not turno or turno["sucursal_id"] != req.sucursal_id:
            raise HTTPException(409, "Turno cerrado o de otra sucursal")

        # 2) Catálogo + promociones (Mongo); si Mongo cae, precios de respaldo en PostgreSQL
        ids = sorted({i.producto_id for i in req.items})
        try:
            with medir("mongo", "catalogo"):
                catalogo = mongo_repo.obtener_productos(ids)
                promos = mongo_repo.promociones_vigentes(ids, req.sucursal_id)
            precios = {pid: (d["nombre"], d["precio_lista"]) for pid, d in catalogo.items()}
        except Exception:
            with medir("postgres", "precios_respaldo"):
                precios = {pid: (d["nombre"], d["precio"]) for pid, d in pg_repo.precios(ids).items()}
            promos = {}
        if len(precios) != len(ids):
            raise HTTPException(404, "Producto inexistente")

        # 3) Calcular renglones (se juntan productos repetidos)
        cant = {}
        for i in req.items: cant[i.producto_id] = cant.get(i.producto_id, 0) + i.cantidad
        items = []
        for pid, c in cant.items():
            precio = q(precios[pid][1]); desc = q(precio * c * Decimal(promos.get(pid, 0)) / 100)
            items.append({"producto_id": pid, "nombre": precios[pid][0], "cantidad": c,
                          "precio_unitario": float(precio), "descuento": float(desc),
                          "importe": float(q(precio * c - desc))})
        subtotal = q(sum(Decimal(str(i["precio_unitario"])) * i["cantidad"] for i in items))
        descuento = q(sum(Decimal(str(i["descuento"])) for i in items))
        iva = q((subtotal - descuento) * IVA); total = q(subtotal - descuento + iva)

        # 4) Cliente (MySQL: fragmento cliente_identidad)
        cliente = mysql_repo.obtener_cliente(req.cliente_id) if req.cliente_id else None

        # 5) Crear venta ABIERTA (MySQL: ventas + detalle_venta)
        with medir("mysql", "crear_venta"):
            venta_id = mysql_repo.crear_venta(req.turno_id, req.sucursal_id, req.cliente_id, items,
                                              float(subtotal), float(descuento), float(iva), float(total))
        evento("VENTA_INICIADA", venta_id=venta_id, sucursal_id=req.sucursal_id)

        # 6) Descontar inventario (PostgreSQL) — si no hay stock, compensar en MySQL
        try:
            with medir("postgres", "descontar_stock"):
                pg_repo.descontar_stock(req.sucursal_id, venta_id, items)
        except pg_repo.StockInsuficiente as e:
            mysql_repo.cancelar_venta(venta_id, "SIN_STOCK")
            evento("VENTA_RECHAZADA", venta_id=venta_id, motivo="SIN_STOCK", producto_id=e.producto_id)
            VENTAS.labels("sin_stock").inc()
            raise HTTPException(409, f"Sin stock del producto {e.producto_id}")
        except BDNoDisponible:
            mysql_repo.cancelar_venta(venta_id, "INVENTARIO_NO_DISPONIBLE"); raise

        # 7) Cobrar y confirmar (MySQL: pagos + ventas) — si falla, devolver stock (compensación)
        try:
            with medir("mysql", "pago"):
                mysql_repo.registrar_pago_y_cerrar(venta_id, req.metodo_pago, float(total), None)
        except Exception:
            pg_repo.devolver_stock(req.sucursal_id, venta_id, items)
            raise
        if cliente: mysql_repo.sumar_puntos(cliente["cliente_id"], int(total // 10))

        # 8) Ticket + evento (Mongo, con reintento si falla)
        ticket = {"_id": venta_id, "sucursal_id": req.sucursal_id, "turno_id": req.turno_id,
                  "cajero": turno["nombre_empleado"], "cliente": cliente, "items": items,
                  "subtotal": float(subtotal), "descuento": float(descuento), "iva": float(iva),
                  "total": float(total), "metodo_pago": req.metodo_pago}
        mongo_seguro("guardar_ticket", ticket)
        evento("VENTA_COMPLETADA", venta_id=venta_id, sucursal_id=req.sucursal_id, total=float(total))

        # 9) Reabasto automático (PostgreSQL: proveedores, compras, detalle_compra / Mongo: alertas)
        reabasto_service.revisar(req.sucursal_id, list(cant))

        VENTAS.labels("ok").inc()
        return ticket
    except BDNoDisponible as e:
        VENTAS.labels("bd_caida").inc()
        raise HTTPException(503, str(e))
```

> `registrar_evento_dict` es un pequeño envoltorio que Persona 3 agrega en `mongo_repo` (recibe un dict).
> `reabasto_service.revisar` llama a `pg_repo.productos_bajo_minimo`, luego `pg_repo.crear_compra` y
> `mongo_seguro("guardar_alerta", ...)`. Si falla, solo se registra: **nunca** tumba la venta.

### Paso 12 — `api/app/main.py`

```python
from fastapi import FastAPI
from pydantic import BaseModel, Field
from prometheus_client import make_asgi_app
from app.db import mysql_repo, pg_repo, mongo_repo
from app.metrics import DB_UP
from app.services.venta_service import procesar_venta, mongo_seguro, evento
from app import cola_reintentos

app = FastAPI(title="POS Distribuido")
app.mount("/metrics", make_asgi_app())

@app.on_event("startup")
def inicio():
    pg_repo.pool.open(wait=False)
    cola_reintentos.iniciar(mongo_repo)

class Item(BaseModel):
    producto_id: int; cantidad: int = Field(gt=0, le=50)
class VentaReq(BaseModel):
    turno_id: int; sucursal_id: int; cliente_id: int | None = None
    metodo_pago: str = "EFECTIVO"; items: list[Item] = Field(min_length=1, max_length=30)
class TurnoReq(BaseModel):
    empleado_id: int; sucursal_id: int; caja_num: int
class ResenaReq(BaseModel):
    venta_id: int; producto_id: int; cliente_id: int | None = None
    calificacion: int = Field(ge=1, le=5); comentario: str = ""

@app.get("/health")
def health():
    r = {"mysql": mysql_repo.ping(), "postgres": pg_repo.ping(), "mongo": mongo_repo.ping()}
    for db, ok in r.items(): DB_UP.labels(db).set(1 if ok else 0)
    return r

@app.get("/productos")
def productos(q: str): return mongo_repo.buscar_catalogo(q)

@app.post("/turnos")
def abrir_turno(t: TurnoReq):
    turno_id = mysql_repo.abrir_turno(t.empleado_id, t.sucursal_id, t.caja_num)
    evento("TURNO_ABIERTO", turno_id=turno_id, sucursal_id=t.sucursal_id)
    return {"turno_id": turno_id}

@app.post("/turnos/{turno_id}/cerrar")
def cerrar_turno(turno_id: int):
    r = mysql_repo.cerrar_turno(turno_id); evento("TURNO_CERRADO", **r); return r

@app.post("/ventas")
def venta(req: VentaReq): return procesar_venta(req)   # def (no async): FastAPI lo corre en hilos

@app.post("/resenas")
def resena(r: ResenaReq):
    mongo_seguro("guardar_resena", r.model_dump()); return {"ok": True}
```

Haz que `/health` también se llame cada 10 s desde un hilo para que el gauge `pos_db_disponible` esté al día.

### Paso 13 — Correr la API (PC2, y la secundaria igual en PC3)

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
pip install -r requirements.txt
```

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Abre `http://192.168.1.102:8000/docs` (Swagger) y prueba cada endpoint a mano. Si Windows pregunta por el
firewall para `python.exe`, permite **solo redes privadas**.

> Usa **un solo proceso** (sin `--workers`): así las métricas de Prometheus no se dividen entre procesos. Para
> más carga se usa la segunda instancia en PC3.

---

## Tu checklist

- [ ] Primario y standby PostgreSQL; `pg_stat_replication` en `streaming`
- [ ] 7 tablas, `inventario` y `movimientos_inventario` particionadas por sucursal, `EXPLAIN` muestra el *pruning*
- [ ] ≥50,000 registros, mismos conteos en primario y standby
- [ ] Usuarios `replicator`, `pos_app`, `exporter`
- [ ] Promoción probada; la API sigue funcionando sola después del `pg_promote()`
- [ ] API con todos los endpoints, `/metrics` y `/health`, proceso de venta con compensaciones y cola de reintentos
- [ ] API corriendo en PC2 y PC3
- [ ] Documento: sección PostgreSQL y sección API (diagrama de secuencia del proceso de venta)
