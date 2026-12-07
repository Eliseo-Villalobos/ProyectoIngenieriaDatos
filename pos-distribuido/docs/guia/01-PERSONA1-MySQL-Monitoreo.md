# Persona 1 — MySQL (fragmentación vertical + replicación) y Monitoreo

**Tus servicios:** MySQL primario (PC1), MySQL réplica (PC3), Prometheus + Grafana + exporters (PC1),
`windows_exporter` (las 3 PCs).
**Tu código:** `infra/mysql/*`, `infra/monitoring/*`, `datagen/gen_mysql.py`, `api/app/db/mysql_repo.py`.
**Rama:** `p1-mysql-monitoreo`.

Lee primero [00-PLAN-GENERAL.md](00-PLAN-GENERAL.md) (sobre todo el *contrato*, sección 6).

---

## Paso 1 — Levantar el MySQL primario en PC1

En `infra/pc1/docker-compose.yml` agrega tu sección. Los parámetros van en `command:` y **no** en un `.cnf`
montado, porque en Windows el archivo montado aparece con permisos 777 y MySQL lo ignora sin avisar.

```yaml
services:
  # ===== MySQL (Persona 1) =====
  mysql-primary:
    image: mysql:8.4
    container_name: mysql-primary
    restart: unless-stopped
    environment:
      MYSQL_ROOT_PASSWORD: ${MYSQL_ROOT_PASSWORD}
    command:
      - --server-id=1
      - --log-bin=mysql-bin
      - --gtid-mode=ON
      - --enforce-gtid-consistency=ON
      - --skip-name-resolve
      - --max-connections=500
    ports: ["3306:3306"]
    volumes:
      - mysql_primary_data:/var/lib/mysql

volumes:
  mysql_primary_data:
```

> No pongas `MYSQL_DATABASE` ni scripts en `docker-entrypoint-initdb.d`: lo que se crea durante la
> inicialización no queda bien en el binlog y la réplica fallaría. Todo se crea **después** de activar la
> replicación (Paso 3).

```powershell
cd infra\pc1
```

```powershell
docker compose --env-file ..\.env up -d mysql-primary
```

```powershell
docker logs -f mysql-primary
```

Espera a ver `ready for connections`. Para entrar a la consola:

```powershell
docker exec -it mysql-primary mysql -uroot -p
```

## Paso 2 — Levantar la réplica en PC3 (siéntate con Persona 3)

En `infra/pc3/docker-compose.yml`:

```yaml
  # ===== MySQL réplica (Persona 1) =====
  mysql-replica:
    image: mysql:8.4
    container_name: mysql-replica
    restart: unless-stopped
    environment:
      MYSQL_ROOT_PASSWORD: ${MYSQL_ROOT_PASSWORD}
    command:
      - --server-id=2
      - --log-bin=mysql-bin
      - --relay-log=relay-bin
      - --gtid-mode=ON
      - --enforce-gtid-consistency=ON
      - --log-replica-updates=ON
      - --skip-name-resolve
    ports: ["3306:3306"]
    volumes:
      - mysql_replica_data:/var/lib/mysql
# (agrega mysql_replica_data en la sección volumes: del archivo)
```

```powershell
docker compose --env-file ..\.env up -d mysql-replica
```

## Paso 3 — Configurar la replicación (GTID, asíncrona)

Guarda estos comandos en `infra/mysql/replicacion.sql` (con las contraseñas como `<...>`; en el documento se
explican).

**En el PRIMARIO (PC1):**

```sql
-- Limpia el historial de la inicialización del contenedor para empezar "en cero"
RESET BINARY LOGS AND GTIDS;

CREATE USER 'repl'@'%' IDENTIFIED BY '<MYSQL_REPL_PASSWORD>';
GRANT REPLICATION SLAVE ON *.* TO 'repl'@'%';
```

**En la RÉPLICA (PC3):**

```sql
RESET BINARY LOGS AND GTIDS;

CHANGE REPLICATION SOURCE TO
  SOURCE_HOST = '192.168.1.101',
  SOURCE_PORT = 3306,
  SOURCE_USER = 'repl',
  SOURCE_PASSWORD = '<MYSQL_REPL_PASSWORD>',
  SOURCE_AUTO_POSITION = 1,
  GET_SOURCE_PUBLIC_KEY = 1;

START REPLICA;

-- La réplica solo acepta escrituras que vengan de la replicación
SET PERSIST super_read_only = ON;

SHOW REPLICA STATUS\G
```

✅ Debes ver `Replica_IO_Running: Yes`, `Replica_SQL_Running: Yes` y `Seconds_Behind_Source: 0`.
Si no, revisa `Last_IO_Error` (casi siempre es el firewall o la IP).

**Prueba rápida:** en el primario `CREATE DATABASE prueba;` → en la réplica `SHOW DATABASES;` → debe aparecer.
Luego `DROP DATABASE prueba;` en el primario.

## Paso 4 — Esquema con fragmentación vertical (`infra/mysql/schema.sql`)

Se ejecuta **solo en el primario**; llega solo a la réplica.

```sql
CREATE DATABASE IF NOT EXISTS pos_ventas CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE pos_ventas;

CREATE TABLE empleados (
  empleado_id  INT PRIMARY KEY,
  nombre       VARCHAR(120) NOT NULL,
  puesto       ENUM('CAJERO','SUPERVISOR','GERENTE') NOT NULL DEFAULT 'CAJERO',
  sucursal_id  INT NOT NULL,                 -- referencia lógica a PostgreSQL.sucursales
  activo       BOOLEAN NOT NULL DEFAULT TRUE,
  INDEX idx_emp_suc (sucursal_id)
) ENGINE=InnoDB;

-- ===== FRAGMENTACIÓN VERTICAL de la entidad CLIENTE =====
-- Fragmento 1 (caliente): lo que la caja usa en cada venta
CREATE TABLE cliente_identidad (
  cliente_id      INT PRIMARY KEY,
  nombre          VARCHAR(80)  NOT NULL,
  apellidos       VARCHAR(120) NOT NULL,
  rfc             VARCHAR(13),
  fecha_registro  DATE NOT NULL,
  nivel           ENUM('BASICO','PLATA','ORO') NOT NULL DEFAULT 'BASICO',
  puntos          INT NOT NULL DEFAULT 0
) ENGINE=InnoDB;

-- Fragmento 2 (frío y sensible): datos de contacto/entrega
CREATE TABLE cliente_contacto (
  cliente_id  INT PRIMARY KEY,
  email       VARCHAR(150),
  telefono    VARCHAR(20),
  calle       VARCHAR(150),
  ciudad      VARCHAR(80),
  cp          CHAR(5),
  CONSTRAINT fk_contacto_identidad FOREIGN KEY (cliente_id)
      REFERENCES cliente_identidad(cliente_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Reconstrucción de la entidad original (join por la clave común cliente_id)
CREATE VIEW v_clientes AS
SELECT i.cliente_id, i.nombre, i.apellidos, i.rfc, i.fecha_registro, i.nivel, i.puntos,
       c.email, c.telefono, c.calle, c.ciudad, c.cp
FROM cliente_identidad i JOIN cliente_contacto c USING (cliente_id);

CREATE TABLE turnos_caja (
  turno_id       INT AUTO_INCREMENT PRIMARY KEY,
  empleado_id    INT NOT NULL,
  sucursal_id    INT NOT NULL,
  caja_num       TINYINT NOT NULL,
  apertura       DATETIME NOT NULL,
  cierre         DATETIME NULL,
  fondo_inicial  DECIMAL(10,2) NOT NULL DEFAULT 1000,
  total_vendido  DECIMAL(12,2) NULL,
  CONSTRAINT fk_turno_empleado FOREIGN KEY (empleado_id) REFERENCES empleados(empleado_id)
) ENGINE=InnoDB;

CREATE TABLE ventas (
  venta_id     BIGINT AUTO_INCREMENT PRIMARY KEY,
  turno_id     INT NOT NULL,
  cliente_id   INT NULL,
  sucursal_id  INT NOT NULL,
  fecha        DATETIME NOT NULL,
  subtotal     DECIMAL(12,2) NOT NULL,
  descuento    DECIMAL(12,2) NOT NULL DEFAULT 0,
  iva          DECIMAL(12,2) NOT NULL,
  total        DECIMAL(12,2) NOT NULL,
  estado       ENUM('ABIERTA','PAGADA','CANCELADA') NOT NULL DEFAULT 'ABIERTA',
  motivo_cancelacion VARCHAR(60) NULL,
  CONSTRAINT fk_venta_turno   FOREIGN KEY (turno_id)   REFERENCES turnos_caja(turno_id),
  CONSTRAINT fk_venta_cliente FOREIGN KEY (cliente_id) REFERENCES cliente_identidad(cliente_id),
  INDEX idx_venta_suc_fecha (sucursal_id, fecha)
) ENGINE=InnoDB;

CREATE TABLE detalle_venta (
  detalle_id       BIGINT AUTO_INCREMENT PRIMARY KEY,
  venta_id         BIGINT NOT NULL,
  producto_id      INT NOT NULL,             -- referencia lógica a Mongo/PostgreSQL
  cantidad         INT NOT NULL,
  precio_unitario  DECIMAL(10,2) NOT NULL,
  descuento        DECIMAL(10,2) NOT NULL DEFAULT 0,
  importe          DECIMAL(12,2) NOT NULL,
  CONSTRAINT fk_detalle_venta FOREIGN KEY (venta_id) REFERENCES ventas(venta_id) ON DELETE CASCADE,
  INDEX idx_detalle_producto (producto_id)
) ENGINE=InnoDB;

CREATE TABLE pagos (
  pago_id     BIGINT AUTO_INCREMENT PRIMARY KEY,
  venta_id    BIGINT NOT NULL,
  metodo      ENUM('EFECTIVO','TARJETA','TRANSFERENCIA') NOT NULL,
  monto       DECIMAL(12,2) NOT NULL,
  referencia  VARCHAR(40),
  fecha       DATETIME NOT NULL,
  CONSTRAINT fk_pago_venta FOREIGN KEY (venta_id) REFERENCES ventas(venta_id)
) ENGINE=InnoDB;
```

Ejecútalo desde tu PC (el archivo se copia al contenedor):

```powershell
Get-Content infra\mysql\schema.sql | docker exec -i mysql-primary mysql -uroot -p<MYSQL_ROOT_PASSWORD>
```

**Justificación de la fragmentación vertical (para el documento):** la caja consulta en cada venta solo
nombre, nivel y puntos → `cliente_identidad` es pequeña y cabe en memoria (buffer pool). Los datos de contacto
se usan rara vez (facturación, marketing) y son **datos personales sensibles**, así que al separarlos se les
pueden dar permisos distintos. `v_clientes` demuestra que la entidad se reconstruye sin pérdida con un JOIN por
`cliente_id`. *(Mejora opcional: mover `cliente_contacto` a un esquema/servidor distinto.)*

## Paso 5 — Usuarios con mínimo privilegio (`infra/mysql/usuarios.sql`, en el primario)

```sql
CREATE USER 'pos_app'@'%' IDENTIFIED BY '<MYSQL_APP_PASSWORD>';
GRANT SELECT, INSERT, UPDATE ON pos_ventas.* TO 'pos_app'@'%';      -- sin DELETE ni DDL

CREATE USER 'exporter'@'%' IDENTIFIED BY '<MYSQL_EXPORTER_PASSWORD>' WITH MAX_USER_CONNECTIONS 3;
GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'exporter'@'%';
```

Como se crean después de la replicación, **también existen en la réplica** (compruébalo con
`SELECT user, host FROM mysql.user;` en PC3).

## Paso 6 — Generador de datos (`datagen/gen_mysql.py`)

Usa `datagen/common.py` de Persona 3 (mismos IDs en las 3 BD). Volumen objetivo:

| Tabla | Registros |
|---|---|
| empleados | 150 |
| cliente_identidad | 8,000 |
| cliente_contacto | 8,000 |
| turnos_caja | 1,500 |
| ventas | 15,000 |
| detalle_venta | ~45,000 |
| pagos | 15,000 |
| **Total** | **~92,650** |

```python
# datagen/gen_mysql.py
import os, pymysql
from faker import Faker
from common import (SEED, N_EMPLEADOS, N_CLIENTES, N_TURNOS, sucursal_de_empleado,
                    empleado_de_turno, generar_turnos, generar_ventas, rnd)

fake = Faker("es_MX"); Faker.seed(SEED)
conn = pymysql.connect(host=os.environ["PC1_IP"], user="root",
                       password=os.environ["MYSQL_ROOT_PASSWORD"], database="pos_ventas")
cur = conn.cursor()

def lote(sql, filas, n=2000):
    for i in range(0, len(filas), n):
        cur.executemany(sql, filas[i:i+n]); conn.commit()

r = rnd(1)
lote("INSERT INTO empleados VALUES (%s,%s,%s,%s,TRUE)",
     [(e, fake.name(), r.choice(["CAJERO"]*8 + ["SUPERVISOR", "GERENTE"]), sucursal_de_empleado(e))
      for e in range(1, N_EMPLEADOS + 1)])

ident, contacto = [], []
for c in range(1, N_CLIENTES + 1):
    ident.append((c, fake.first_name(), fake.last_name() + " " + fake.last_name(), fake.rfc(),
                  fake.date_between("-5y", "today"), r.choice(["BASICO"]*6 + ["PLATA"]*3 + ["ORO"]),
                  r.randint(0, 5000)))
    contacto.append((c, fake.email(), fake.phone_number()[:20], fake.street_address()[:150],
                     fake.city(), fake.postcode()))
lote("INSERT INTO cliente_identidad VALUES (%s,%s,%s,%s,%s,%s,%s)", ident)
lote("INSERT INTO cliente_contacto VALUES (%s,%s,%s,%s,%s,%s)", contacto)

lote("INSERT INTO turnos_caja VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
     [(t["turno_id"], t["empleado_id"], t["sucursal_id"], t["caja_num"], t["apertura"],
       t["cierre"], 1000, None) for t in generar_turnos()])

ventas, detalles, pagos = [], [], []
for v in generar_ventas():
    ventas.append((v["venta_id"], v["turno_id"], v["cliente_id"], v["sucursal_id"], v["fecha"],
                   v["subtotal"], v["descuento"], v["iva"], v["total"], "PAGADA", None))
    for it in v["items"]:
        detalles.append((v["venta_id"], it["producto_id"], it["cantidad"], it["precio_unitario"],
                         it["descuento"], it["importe"]))
    pagos.append((v["venta_id"], v["metodo_pago"], v["total"], v["referencia"], v["fecha"]))
lote("INSERT INTO ventas VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", ventas)
lote("INSERT INTO detalle_venta (venta_id,producto_id,cantidad,precio_unitario,descuento,importe) "
     "VALUES (%s,%s,%s,%s,%s,%s)", detalles)
lote("INSERT INTO pagos (venta_id,metodo,monto,referencia,fecha) VALUES (%s,%s,%s,%s,%s)", pagos)
print("MySQL listo")
```

Correr (desde la raíz del repo, con el venv de `datagen` activo y las variables cargadas):

```powershell
python datagen\gen_mysql.py
```

Verificación (debe dar lo mismo en primario y réplica):

```sql
SELECT 'empleados', COUNT(*) FROM empleados UNION ALL SELECT 'cliente_identidad', COUNT(*) FROM cliente_identidad
UNION ALL SELECT 'cliente_contacto', COUNT(*) FROM cliente_contacto UNION ALL SELECT 'turnos', COUNT(*) FROM turnos_caja
UNION ALL SELECT 'ventas', COUNT(*) FROM ventas UNION ALL SELECT 'detalle', COUNT(*) FROM detalle_venta
UNION ALL SELECT 'pagos', COUNT(*) FROM pagos;
```

## Paso 7 — Repositorio para la API (`api/app/db/mysql_repo.py`)

Debe cumplir **exactamente** las firmas del contrato (00, sección 6.2). La conexión prueba los hosts en orden
y solo acepta el que **no** es de solo lectura; así, si se promueve la réplica, la API la encuentra sola.

```python
import pymysql
from app.config import settings
from app.errores import BDNoDisponible

HOSTS = [settings.PC1_IP, settings.PC3_IP]
_primario = None

def _conectar():
    global _primario
    orden = ([_primario] if _primario else []) + [h for h in HOSTS if h != _primario]
    for host in orden:
        try:
            c = pymysql.connect(host=host, user="pos_app", password=settings.MYSQL_APP_PASSWORD,
                                database="pos_ventas", connect_timeout=2, read_timeout=5,
                                autocommit=False, cursorclass=pymysql.cursors.DictCursor)
            with c.cursor() as cur:
                cur.execute("SELECT @@global.super_read_only AS ro")
                if cur.fetchone()["ro"] == 0:
                    _primario = host
                    return c
            c.close()
        except pymysql.MySQLError:
            continue
    _primario = None
    raise BDNoDisponible("mysql")

def ping() -> bool:
    try:
        _conectar().close(); return True
    except BDNoDisponible:
        return False

def turno_abierto(turno_id):
    c = _conectar()
    try:
        with c.cursor() as cur:
            cur.execute("""SELECT t.turno_id, t.empleado_id, t.sucursal_id, e.nombre AS nombre_empleado
                           FROM turnos_caja t JOIN empleados e USING (empleado_id)
                           WHERE t.turno_id=%s AND t.cierre IS NULL""", (turno_id,))
            return cur.fetchone()
    finally:
        c.close()

def crear_venta(turno_id, sucursal_id, cliente_id, items, subtotal, descuento, iva, total):
    c = _conectar()
    try:
        with c.cursor() as cur:
            cur.execute("""INSERT INTO ventas (turno_id, cliente_id, sucursal_id, fecha, subtotal,
                           descuento, iva, total, estado) VALUES (%s,%s,%s,NOW(),%s,%s,%s,%s,'ABIERTA')""",
                        (turno_id, cliente_id, sucursal_id, subtotal, descuento, iva, total))
            venta_id = cur.lastrowid
            cur.executemany("""INSERT INTO detalle_venta (venta_id, producto_id, cantidad,
                               precio_unitario, descuento, importe) VALUES (%s,%s,%s,%s,%s,%s)""",
                            [(venta_id, i["producto_id"], i["cantidad"], i["precio_unitario"],
                              i["descuento"], i["importe"]) for i in items])
        c.commit()
        return venta_id
    except Exception:
        c.rollback(); raise
    finally:
        c.close()

# Implementa igual: abrir_turno, cerrar_turno (UPDATE cierre=NOW(), total_vendido=SUM de ventas PAGADAS),
# obtener_cliente (SELECT de cliente_identidad), registrar_pago_y_cerrar (INSERT pagos + UPDATE estado='PAGADA'
# en UNA transacción), cancelar_venta (UPDATE estado='CANCELADA', motivo), sumar_puntos.
```

Pruébalo solo, sin la API: `python -c "from app.db import mysql_repo; print(mysql_repo.ping())"` desde `api\`.

## Paso 8 — Failover de MySQL (lo van a probar en la evaluación)

Guarda esto en `infra/mysql/promover.sql`.

**Si cae el primario (PC1) → promover la réplica (PC3):**

```sql
STOP REPLICA;
RESET REPLICA ALL;
SET PERSIST super_read_only = OFF;
SET PERSIST read_only = OFF;
```

La API detecta sola el nuevo primario (porque `super_read_only = 0`).

**Cuando PC1 regresa → reincorporarlo como réplica de PC3** (GTID se encarga de la posición):

```sql
SET PERSIST super_read_only = ON;
CHANGE REPLICATION SOURCE TO SOURCE_HOST='192.168.1.103', SOURCE_PORT=3306, SOURCE_USER='repl',
  SOURCE_PASSWORD='<MYSQL_REPL_PASSWORD>', SOURCE_AUTO_POSITION=1, GET_SOURCE_PUBLIC_KEY=1;
START REPLICA;
SHOW REPLICA STATUS\G
```

⚠️ El PC1 viejo **no debe** recibir escrituras mientras está caído/aislado; si las recibió, hay
"GTIDs errantes" y hay que reconstruirlo desde un dump. Anótalo en la bitácora si les pasa.

*(Opcional, suma puntos: un script `promover_mysql.ps1` que lo haga con un comando.)*

---

## Paso 9 — Monitoreo: Prometheus + Grafana + exporters (PC1)

Todos los exporters de BD corren como contenedores en PC1 y apuntan por red a cada servidor.

### 9.1 `infra/pc1/docker-compose.yml` — sección de monitoreo

```yaml
  # ===== Monitoreo (Persona 1) =====
  prometheus:
    image: prom/prometheus:v2.53.0
    container_name: prometheus
    restart: unless-stopped
    command: ["--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.retention.time=15d"]
    volumes:
      - ../monitoring/prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - prometheus_data:/prometheus
    ports: ["9090:9090"]

  grafana:
    image: grafana/grafana:11.1.0
    container_name: grafana
    restart: unless-stopped
    environment:
      GF_SECURITY_ADMIN_PASSWORD: ${GRAFANA_ADMIN_PASSWORD}
    volumes:
      - grafana_data:/var/lib/grafana
      - ../monitoring/grafana/provisioning:/etc/grafana/provisioning:ro
    ports: ["3000:3000"]

  mysqld-exp-pc1:
    image: prom/mysqld-exporter:v0.17.2
    restart: unless-stopped
    command: ["--mysqld.address=${PC1_IP}:3306", "--mysqld.username=exporter"]
    environment: { MYSQLD_EXPORTER_PASSWORD: "${MYSQL_EXPORTER_PASSWORD}" }

  mysqld-exp-pc3:
    image: prom/mysqld-exporter:v0.17.2
    restart: unless-stopped
    command: ["--mysqld.address=${PC3_IP}:3306", "--mysqld.username=exporter"]
    environment: { MYSQLD_EXPORTER_PASSWORD: "${MYSQL_EXPORTER_PASSWORD}" }

  pg-exp-pc2:
    image: quay.io/prometheuscommunity/postgres-exporter:v0.15.0
    restart: unless-stopped
    environment:
      DATA_SOURCE_NAME: "postgresql://exporter:${PG_EXPORTER_PASSWORD}@${PC2_IP}:5432/postgres?sslmode=disable"

  pg-exp-pc3:
    image: quay.io/prometheuscommunity/postgres-exporter:v0.15.0
    restart: unless-stopped
    environment:
      DATA_SOURCE_NAME: "postgresql://exporter:${PG_EXPORTER_PASSWORD}@${PC3_IP}:5432/postgres?sslmode=disable"

  mongo-exp-pc1:
    image: percona/mongodb_exporter:0.40
    restart: unless-stopped
    command: ["--mongodb.uri=mongodb://exporter:${MONGO_EXPORTER_PASSWORD}@${PC1_IP}:27018/admin?directConnection=true",
              "--collect-all", "--compatible-mode"]
  mongo-exp-pc2:
    image: percona/mongodb_exporter:0.40
    restart: unless-stopped
    command: ["--mongodb.uri=mongodb://exporter:${MONGO_EXPORTER_PASSWORD}@${PC2_IP}:27018/admin?directConnection=true",
              "--collect-all", "--compatible-mode"]
  mongo-exp-pc3:
    image: percona/mongodb_exporter:0.40
    restart: unless-stopped
    command: ["--mongodb.uri=mongodb://exporter:${MONGO_EXPORTER_PASSWORD}@${PC3_IP}:27018/admin?directConnection=true",
              "--collect-all", "--compatible-mode"]
  mongos-exp:
    image: percona/mongodb_exporter:0.40
    restart: unless-stopped
    command: ["--mongodb.uri=mongodb://exporter:${MONGO_EXPORTER_PASSWORD}@${PC1_IP}:27017/admin",
              "--collect-all", "--compatible-mode"]

# en volumes: agrega prometheus_data: y grafana_data:
```

Los usuarios `exporter` de PostgreSQL y MongoDB los crean Persona 2 y Persona 3 (está en sus guías).

### 9.2 `infra/monitoring/prometheus.yml` (Prometheus no lee variables: pon las IP reales)

```yaml
global:
  scrape_interval: 5s
  evaluation_interval: 5s

scrape_configs:
  - job_name: prometheus
    static_configs: [{ targets: ["localhost:9090"] }]

  - job_name: mysql
    static_configs:
      - targets: ["mysqld-exp-pc1:9104"]
        labels: { nodo: "mysql-primario-pc1" }
      - targets: ["mysqld-exp-pc3:9104"]
        labels: { nodo: "mysql-replica-pc3" }

  - job_name: postgres
    static_configs:
      - targets: ["pg-exp-pc2:9187"]
        labels: { nodo: "pg-primario-pc2" }
      - targets: ["pg-exp-pc3:9187"]
        labels: { nodo: "pg-standby-pc3" }

  - job_name: mongodb
    static_configs:
      - targets: ["mongo-exp-pc1:9216"]
        labels: { nodo: "shardA-pc1" }
      - targets: ["mongo-exp-pc2:9216"]
        labels: { nodo: "shardA-pc2" }
      - targets: ["mongo-exp-pc3:9216"]
        labels: { nodo: "shardA-pc3" }
      - targets: ["mongos-exp:9216"]
        labels: { nodo: "mongos-pc1" }

  - job_name: hosts
    static_configs:
      - targets: ["192.168.1.101:9182"]
        labels: { nodo: "PC1" }
      - targets: ["192.168.1.102:9182"]
        labels: { nodo: "PC2" }
      - targets: ["192.168.1.103:9182"]
        labels: { nodo: "PC3" }

  - job_name: api
    static_configs:
      - targets: ["192.168.1.102:8000"]
        labels: { nodo: "api-pc2" }
      - targets: ["192.168.1.103:8000"]
        labels: { nodo: "api-pc3" }
```

### 9.3 Grafana: datasource automático

`infra/monitoring/grafana/provisioning/datasources/prometheus.yml`:

```yaml
apiVersion: 1
datasources:
  - name: Prometheus
    type: prometheus
    access: proxy
    url: http://prometheus:9090
    isDefault: true
```

### 9.4 `windows_exporter` en las 3 PCs

Descarga el `.msi` de la página oficial de releases de **prometheus-community/windows_exporter** en GitHub e
instálalo (queda como servicio de Windows en el puerto 9182). Verifica en el navegador:
`http://localhost:9182/metrics`.

### 9.5 Levantar y comprobar

```powershell
docker compose --env-file ..\.env up -d prometheus grafana mysqld-exp-pc1 mysqld-exp-pc3 pg-exp-pc2 pg-exp-pc3 mongo-exp-pc1 mongo-exp-pc2 mongo-exp-pc3 mongos-exp
```

- `http://192.168.1.101:9090/targets` → todos en **UP** (los que dependan de servicios aún no listos saldrán
  DOWN; es normal al principio).
- `http://192.168.1.101:3000` → usuario `admin`, contraseña de `.env`.

### 9.6 Tableros

1. **Importa** (Dashboards → New → Import, por ID de grafana.com): MySQL Overview `7362`, PostgreSQL `9628`,
   Windows Exporter `14694`. Para Mongo busca uno para el *Percona mongodb_exporter*.
2. **Crea un tablero propio "POS — Vista general"** (es lo que van a mostrar en la demo):

| Panel | Consulta PromQL |
|---|---|
| Ventas por segundo | `sum(rate(pos_ventas_total{resultado="ok"}[1m]))` |
| Ventas rechazadas / errores | `sum by (resultado) (rate(pos_ventas_total{resultado!="ok"}[1m]))` |
| Latencia p95 por BD | `histogram_quantile(0.95, sum by (le, db) (rate(pos_db_latencia_segundos_bucket[1m])))` |
| BD disponibles (stat) | `mysql_up`, `pg_up`, `mongodb_up` |
| Retraso réplica MySQL | `mysql_slave_status_seconds_behind_source` |
| Retraso standby PostgreSQL | `pg_replication_lag_seconds` |
| Estado miembros Mongo | `mongodb_mongod_replset_member_state` |
| Cola de reintentos | `pos_cola_reintentos` |
| CPU por PC | `100 - avg by (nodo) (rate(windows_cpu_time_seconds_total{mode="idle"}[1m])) * 100` |
| RAM usada por PC (%) | `windows_memory_physical_free_bytes` y `windows_memory_physical_total_bytes` |

> Los nombres exactos de algunas métricas cambian entre versiones de exporter: confírmalos en **Explore** antes
> de armar el panel. Las métricas `pos_*` las expone la API (Persona 2).

3. Exporta el tablero a JSON y súbelo a `infra/monitoring/grafana/dashboards/pos.json` (evidencia para el entregable).
4. *(Opcional, suma)* Una alerta en Grafana: "réplica con retraso > 10 s" o "BD caída".

---

## Tu checklist

- [ ] Primario y réplica MySQL arriba; `SHOW REPLICA STATUS` con Yes/Yes
- [ ] Esquema con 7 tablas y fragmentación vertical + vista `v_clientes`
- [ ] ≥50,000 registros, mismos conteos en primario y réplica
- [ ] Usuarios `pos_app` y `exporter` con mínimo privilegio
- [ ] `mysql_repo.py` cumple el contrato y tiene failover de conexión
- [ ] Promoción y reincorporación probadas al menos una vez (y anotadas en la bitácora)
- [ ] Prometheus con todos los targets UP, Grafana con el tablero "POS — Vista general"
- [ ] Documento: sección MySQL, sección Monitoreo, diagrama de red e inventario de equipos (IP/puertos/versiones)
