# Sección PostgreSQL (Persona 2)

## 1. Rol de PostgreSQL en el sistema

PostgreSQL 16 (base `pos_inventario`) guarda lo que tiene que ver con **existencias y abasto**:
sucursales, proveedores, productos (precio y costo de respaldo), inventario por sucursal, movimientos de
inventario y órdenes de compra.

Por qué PostgreSQL para esta parte:

- **Particionamiento declarativo nativo** (`PARTITION BY LIST`): la fragmentación horizontal por sucursal la
  resuelve el motor, sin lógica en la aplicación.
- **`CHECK (existencia >= 0)`**: la propia base impide vender lo que no hay, aunque la API tuviera un error.
- **Bloqueo por fila** en `UPDATE` y `SELECT ... FOR UPDATE`: dos cajas que venden el mismo producto a la
  vez se forman en fila y nunca dejan la existencia negativa.
- **Streaming Replication** física con *replication slots*: el standby es una copia exacta, byte por byte,
  del primario.

## 2. Tablas (7) y volumen

| Tabla | Registros | Contenido | Fragmentada |
|---|---|---|---|
| `sucursales` | 5 | Catálogo de las 5 tiendas | No |
| `proveedores` | 100 | Proveedor, RFC, días de entrega | No |
| `productos` | 2,000 | SKU, nombre, precio, costo, proveedor | No |
| `inventario` | 10,000 | Existencia y stock mínimo por (sucursal, producto) | **Sí, por sucursal** |
| `movimientos_inventario` | 51,063 | Entradas/salidas: `VENTA`, `DEVOLUCION`, `COMPRA`, `AJUSTE` | **Sí, por sucursal** |
| `compras_proveedor` | 2,000 | Orden de compra (proveedor, sucursal, estado, total) | No |
| `detalle_compra` | 6,000 | Renglones de cada compra | No |
| **Total** | **71,168** | | |

Los conteos se verificaron cargando una instancia local de PostgreSQL 16
([`pruebas/postgres-generador-local.md`](pruebas/postgres-generador-local.md)). *(Falta pegar aquí la salida
del generador contra el primario de PC2 y el `count(*)` del standby de PC3, que deben coincidir.)*

Relaciones: `productos → proveedores`, `inventario → sucursales, productos`,
`movimientos_inventario → inventario`, `compras_proveedor → proveedores, sucursales`,
`detalle_compra → compras_proveedor, productos`. `movimientos_inventario.venta_id` es una referencia
**lógica** a `ventas` de MySQL (no puede ser llave foránea porque está en otro gestor).

Los ids coinciden con MySQL y MongoDB porque el generador usa `datagen/common.py` con `SEED = 2026`. El
movimiento `VENTA` de la venta 1234 corresponde a la venta 1234 de MySQL y al ticket `_id: 1234` de Mongo.

## 3. Fragmentación horizontal

**Criterio: `sucursal_id`.** Cada sucursal opera casi siempre con *su* inventario: una caja de la sucursal 3
solo descuenta existencias de la sucursal 3. Por eso conviene que cada sucursal tenga su propio fragmento:

- Toda consulta con `WHERE sucursal_id = X` lee **un solo fragmento** (*partition pruning*).
- Los índices de cada fragmento son 5 veces más chicos.
- Las ventas concurrentes de sucursales distintas no compiten por las mismas páginas.
- Una sucursal nueva se agrega con `CREATE TABLE inventario_s6 PARTITION OF inventario FOR VALUES IN (6)`.
  Mientras no exista, sus filas caen en la partición `DEFAULT` (`inventario_otras`), así que nada falla.

```sql
CREATE TABLE inventario (
  sucursal_id   INT NOT NULL REFERENCES sucursales,
  producto_id   INT NOT NULL REFERENCES productos,
  existencia    INT NOT NULL CHECK (existencia >= 0),
  stock_minimo  INT NOT NULL DEFAULT 20,
  actualizado   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (sucursal_id, producto_id)       -- la PK debe incluir la columna de partición
) PARTITION BY LIST (sucursal_id);

CREATE TABLE inventario_s1    PARTITION OF inventario FOR VALUES IN (1);
-- ... s2..s5
CREATE TABLE inventario_otras PARTITION OF inventario DEFAULT;
```

`movimientos_inventario` se fragmenta igual (`movimientos_s1..s5` y `movimientos_otras`).

**Demostración** (en el primario o en el standby):

```sql
EXPLAIN SELECT * FROM inventario WHERE sucursal_id = 3 AND producto_id = 10;
-- Solo aparece inventario_s3: los otros 5 fragmentos ni se leen.

SELECT tableoid::regclass AS fragmento, count(*) FROM inventario GROUP BY 1 ORDER BY 1;
-- inventario_s1..s5 con 2,000 filas cada uno
```

*(Pegar aquí la salida real del `EXPLAIN` y del conteo por fragmento.)*

## 4. Streaming Replication (PC2 → PC3)

| | PC2 | PC3 |
|---|---|---|
| Contenedor | `pg-primary` | `pg-standby` |
| Papel | Primario (lectura y escritura) | Hot standby (solo lectura) |
| Puerto | 5432 | 5432 |

Configuración del primario (`infra/pc2/docker-compose.yml`): `wal_level=replica`, `max_wal_senders=10`,
`max_replication_slots=10`, `wal_keep_size=512MB` y `max_slot_wal_keep_size=4GB`.

- **Slot de replicación `standby_pc3`** (lo crea `initdb/01-roles.sh`): el primario guarda el WAL que el
  standby aún no ha recibido. Si PC3 se desconecta un rato, al volver se pone al día sola.
- **Tope de 4 GB** (`max_slot_wal_keep_size`): si PC3 desaparece días, el slot no llena el disco de PC2.
- **Arranque del standby** (`infra/postgres/standby-entrypoint.sh`): si el volumen está vacío, clona el
  primario con `pg_basebackup -Xs -R -S standby_pc3`. La opción `-R` escribe `standby.signal` y
  `primary_conninfo`. En los arranques siguientes solo inicia `postgres`.
- Por defecto la replicación es **asíncrona**: si el primario cae, se pueden perder las últimas
  transacciones confirmadas que aún no llegaban al standby, normalmente milisegundos. Se eligió así porque
  con replicación síncrona una caída de PC3 congelaría las ventas.

**Verificación:**

```sql
-- En PC2 (primario)
SELECT application_name, client_addr, state, sync_state, replay_lag FROM pg_stat_replication;
-- Debe salir standby_pc3 en estado 'streaming'

-- En PC3 (standby)
SELECT pg_is_in_recovery();   -- t
```

*(Pegar aquí la salida real de ambos comandos.)*

## 5. Failover y reincorporación

**Si cae el primario (PC2), se promueve el standby (PC3):**

```powershell
docker exec pg-standby psql -U postgres -c "SELECT pg_promote();"
docker exec pg-standby psql -U postgres -c "SELECT pg_is_in_recovery();"   # f
```

La API **no se reinicia**. Su cadena de conexión lista los dos hosts (`host=PC2,PC3`) con
`target_session_attrs=read-write`, y libpq prueba en orden y se queda con el que acepte escrituras. El
endpoint `GET /estado` muestra en `postgres_servidor` a qué IP está conectada en ese momento.

**Reincorporar PC2 como standby de PC3:**

1. En PC3: `SELECT pg_create_physical_replication_slot('standby_pc2');`
2. En PC2, como el contenido viejo divergió:

```powershell
docker compose --env-file ..\.env rm -sf pg-primary
docker volume rm pc2_pg_primary_data
docker compose --env-file ..\.env --profile rejoin up -d pg-standby-pc2
```

El servicio `pg-standby-pc2` usa el mismo `standby-entrypoint.sh` con `PRIMARY_HOST=PC3` y el slot
`standby_pc2`.

## 6. Seguridad

| Rol | Permisos | Uso |
|---|---|---|
| `postgres` | Superusuario | Solo administración y el generador de datos |
| `replicator` | `REPLICATION LOGIN` | Solo el standby, para el streaming |
| `pos_app` | `SELECT, INSERT, UPDATE` (sin `DELETE` ni DDL) | La API |
| `exporter` | `pg_monitor` | `postgres_exporter` de Prometheus (PC1) |

- Autenticación **SCRAM-SHA-256** para todas las conexiones remotas (`pg_hba.conf`).
- Contraseñas solo en `infra/.env`, que no se sube a Git.
- Como Docker Desktop oculta la IP real del cliente, `pg_hba.conf` acepta `0.0.0.0/0` con contraseña. El
  filtrado por red lo hace el firewall de Windows, restringido a la subred del laboratorio.

## 7. Generación de datos

```powershell
python datagen\gen_postgres.py --simular      # solo cuenta, no se conecta
python datagen\gen_postgres.py                # carga en PC2_IP:5432 (primario)
python datagen\gen_postgres.py --limpiar      # vacía y vuelve a cargar
```

- Se niega a correr contra un standby (`pg_is_in_recovery()`) o contra una base que ya tiene datos, a menos
  que se use `--limpiar`.
- Usa `COPY` en lugar de `INSERT` fila por fila. PostgreSQL manda cada fila a su partición según
  `sucursal_id`.
- Inserta `compra_id` explícitos y luego ajusta la secuencia con `setval`. Sin ese ajuste, la primera compra
  automática de la API chocaría con la llave primaria.
- Al final ejecuta `ANALYZE` e imprime los conteos reales y las filas por fragmento.
