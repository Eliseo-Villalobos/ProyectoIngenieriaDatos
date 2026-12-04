# Persona 3 — MongoDB (Replica Set + Sharding), datos compartidos y Simulador

**Tus servicios:** config servers `cfgRS` (PC1, PC2, PC3), shard `shardA` (PC1, PC2, PC3), routers `mongos`
(PC1, PC2), y opcionalmente `shardB`.
**Tu código:** `datagen/common.py` (**el primer día**, lo usan los otros dos), `infra/mongo/*`,
`datagen/gen_mongo.py`, `api/app/db/mongo_repo.py`, `simulator/simular.py`.
**Rama:** `p3-mongo-simulador`.

Lee primero [00-PLAN-GENERAL.md](00-PLAN-GENERAL.md) (sobre todo el *contrato*, sección 6).

---

## Paso 0 — `datagen/common.py` (súbelo a `main` el día 1)

Con la misma semilla, los tres generadores producen **exactamente** las mismas ventas, así que los IDs coinciden
en MySQL, PostgreSQL y MongoDB.

```python
# datagen/common.py
import random
from datetime import datetime, timedelta

SEED = 2026
N_SUCURSALES, N_PRODUCTOS, N_CLIENTES = 5, 2000, 8000
N_EMPLEADOS, N_PROVEEDORES, N_TURNOS, N_VENTAS = 150, 100, 1500, 15000
INICIO = datetime(2026, 1, 1, 8, 0)

SUCURSALES = [(1, "Centro", "CENTRO", "CDMX"), (2, "Norte", "NORTE", "Monterrey"),
              (3, "Occidente", "OCCIDENTE", "Guadalajara"), (4, "Sur", "SUR", "Oaxaca"),
              (5, "Bajío", "CENTRO", "León")]
CATEGORIAS = ["Abarrotes", "Bebidas", "Limpieza", "Electrónica", "Papelería", "Ferretería", "Farmacia", "Ropa"]
METODOS = ["EFECTIVO"] * 5 + ["TARJETA"] * 4 + ["TRANSFERENCIA"]

def rnd(n: int) -> random.Random:
    return random.Random(SEED + n)

def sucursal_de_empleado(empleado_id: int) -> int:
    return ((empleado_id - 1) % N_SUCURSALES) + 1

def empleado_de_turno(turno_id: int) -> int:
    return ((turno_id - 1) % N_EMPLEADOS) + 1

def producto_base(pid: int) -> dict:
    r = random.Random(SEED * 100000 + pid)
    cat = CATEGORIAS[pid % len(CATEGORIAS)]
    precio = round(r.uniform(8, 2500), 2)
    return {"producto_id": pid, "sku": f"SKU-{pid:06d}", "nombre": f"{cat} artículo {pid}",
            "categoria": cat, "marca": r.choice(["Acme", "Norteña", "Sol", "Max", "Prisma", "Delta"]),
            "precio": precio, "costo": round(precio * r.uniform(0.55, 0.8), 2),
            "proveedor_id": (pid % N_PROVEEDORES) + 1}

def generar_turnos():
    for t in range(1, N_TURNOS + 1):
        e = empleado_de_turno(t)
        apertura = INICIO + timedelta(hours=8 * (t - 1) // 5)
        yield {"turno_id": t, "empleado_id": e, "sucursal_id": sucursal_de_empleado(e),
               "caja_num": (t % 4) + 1, "apertura": apertura, "cierre": apertura + timedelta(hours=8)}

def generar_ventas():
    """Siempre produce las mismas 15,000 ventas (≈3 renglones c/u)."""
    r = rnd(2)
    turnos = {t["turno_id"]: t for t in generar_turnos()}
    for venta_id in range(1, N_VENTAS + 1):
        t = turnos[r.randint(1, N_TURNOS)]
        items = []
        for pid in r.sample(range(1, N_PRODUCTOS + 1), r.randint(1, 5)):
            precio, cant = producto_base(pid)["precio"], r.randint(1, 4)
            items.append({"producto_id": pid, "cantidad": cant, "precio_unitario": precio,
                          "descuento": 0.0, "importe": round(precio * cant, 2)})
        subtotal = round(sum(i["importe"] for i in items), 2)
        iva = round(subtotal * 0.16, 2)
        yield {"venta_id": venta_id, "turno_id": t["turno_id"], "sucursal_id": t["sucursal_id"],
               "empleado_id": t["empleado_id"],
               "cliente_id": r.randint(1, N_CLIENTES) if r.random() < 0.6 else None,
               "fecha": t["apertura"] + timedelta(minutes=r.randint(0, 479)),
               "items": items, "subtotal": subtotal, "descuento": 0.0, "iva": iva,
               "total": round(subtotal + iva, 2), "metodo_pago": r.choice(METODOS),
               "referencia": f"REF{venta_id:08d}"}
```

`datagen/requirements.txt`: `faker`, `pymysql`, `cryptography`, `psycopg[binary]`, `pymongo`.

---

## Paso 1 — keyFile (autenticación interna del clúster)

Un solo archivo, **idéntico en las 3 PCs**, en `infra/mongo/keyfile/mongo-keyfile`. Esa carpeta está en
`.gitignore`: **no se sube**; compártelo por USB. Generarlo en Git Bash:

```bash
mkdir -p infra/mongo/keyfile && openssl rand -base64 756 > infra/mongo/keyfile/mongo-keyfile
```

## Paso 2 — Servicios Mongo en cada PC

Mismo bloque en `infra/pc1`, `infra/pc2` y `infra/pc3` (los `mongos` **solo** en PC1 y PC2). El contenedor
copia el keyfile a una ruta interna para darle permisos `400` (en Windows el archivo montado no los tiene).

```yaml
  # ===== MongoDB (Persona 3) =====
  mongo-cfg:
    image: mongo:7.0
    container_name: mongo-cfg
    restart: unless-stopped
    entrypoint: ["bash", "-c"]
    command:
      - |
        cp /kf/mongo-keyfile /etc/mongo-keyfile && chmod 400 /etc/mongo-keyfile
        exec mongod --configsvr --replSet cfgRS --port 27019 --bind_ip_all \
          --keyFile /etc/mongo-keyfile --wiredTigerCacheSizeGB 0.25
    ports: ["27019:27019"]
    volumes:
      - mongo_cfg_data:/data/configdb
      - ../mongo/keyfile:/kf:ro

  mongo-shard-a:
    image: mongo:7.0
    container_name: mongo-shard-a
    restart: unless-stopped
    entrypoint: ["bash", "-c"]
    command:
      - |
        cp /kf/mongo-keyfile /etc/mongo-keyfile && chmod 400 /etc/mongo-keyfile
        exec mongod --shardsvr --replSet shardA --port 27018 --bind_ip_all \
          --keyFile /etc/mongo-keyfile --wiredTigerCacheSizeGB 0.5
    ports: ["27018:27018"]
    volumes:
      - mongo_shard_a_data:/data/db
      - ../mongo/keyfile:/kf:ro

  # ---- solo en PC1 y PC2 ----
  mongos:
    image: mongo:7.0
    container_name: mongos
    restart: unless-stopped
    entrypoint: ["bash", "-c"]
    command:
      - |
        cp /kf/mongo-keyfile /etc/mongo-keyfile && chmod 400 /etc/mongo-keyfile
        exec mongos --configdb cfgRS/${PC1_IP}:27019,${PC2_IP}:27019,${PC3_IP}:27019 \
          --port 27017 --bind_ip_all --keyFile /etc/mongo-keyfile
    ports: ["27017:27017"]
    volumes:
      - ../mongo/keyfile:/kf:ro

# en volumes: mongo_cfg_data: y mongo_shard_a_data:
```

Primero levanta `mongo-cfg` y `mongo-shard-a` en **las 3 PCs** (cada quien en la suya):

```powershell
docker compose --env-file ..\.env up -d mongo-cfg mongo-shard-a
```

## Paso 3 — Iniciar el Replica Set de config servers (`infra/mongo/01-cfg.js`)

Desde **PC1** (gracias a la *localhost exception* se puede iniciar sin usuario):

```powershell
docker exec -it mongo-cfg mongosh --port 27019
```

```javascript
rs.initiate({
  _id: "cfgRS", configsvr: true,
  members: [
    { _id: 0, host: "192.168.1.101:27019" },
    { _id: 1, host: "192.168.1.102:27019" },
    { _id: 2, host: "192.168.1.103:27019" }
  ]
})
rs.status().members.map(m => m.name + " " + m.stateStr)   // 1 PRIMARY + 2 SECONDARY
```

## Paso 4 — Iniciar el Replica Set del shard (`infra/mongo/02-shard.js`)

```powershell
docker exec -it mongo-shard-a mongosh --port 27018
```

```javascript
rs.initiate({
  _id: "shardA",
  members: [
    { _id: 0, host: "192.168.1.101:27018", priority: 2 },
    { _id: 1, host: "192.168.1.102:27018", priority: 1 },
    { _id: 2, host: "192.168.1.103:27018", priority: 1 }
  ]
})
// Espera unos segundos a que el prompt diga PRIMARY y crea usuarios LOCALES del shard
// (los necesita el exporter de Persona 1, que se conecta directo al shard):
db.getSiblingDB("admin").createUser({ user: "shardAdmin", pwd: "<MONGO_ADMIN_PASSWORD>", roles: ["root"] })
db.getSiblingDB("admin").createUser({ user: "exporter", pwd: "<MONGO_EXPORTER_PASSWORD>",
  roles: [{ role: "clusterMonitor", db: "admin" }, { role: "read", db: "local" }] })
```

✅ Esto es el **Replica Set de 3 miembros distribuido en 3 PCs** que pide el PDF.

## Paso 5 — Routers, alta del shard y usuarios del clúster (`infra/mongo/03-mongos.js`)

```powershell
docker compose --env-file ..\.env up -d mongos
```

(en PC1 y PC2). Luego en PC1:

```powershell
docker exec -it mongos mongosh --port 27017
```

```javascript
// Primer usuario (localhost exception), luego autentícate
db.getSiblingDB("admin").createUser({ user: "admin", pwd: "<MONGO_ADMIN_PASSWORD>", roles: ["root"] })
db.getSiblingDB("admin").auth("admin", "<MONGO_ADMIN_PASSWORD>")

sh.addShard("shardA/192.168.1.101:27018,192.168.1.102:27018,192.168.1.103:27018")

db.getSiblingDB("admin").createUser({ user: "pos_app", pwd: "<MONGO_APP_PASSWORD>",
  roles: [{ role: "readWrite", db: "pos_docs" }] })
db.getSiblingDB("admin").createUser({ user: "exporter", pwd: "<MONGO_EXPORTER_PASSWORD>",
  roles: [{ role: "clusterMonitor", db: "admin" }, { role: "read", db: "local" }] })

// ===== Sharding =====
sh.enableSharding("pos_docs")
sh.shardCollection("pos_docs.tickets", { _id: "hashed" })   // _id = venta_id
sh.shardCollection("pos_docs.eventos", { _id: "hashed" })

const d = db.getSiblingDB("pos_docs")
d.catalogo_productos.createIndex({ nombre: "text", descripcion: "text", marca: "text" })
d.catalogo_productos.createIndex({ categoria: 1 })
d.promociones.createIndex({ producto_ids: 1, inicio: 1, fin: 1 })
d.eventos.createIndex({ venta_id: 1 })
d.eventos.createIndex({ tipo: 1, fecha: -1 })
d.resenas.createIndex({ producto_id: 1 })
d.alertas_inventario.createIndex({ sucursal_id: 1, atendida: 1 })

sh.status()
```

**Justificación del sharding (documento):** `tickets` y `eventos` son las colecciones que más crecen (cada venta
genera 1 ticket y 3+ eventos), así que se reparten con clave **hashed** para distribuir escrituras de manera
uniforme. `catalogo_productos`, `promociones`, `resenas` y `alertas_inventario` son pequeñas o de lectura, y se
quedan en el *primary shard*. Hay **dos routers** (`mongos` en PC1 y PC2) y la API conoce ambos: si cae uno sigue
con el otro.

### Paso 5b — (Recomendado si hay tiempo) Segundo shard `shardB`

Con un solo shard el sharding "existe" pero no reparte nada. Para que en la demo se vea la distribución real:
agrega en las 3 PCs un servicio `mongo-shard-b` igual al `mongo-shard-a` pero con `--replSet shardB`, puerto
**27020** y volumen `mongo_shard_b_data`; inícialo como en el Paso 4 y en `mongos`:

```javascript
sh.addShard("shardB/192.168.1.101:27020,192.168.1.102:27020,192.168.1.103:27020")
// tras cargar datos:
db.getSiblingDB("pos_docs").tickets.getShardDistribution()
```

## Paso 6 — Generador (`datagen/gen_mongo.py`)

| Colección | Documentos |
|---|---|
| catalogo_productos | 2,000 |
| promociones | 100 |
| tickets | 15,000 |
| eventos | ~48,000 (3 por venta + apertura/cierre de turno) |
| resenas | 5,000 |
| alertas_inventario | 1,000 |
| **Total** | **~71,000** |

```python
# datagen/gen_mongo.py
import os
from datetime import timedelta
from pymongo import MongoClient
from faker import Faker
from common import (SEED, N_PRODUCTOS, N_SUCURSALES, N_CLIENTES, producto_base,
                    generar_ventas, generar_turnos, rnd)

fake = Faker("es_MX"); Faker.seed(SEED)
cli = MongoClient(f"mongodb://admin:{os.environ['MONGO_ADMIN_PASSWORD']}@{os.environ['PC1_IP']}:27017/"
                  f"?authSource=admin")
db = cli.pos_docs

def lotes(col, docs, n=5000):
    buf = []
    for d in docs:
        buf.append(d)
        if len(buf) == n: col.insert_many(buf, ordered=False); buf = []
    if buf: col.insert_many(buf, ordered=False)

r = rnd(10)
ATRIBUTOS = {"Electrónica": lambda: {"voltaje": "127V", "garantia_meses": r.choice([6, 12, 24])},
             "Ropa": lambda: {"talla": r.choice(["CH", "M", "G"]), "color": fake.color_name()},
             "Farmacia": lambda: {"requiere_receta": r.random() < 0.2}}
catalogo = []
for pid in range(1, N_PRODUCTOS + 1):
    p = producto_base(pid)
    catalogo.append({"_id": pid, "sku": p["sku"], "nombre": p["nombre"], "categoria": p["categoria"],
                     "marca": p["marca"], "precio_lista": p["precio"], "descripcion": fake.sentence(12),
                     "atributos": ATRIBUTOS.get(p["categoria"], dict)(), "tags": fake.words(3),
                     "activo": True})
lotes(db.catalogo_productos, catalogo)

# promociones: 100, cada una con 5–20 productos, vigentes todo diciembre 2026
# resenas: 5,000 sobre ventas históricas;  alertas_inventario: 1,000
# (mismo patrón con r y fake)

def tickets_y_eventos():
    for v in generar_ventas():
        yield ("t", {"_id": v["venta_id"], "sucursal_id": v["sucursal_id"], "turno_id": v["turno_id"],
                     "cliente_id": v["cliente_id"], "fecha": v["fecha"], "items": v["items"],
                     "subtotal": v["subtotal"], "iva": v["iva"], "total": v["total"],
                     "metodo_pago": v["metodo_pago"]})
        for k, tipo in enumerate(["VENTA_INICIADA", "STOCK_DESCONTADO", "VENTA_COMPLETADA"]):
            yield ("e", {"tipo": tipo, "venta_id": v["venta_id"], "sucursal_id": v["sucursal_id"],
                         "fecha": v["fecha"] + timedelta(seconds=k)})

t, e = [], []
for tipo, d in tickets_y_eventos():
    (t if tipo == "t" else e).append(d)
lotes(db.tickets, t); lotes(db.eventos, e)
lotes(db.eventos, ({"tipo": "TURNO_ABIERTO", "turno_id": x["turno_id"], "sucursal_id": x["sucursal_id"],
                    "fecha": x["apertura"]} for x in generar_turnos()))
print({c: db[c].estimated_document_count() for c in db.list_collection_names()})
```

## Paso 7 — `api/app/db/mongo_repo.py`

La API se conecta a **los dos mongos**; el driver cambia de uno a otro si cae.

```python
from datetime import datetime, timezone
from pymongo import MongoClient
from app.config import settings

cli = MongoClient(f"mongodb://pos_app:{settings.MONGO_APP_PASSWORD}@{settings.PC1_IP}:27017,"
                  f"{settings.PC2_IP}:27017/pos_docs?authSource=admin",
                  serverSelectionTimeoutMS=3000, w="majority", retryWrites=True)
db = cli.pos_docs
ahora = lambda: datetime.now(timezone.utc)

def ping():
    try: cli.admin.command("ping"); return True
    except Exception: return False

def obtener_productos(ids):
    return {d["_id"]: d for d in db.catalogo_productos.find({"_id": {"$in": ids}, "activo": True},
                                                          {"nombre": 1, "precio_lista": 1, "categoria": 1})}

def buscar_catalogo(texto, limite=20):
    return list(db.catalogo_productos.find({"$text": {"$search": texto}}).limit(limite))

def promociones_vigentes(ids, sucursal_id):
    out = {}
    for p in db.promociones.find({"producto_ids": {"$in": ids}, "inicio": {"$lte": ahora()},
                                  "fin": {"$gte": ahora()}, "sucursales": sucursal_id}):
        for pid in p["producto_ids"]:
            if pid in ids: out[pid] = max(out.get(pid, 0), p["valor"])
    return out

def guardar_ticket(ticket):            # upsert → reintentar no duplica
    db.tickets.replace_one({"_id": ticket["_id"]}, {**ticket, "fecha": ahora()}, upsert=True)

def registrar_evento(tipo, datos):     db.eventos.insert_one({"tipo": tipo, "fecha": ahora(), **datos})
def registrar_evento_dict(d):          registrar_evento(d.pop("tipo"), d)
def guardar_resena(r):                 db.resenas.insert_one({**r, "fecha": ahora()})
def guardar_alerta(a):                 db.alertas_inventario.insert_one({**a, "fecha": ahora(), "atendida": False})
```

`w="majority"`: una escritura se confirma cuando 2 de 3 miembros la tienen → si cae una PC no se pierde nada.

---

## Paso 8 — Simulador de transacciones (`simulator/simular.py`)

Simula **cajeros concurrentes**: cada uno abre turno, hace N ventas aleatorias (algunas con cliente, algunas
con reseña), y cierra turno. Alterna entre las dos APIs y reintenta en la otra si una no responde.

```python
import argparse, asyncio, random, time, statistics
from collections import Counter
import httpx

ap = argparse.ArgumentParser()
ap.add_argument("--apis", default="http://192.168.1.102:8000,http://192.168.1.103:8000")
ap.add_argument("--cajeros", type=int, default=10)
ap.add_argument("--ventas", type=int, default=10, help="ventas por cajero")
ap.add_argument("--pausa", type=float, default=0.2, help="segundos entre ventas de un cajero")
args = ap.parse_args()
APIS = args.apis.split(",")
codigos, latencias = Counter(), []

async def llamar(cli, metodo, ruta, **kw):
    for intento in range(len(APIS) * 2):
        base = APIS[intento % len(APIS)]
        try:
            t = time.perf_counter()
            r = await cli.request(metodo, base + ruta, timeout=10, **kw)
            latencias.append(time.perf_counter() - t); codigos[r.status_code] += 1
            if r.status_code != 503: return r
        except httpx.HTTPError:
            codigos["sin_conexion"] += 1
        await asyncio.sleep(0.5)
    return None

async def cajero(cli, n):
    rnd = random.Random(n)
    empleado = rnd.randint(1, 150); sucursal = ((empleado - 1) % 5) + 1
    r = await llamar(cli, "POST", "/turnos", json={"empleado_id": empleado, "sucursal_id": sucursal,
                                                   "caja_num": (n % 4) + 1})
    if not r or r.status_code != 200: return
    turno = r.json()["turno_id"]
    for _ in range(args.ventas):
        items = [{"producto_id": rnd.randint(1, 2000), "cantidad": rnd.randint(1, 4)}
                 for _ in range(rnd.randint(1, 6))]
        venta = {"turno_id": turno, "sucursal_id": sucursal, "items": items,
                 "cliente_id": rnd.randint(1, 8000) if rnd.random() < 0.6 else None,
                 "metodo_pago": rnd.choice(["EFECTIVO", "TARJETA", "TRANSFERENCIA"])}
        r = await llamar(cli, "POST", "/ventas", json=venta)
        if r and r.status_code == 200 and rnd.random() < 0.1:
            await llamar(cli, "POST", "/resenas", json={"venta_id": r.json()["_id"],
                         "producto_id": items[0]["producto_id"], "cliente_id": venta["cliente_id"],
                         "calificacion": rnd.randint(1, 5), "comentario": "Simulada"})
        await asyncio.sleep(args.pausa * rnd.uniform(0.5, 1.5))
    await llamar(cli, "POST", f"/turnos/{turno}/cerrar")

async def main():
    t0 = time.perf_counter()
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=200)) as cli:
        await asyncio.gather(*(cajero(cli, i) for i in range(args.cajeros)))
    dur = time.perf_counter() - t0
    lat = sorted(latencias)
    print(f"\nDuración: {dur:.1f}s  |  Peticiones: {len(lat)}  |  {len(lat)/dur:.1f} req/s")
    print(f"Latencia p50 {statistics.median(lat)*1000:.0f} ms  p95 {lat[int(len(lat)*.95)]*1000:.0f} ms")
    print("Códigos:", dict(codigos))

asyncio.run(main())
```

Escenarios para la demo (`pip install httpx` en el venv del simulador):

| Escenario | Comando | Ventas aprox. |
|---|---|---|
| Decenas | `python simulator\simular.py --cajeros 5 --ventas 5` | 25 |
| Cientos | `python simulator\simular.py --cajeros 20 --ventas 20` | 400 |
| Miles | `python simulator\simular.py --cajeros 50 --ventas 60 --pausa 0.05` | 3,000 |
| Estrés | `python simulator\simular.py --cajeros 150 --ventas 50 --pausa 0` | 7,500 |

Guarda la salida de cada corrida (y una captura de Grafana durante la corrida) en `docs/entregable/pruebas/`.

---

## Tu checklist

- [ ] `common.py` en `main` el día 1
- [ ] `cfgRS` y `shardA` con 3 miembros (uno por PC), `rs.status()` sano
- [ ] 2 `mongos`, shard agregado, `tickets` y `eventos` shardeadas, `sh.status()` correcto
- [ ] keyFile + usuarios (`admin`, `pos_app`, `exporter`; y `shardAdmin`/`exporter` locales del shard)
- [ ] ≥50,000 documentos en 6 colecciones
- [ ] `mongo_repo.py` cumple el contrato
- [ ] Simulador funcionando en los 4 escenarios, con resultados guardados
- [ ] Documento: sección MongoDB, sección Simulador/rendimiento, y **bitácora de problemas** del equipo
