# Punto de Venta Distribuido — Plan general del equipo

> Léanlo **los tres** antes de empezar. Aquí está la arquitectura, quién hace qué, cómo se organiza el
> repositorio, la red, y el "contrato" que permite que cada quien trabaje por separado y luego todo encaje.
>
> Guías individuales:
> - [01 — Persona 1: MySQL + Monitoreo](01-PERSONA1-MySQL-Monitoreo.md)
> - [02 — Persona 2: PostgreSQL + API](02-PERSONA2-PostgreSQL-API.md)
> - [03 — Persona 3: MongoDB + Simulador + datos comunes](03-PERSONA3-MongoDB-Simulador.md)
> - [04 — Integración, pruebas de falla, demo y entregable](04-INTEGRACION-Pruebas-Demo.md)

---

## 1. ¿Qué vamos a construir?

Un **sistema de punto de venta (POS) para una cadena de 5 sucursales**. Los cajeros abren turno, escanean
productos, cobran, se emite un ticket, se descuenta inventario y, si un producto baja de su mínimo, se genera
automáticamente una orden de compra al proveedor.

### Por qué tres gestores (esto va en el documento, así lo justificamos)

| Gestor | Qué guarda | Por qué ese gestor |
|---|---|---|
| **MySQL** (`pos_ventas`) | Empleados, clientes, turnos de caja, ventas, detalle, pagos | Transacciones ACID de caja, muchas inserciones cortas, replicación primario-réplica sencilla con GTID. |
| **PostgreSQL** (`pos_inventario`) | Sucursales, proveedores, productos (precio/costo), inventario por sucursal, movimientos, compras | Particionamiento declarativo nativo (fragmentación horizontal por sucursal), `CHECK (existencia >= 0)`, bloqueo por fila para concurrencia de stock, Streaming Replication. |
| **MongoDB** (`pos_docs`) | Catálogo con atributos variables, tickets completos, bitácora de eventos, reseñas, promociones, alertas | Esquema flexible (cada categoría tiene atributos distintos), el ticket se lee como un solo documento, y los eventos son de altísimo volumen → sharding. |

### Proceso de negocio completo: "Venta en caja" (usa TODAS las tablas y colecciones)

```
 1. Abrir turno ............... MySQL: empleados, turnos_caja            Mongo: eventos
 2. Escanear productos ........ Mongo: catalogo_productos, promociones
 3. Identificar cliente ....... MySQL: cliente_identidad (+ cliente_contacto para el ticket)
 4. Crear venta (ABIERTA) ..... MySQL: ventas, detalle_venta              Mongo: eventos
 5. Descontar inventario ...... PostgreSQL: sucursales, productos, inventario, movimientos_inventario
 6. Cobrar y confirmar ........ MySQL: pagos, ventas (PAGADA)
 7. Emitir ticket ............. Mongo: tickets, eventos
 8. Reabasto automático ....... PostgreSQL: proveedores, compras_proveedor, detalle_compra   Mongo: alertas_inventario
 9. Reseña del cliente ........ Mongo: resenas
10. Cerrar turno .............. MySQL: turnos_caja                         Mongo: eventos
```

Si algo falla a la mitad se **compensa** (patrón *saga*): si no hay stock la venta queda `CANCELADA`; si falla el
pago se devuelve el stock; si Mongo no responde, el ticket/evento va a una cola de reintentos.

---

## 2. Arquitectura física (3 computadoras)

> Las IP son de ejemplo. Cuando tengan la red armada, **reemplacen 192.168.1.101/102/103** por las reales en
> `infra/.env` y en los archivos que lo indiquen.

| Servicio | PC1 — 192.168.1.101 | PC2 — 192.168.1.102 | PC3 — 192.168.1.103 |
|---|---|---|---|
| MySQL | **Primario** :3306 | — | **Réplica** :3306 |
| PostgreSQL | — | **Primario** :5432 | **Standby** :5432 |
| Mongo config servers (`cfgRS`) | miembro :27019 | miembro :27019 | miembro :27019 |
| Mongo shard (`shardA`) | miembro :27018 | miembro :27018 | miembro :27018 |
| Mongo shard opcional (`shardB`) | miembro :27020 | miembro :27020 | miembro :27020 |
| Router `mongos` | :27017 | :27017 | — |
| API (FastAPI) | — | **Principal** :8000 | **Secundaria** :8000 |
| Prometheus / Grafana | :9090 / :3000 | — | — |
| Exporters de BD (contenedores) | todos en PC1 | — | — |
| `windows_exporter` (CPU/RAM/disco) | :9182 | :9182 | :9182 |
| Simulador | — | — | se ejecuta aquí (o en cualquier laptop) |

```
                     ┌────────────── Simulador / Cliente ──────────────┐
                     ▼                                                  ▼
              API principal (PC2:8000)                       API secundaria (PC3:8000)
                     │  (las BD nunca se hablan entre sí; todo pasa por la API)
     ┌───────────────┼──────────────────────────────┐
     ▼               ▼                              ▼
  MySQL           PostgreSQL                     mongos (PC1, PC2)
  PC1 ──GTID──► PC3   PC2 ──streaming──► PC3        │
                                               cfgRS (PC1,PC2,PC3)
                                               shardA (PC1,PC2,PC3)
  Prometheus+Grafana en PC1 ◄── exporters ◄── todas las BD, APIs y hosts
```

**Dueño de servicio ≠ dueño de máquina.** Cada persona es responsable de *sus servicios* en las 3 PCs
(p. ej. Persona 1 configura también la réplica MySQL que vive en PC3). Lo ideal es que PC1 sea la laptop de
Persona 1, PC2 la de Persona 2 y PC3 la de Persona 3, pero los días de integración se sientan juntos.

**Requisitos de hardware:** 8 GB de RAM mínimo; PC3 corre más cosas (ideal 16 GB). Los `mongod` se limitan con
`--wiredTigerCacheSizeGB` para no comerse la RAM.

---

## 3. Reparto de trabajo

| | Persona 1 | Persona 2 | Persona 3 |
|---|---|---|---|
| Base de datos | **MySQL**: esquema, fragmentación vertical, replicación PC1→PC3, failover, generador de 50k+ | **PostgreSQL**: esquema, fragmentación horizontal (particiones por sucursal), streaming PC2→PC3, failover, generador de 50k+ | **MongoDB**: cfgRS + shardA (+ shardB opcional) + mongos, sharding, seguridad con keyFile, generador de 50k+ |
| Código | `api/app/db/mysql_repo.py` | **Esqueleto de la API**, `pg_repo.py`, orquestación de la venta (`services/`), métricas de la API | `mongo_repo.py`, **simulador de transacciones**, `datagen/common.py` (datos compartidos) |
| Transversal | **Prometheus + Grafana**, exporters, red y firewall, inventario de equipos | Integración de los 3 repos, endpoint `/health` | Pruebas de carga, reporte de rendimiento |
| Documento | Secciones MySQL + Monitoreo + red; **consolida el documento final** | Secciones PostgreSQL + API | Secciones MongoDB + Simulador; **bitácora de problemas** |

Todos deben poder explicar **todo** (la defensa es individual). En la guía 04 hay una sesión de "intercambio".

---

## 4. Calendario sugerido (hoy es 18-nov; ajusten a la fecha exacta de entrega)

| Semana | Meta | Entregable interno |
|---|---|---|
| **1** (18–24 nov) | Red + Docker + repo listos. Cada quien levanta **su** BD en **su** PC, crea el esquema y empieza el generador. | `docker compose up` funciona en cada PC; esquemas en el repo. |
| **2** (25 nov–1 dic) | Replicación/sharding **entre PCs**. Datos de 50k+ cargados. Repos de la API escritos contra el contrato. | Réplicas sincronizando; conteos ≥50k en las 3 BD. |
| **3** (2–8 dic) | API completa con el proceso de venta, simulador, Prometheus + Grafana. | Simulador generando miles de ventas visibles en Grafana. |
| **4** (9–15 dic) | Pruebas de falla, ajustes, documento, ensayo de la demo (2 veces). | Documento final + guion de demo. |

---

## 5. Preparación común (los 3, en cada PC)

### 5.1 Software

1. **Docker Desktop** (backend WSL2). Verificar: `docker version` y `docker compose version` (≥ 2.20).
2. **Git** para Windows (incluye Git Bash y `openssl`).
3. **Python 3.12** (marcar "Add to PATH").
4. **VS Code**. Opcional: DBeaver (MySQL/PostgreSQL) y MongoDB Compass.
5. `windows_exporter` (lo instala Persona 1 en las 3 PCs; ver guía 01).

### 5.2 Red

1. Conecten las 3 PCs al **mismo router/switch propio** (un router barato o el hotspot de un celular).
   ⚠️ El WiFi de la escuela suele bloquear el tráfico entre clientes; no confíen en él para la demo.
2. Pongan **IP fija** (Configuración → Red → adaptador → Asignación de IP → Manual) o reserven por DHCP en el router.
3. Marquen la red como **Privada** (PowerShell como administrador):

```powershell
Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
```

4. Abran el firewall **solo para la subred** (PowerShell como administrador, en las 3 PCs):

```powershell
New-NetFirewallRule -DisplayName "POS-Distribuido" -Direction Inbound -Protocol TCP -LocalPort 3000,3306,5432,8000,9090,9182,27017-27020 -RemoteAddress 192.168.1.0/24 -Action Allow
```

```powershell
New-NetFirewallRule -DisplayName "POS-Ping" -Direction Inbound -Protocol ICMPv4 -IcmpType 8 -RemoteAddress 192.168.1.0/24 -Action Allow
```

5. Prueben desde cada PC hacia las otras:

```powershell
ping 192.168.1.102
```

```powershell
Test-NetConnection 192.168.1.102 -Port 5432
```

> 🔐 **Nota de seguridad importante (va en el documento):** con Docker Desktop en Windows, el contenedor ve las
> conexiones como si vinieran de una IP interna de Docker, no de la IP real de la otra PC. Por eso los usuarios
> de MySQL se crean con host `'%'` y `pg_hba.conf` acepta `0.0.0.0/0` **con contraseña SCRAM**. El control de
> "quién puede conectarse" lo hace el **firewall de Windows**, restringido a `192.168.1.0/24`.

### 5.3 Repositorio (lo crea Persona 2 en GitHub e invita a los otros dos)

```
pos-distribuido/
├── .gitattributes            # * text=auto eol=lf   (evita CRLF en .sh/.conf/.sql)
├── .gitignore                # .env, infra/mongo/keyfile/, .venv/, __pycache__/, *.log
├── README.md
├── infra/
│   ├── .env.example          # se copia a infra/.env (NO se sube)
│   ├── pc1/docker-compose.yml   # MySQL primario, Mongo (cfg, shard, mongos), monitoreo
│   ├── pc2/docker-compose.yml   # PostgreSQL primario, Mongo (cfg, shard, mongos)
│   ├── pc3/docker-compose.yml   # MySQL réplica, PG standby, Mongo (cfg, shard)
│   ├── mysql/                # schema.sql, usuarios.sql, replicacion.sql, promover.sql   (P1)
│   ├── postgres/             # pg_hba.conf, init.sql, schema.sql                         (P2)
│   ├── mongo/                # 01-cfg.js, 02-shard.js, 03-mongos.js, keyfile/ (ignorado) (P3)
│   └── monitoring/           # prometheus.yml, grafana/provisioning/...                 (P1)
├── datagen/
│   ├── common.py             # constantes y generador determinista compartido           (P3)
│   ├── gen_mysql.py          # (P1)
│   ├── gen_postgres.py       # (P2)
│   ├── gen_mongo.py          # (P3)
│   └── requirements.txt
├── api/
│   ├── requirements.txt
│   └── app/
│       ├── config.py, main.py, metrics.py, errores.py, cola_reintentos.py   (P2)
│       ├── db/mysql_repo.py  (P1)   db/pg_repo.py (P2)   db/mongo_repo.py (P3)
│       └── services/venta_service.py, reabasto_service.py                   (P2)
├── simulator/simular.py      # (P3)
└── docs/
    ├── guia/                 # estas guías
    └── entregable/           # documento final, diagramas, bitácora
```

Flujo de Git:

```powershell
git clone https://github.com/<usuario>/pos-distribuido.git
```

```powershell
git checkout -b p1-mysql-monitoreo
```

Ramas: `p1-mysql-monitoreo`, `p2-postgres-api`, `p3-mongo-simulador`. Se integra a `main` con Pull Request
revisado por otra persona. **Nunca suban `infra/.env` ni el keyfile de Mongo.**

Los tres editan los `docker-compose.yml` de las PCs, pero **cada quien solo toca sus servicios**; marquen las
secciones con comentarios `# ===== MySQL (Persona 1) =====` para evitar conflictos.

### 5.4 Variables de entorno (`infra/.env.example`)

```ini
PC1_IP=192.168.1.101
PC2_IP=192.168.1.102
PC3_IP=192.168.1.103

MYSQL_ROOT_PASSWORD=cambia_esto
MYSQL_REPL_PASSWORD=cambia_esto
MYSQL_APP_PASSWORD=cambia_esto
MYSQL_EXPORTER_PASSWORD=cambia_esto

PG_SUPERUSER_PASSWORD=cambia_esto
PG_REPL_PASSWORD=cambia_esto
PG_APP_PASSWORD=cambia_esto
PG_EXPORTER_PASSWORD=cambia_esto

MONGO_ADMIN_PASSWORD=cambia_esto
MONGO_APP_PASSWORD=cambia_esto
MONGO_EXPORTER_PASSWORD=cambia_esto

GRAFANA_ADMIN_PASSWORD=cambia_esto
```

Cada PC tiene una copia idéntica en `infra/.env` (compártanla por USB o un chat privado). Cada PC levanta lo
suyo así:

```powershell
cd infra\pc1
```

```powershell
docker compose --env-file ..\.env up -d
```

---

## 6. EL CONTRATO (lo que permite trabajar por separado y unir al final)

### 6.1 Datos compartidos (IDs iguales en las 3 BD)

Todos los generadores importan `datagen/common.py` (lo escribe Persona 3 **el primer día**):

| Constante | Valor | Regla |
|---|---|---|
| `N_SUCURSALES` | 5 | `sucursal_id` 1..5 |
| `N_PRODUCTOS` | 2000 | `producto_id` 1..2000 (mismo id en Mongo `_id`, PG `productos`, MySQL `detalle_venta`) |
| `N_CLIENTES` | 8000 | `cliente_id` 1..8000 |
| `N_EMPLEADOS` | 150 | sucursal del empleado = `((empleado_id-1) % 5) + 1` |
| `N_PROVEEDORES` | 100 | |
| `N_TURNOS` | 1500 | empleado del turno = `((turno_id-1) % 150) + 1` |
| `N_VENTAS` | 15000 | históricas; las nuevas empiezan en 15001 (AUTO_INCREMENT) |
| `SEED` | 2026 | `random.Random(SEED)` → todos generan exactamente los mismos datos |

### 6.2 Funciones que cada repositorio debe exponer (firmas fijas)

La API (Persona 2) programa **contra estas firmas** desde el día 1, aunque las otras aún no estén listas.
Todas lanzan `BDNoDisponible("mysql"|"postgres"|"mongo")` (en `api/app/errores.py`) si no hay conexión.

**`db/mysql_repo.py` (Persona 1)**
```python
def abrir_turno(empleado_id: int, sucursal_id: int, caja_num: int) -> int: ...
def turno_abierto(turno_id: int) -> dict | None: ...          # {turno_id, empleado_id, sucursal_id, nombre_empleado}
def cerrar_turno(turno_id: int) -> dict: ...                   # {turno_id, ventas, total_vendido}
def obtener_cliente(cliente_id: int) -> dict | None: ...       # {cliente_id, nombre, apellidos, nivel, puntos}
def crear_venta(turno_id, sucursal_id, cliente_id, items, subtotal, descuento, iva, total) -> int: ...  # estado ABIERTA
def registrar_pago_y_cerrar(venta_id: int, metodo: str, monto: float, referencia: str | None) -> None: ...
def cancelar_venta(venta_id: int, motivo: str) -> None: ...
def sumar_puntos(cliente_id: int, puntos: int) -> None: ...
def ping() -> bool: ...
```
`items` = `[{"producto_id": int, "cantidad": int, "precio_unitario": float, "descuento": float, "importe": float}]`

**`db/pg_repo.py` (Persona 2)**
```python
class StockInsuficiente(Exception): producto_id: int
def precios(producto_ids: list[int]) -> dict[int, dict]: ...   # respaldo si Mongo cae: {id: {nombre, precio}}
def descontar_stock(sucursal_id: int, venta_id: int, items: list[dict]) -> None: ...  # atómico; lanza StockInsuficiente
def devolver_stock(sucursal_id: int, venta_id: int, items: list[dict]) -> None: ...
def productos_bajo_minimo(sucursal_id: int, producto_ids: list[int]) -> list[dict]: ...
def crear_compra(sucursal_id: int, faltantes: list[dict]) -> int | None: ...
def ping() -> bool: ...
```

**`db/mongo_repo.py` (Persona 3)**
```python
def obtener_productos(producto_ids: list[int]) -> dict[int, dict]: ...   # {id: {nombre, precio_lista, categoria}}
def buscar_catalogo(texto: str, limite: int = 20) -> list[dict]: ...
def promociones_vigentes(producto_ids: list[int], sucursal_id: int) -> dict[int, float]: ...  # {id: % descuento}
def guardar_ticket(ticket: dict) -> None: ...
def registrar_evento(tipo: str, datos: dict) -> None: ...
def guardar_resena(resena: dict) -> None: ...
def guardar_alerta(alerta: dict) -> None: ...
def ping() -> bool: ...
```

### 6.3 Endpoints de la API (los usa el simulador)

| Método | Ruta | Cuerpo / parámetros | Respuesta |
|---|---|---|---|
| GET | `/health` | — | `{"mysql": true, "postgres": true, "mongo": true}` |
| GET | `/productos?q=texto` | — | lista del catálogo |
| POST | `/turnos` | `{"empleado_id", "sucursal_id", "caja_num"}` | `{"turno_id"}` |
| POST | `/turnos/{id}/cerrar` | — | resumen |
| POST | `/ventas` | `{"turno_id", "sucursal_id", "cliente_id"?, "metodo_pago", "items": [{"producto_id","cantidad"}]}` | ticket |
| POST | `/resenas` | `{"venta_id","producto_id","cliente_id","calificacion","comentario"}` | `{"ok": true}` |
| GET | `/metrics` | — | métricas Prometheus |

Códigos: `200` ok, `409` sin stock / turno cerrado, `503` una BD crítica no disponible.

---

## 7. Checklist de requisitos del PDF (márquenlo conforme avancen)

- [ ] MySQL: ≥5 tablas relacionadas (tenemos 7), ≥50,000 registros, fragmentación vertical, replicación
- [ ] PostgreSQL: ≥5 tablas (tenemos 7), ≥50,000 registros, fragmentación horizontal justificada, Streaming Replication
- [ ] MongoDB: ≥5 colecciones (tenemos 6), ≥50,000 documentos, Replica Set de 3 miembros en 3 PCs, sharding con mongos + config servers
- [ ] API/backend que usa los 3 gestores
- [ ] Proceso de negocio completo que toca todas las tablas y colecciones
- [ ] Simulador automático (decenas / cientos / miles de transacciones)
- [ ] 3 computadoras físicas en red local, con servicios realmente distribuidos
- [ ] Prometheus + Grafana centralizado
- [ ] Recuperación ante fallas probada (guía 04)
- [ ] Seguridad: usuarios con mínimo privilegio, contraseñas fuera del repo, keyFile en Mongo, firewall por subred
- [ ] Documento: diagrama de red, inventario (equipos/IP/puertos/versiones), instalación, configs y scripts, bitácora
