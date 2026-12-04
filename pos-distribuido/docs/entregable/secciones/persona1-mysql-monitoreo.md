# MySQL: fragmentación vertical y replicación

## 1. Papel de MySQL en el sistema

MySQL guarda la operación de caja del punto de venta en la base `pos_ventas`: empleados, clientes, turnos de
caja, ventas, renglones de venta y pagos. Se eligió MySQL para esta parte porque son transacciones ACID
cortas y muy frecuentes (una venta = 1 inserción en `ventas`, N en `detalle_venta` y 1 en `pagos`), y porque
su replicación basada en GTID es sencilla de operar y de recuperar.

## 2. Modelo de datos

| Tabla | Llave | Relación | Registros cargados |
|---|---|---|---:|
| empleados | empleado_id | — | 150 |
| cliente_identidad | cliente_id | fragmento 1 de CLIENTE | 8,000 |
| cliente_contacto | cliente_id | fragmento 2 de CLIENTE (FK a identidad) | 8,000 |
| turnos_caja | turno_id | FK empleados | 1,500 |
| ventas | venta_id | FK turnos_caja, FK cliente_identidad | 15,000 |
| detalle_venta | detalle_id | FK ventas | 45,063 |
| pagos | pago_id | FK ventas | 15,000 |
| **Total** | | | **92,713** |

`sucursal_id` y `producto_id` son referencias lógicas a PostgreSQL y MongoDB: las bases no se conectan entre
sí, y la API mantiene la consistencia.

## 3. Fragmentación vertical

La entidad **CLIENTE** se dividió por columnas en dos fragmentos con la misma clave primaria `cliente_id`:

| Fragmento | Columnas | Uso |
|---|---|---|
| `cliente_identidad` | nombre, apellidos, rfc, fecha_registro, nivel, puntos | Se lee y actualiza en **cada venta** (puntos y nivel). |
| `cliente_contacto` | email, teléfono, calle, ciudad, cp | Se usa rara vez (factura, marketing). Son datos personales sensibles. |

**Justificación.** El fragmento caliente es más pequeño y cabe completo en el buffer pool, así que las
consultas de caja no leen columnas que no necesitan. El fragmento frío concentra los datos personales, lo que
permite darle permisos distintos sin tocar la operación de caja.

**Reconstrucción.** La vista `v_clientes` une los fragmentos con `JOIN ... USING (cliente_id)`. Como ambos
fragmentos tienen exactamente las mismas claves (8,000 y 8,000), la vista devuelve los 8,000 clientes
completos: la fragmentación no pierde información. La API respeta la división: `obtener_cliente()` lee solo
`cliente_identidad` y `obtener_contacto()` lee el otro fragmento solo cuando hace falta.

## 4. Replicación

| | PC1 | PC3 |
|---|---|---|
| Contenedor | `mysql-primary` | `mysql-replica` |
| Rol inicial | Primario (lectura/escritura) | Réplica (`super_read_only = ON`) |
| server_id | 1 | 2 |
| Puerto | 3306 | 3306 |

- **Tipo:** asíncrona primario → réplica, basada en **GTID** (`gtid_mode = ON`, `SOURCE_AUTO_POSITION = 1`).
  Con GTID cada transacción tiene un identificador global, así que la réplica sabe sola desde dónde continuar
  después de un corte, sin anotar archivos ni posiciones de binlog.
- **Usuario de replicación:** `repl`, solo con `REPLICATION SLAVE`.
- **Reconexión:** `SOURCE_CONNECT_RETRY = 10` y `SOURCE_RETRY_COUNT = 8640` (la réplica reintenta cada 10 s
  hasta por un día si pierde la red).
- **Orden de instalación:** la replicación se activa **antes** de crear el esquema, para que todo (tablas,
  usuarios y datos) llegue a la réplica por el mismo canal.

**Limitación (asíncrona):** si el primario se cae, las transacciones confirmadas que aún no llegaban a la
réplica se pueden perder. En red local el retraso medido fue de 0 s.

## 5. Recuperación ante fallas

1. **Detección:** Grafana muestra `mysql_up = 0` en PC1 y los hilos de replicación de PC3 dejan de conectar.
2. **Promoción** (`promover-replica.ps1` en PC3): `STOP REPLICA`, `RESET REPLICA ALL` y
   `super_read_only = OFF`.
3. **Reconexión de la API:** `mysql_repo.py` prueba los nodos en orden y solo acepta el que tiene
   `super_read_only = 0`. Ante errores de conexión (2003, 2006, 2013) o de solo lectura (1290) olvida el
   primario anterior y busca otro. No hay que reiniciar la API.
4. **Reincorporación** (`reincorporar-como-replica.ps1` en PC1): antes de conectarse compara GTID con
   `GTID_SUBSET`. Si el nodo viejo tiene transacciones que el nuevo primario no tiene, se detiene, porque
   reincorporarlo corrompería la réplica.

**Prueba realizada (ensayo en una PC):** con 92,713 registros replicados se detuvo el primario. El
repositorio de la API respondió `BDNoDisponible` mientras solo quedaba la réplica de solo lectura. Tras la
promoción, el flujo completo de caja (abrir turno, venta, pago, puntos, cancelación, cierre) se ejecutó en el
nodo de PC3 sin reiniciar nada. Al levantar el primario viejo se reincorporó como réplica sin GTID errantes y
recibió las ventas hechas durante la falla (15,000 → 15,004 ventas en ambos nodos).

## 6. Seguridad

| Usuario | Permisos | Uso |
|---|---|---|
| `root` | Todos | Solo administración desde la misma PC (`docker exec`) |
| `repl` | `REPLICATION SLAVE` | Canal de replicación |
| `pos_app` | `SELECT, INSERT, UPDATE` en `pos_ventas` | API (sin `DELETE` ni DDL) |
| `exporter` | `PROCESS, REPLICATION CLIENT, SELECT`, máx. 3 conexiones | mysqld_exporter |

Las contraseñas viven en `infra/.env`, que no se sube al repositorio. MySQL 8.4 usa `caching_sha2_password`.
Con Docker Desktop el contenedor no ve la IP real del cliente, así que los usuarios se crean con host `'%'` y
el control de red lo hace el firewall de Windows, abierto solo a la subred del laboratorio.

---

# Monitoreo: Prometheus y Grafana

## 1. Arquitectura

Todo el monitoreo corre en **PC1**. Prometheus consulta cada 5 s a los exporters (modelo *pull*):

| Job | Exporter | Qué mide |
|---|---|---|
| mysql | `mysqld_exporter` v0.17.2 ×2 (PC1, PC3) | Disponibilidad, rol, hilos y retraso de replicación, consultas, conexiones |
| postgres | `postgres_exporter` ×2 (PC2, PC3) | Disponibilidad, retraso del standby, conexiones |
| mongodb | `mongodb_exporter` ×4 (3 miembros de shardA + mongos) | Estado del replica set, operaciones |
| hosts | `windows_exporter` en cada PC | CPU, RAM, disco y red |
| api | `/metrics` de la API (PC2, PC3) | Ventas por resultado, latencia por base, cola de reintentos |

Los exporters de bases corren como contenedores en PC1 y se conectan por red a cada servidor. La
configuración de Prometheus se genera desde una plantilla con las IP de `infra/.env`, y se validó con
`promtool check config`.

## 2. Tablero "POS - Vista general"

Se carga automáticamente (provisioning) en Grafana, con 5 secciones:

1. **Estado general:** bases arriba o caídas, targets alcanzables, ventas por segundo, rechazos, cola de
   reintentos y latencia p95.
2. **MySQL:** rol de cada nodo (PRIMARIO/RÉPLICA), hilos de replicación, retraso de la réplica, consultas,
   escrituras y conexiones.
3. **API:** ventas por resultado y latencia p95 por base de datos.
4. **PostgreSQL y MongoDB:** retraso del standby, conexiones y operaciones.
5. **Computadoras:** CPU y RAM de cada PC.

## 3. Hallazgo durante la implementación

Con MySQL 8.4, `mysqld_exporter` v0.16.0 no producía métricas de replicación, porque MySQL 8.4 eliminó
`SHOW SLAVE STATUS`. Se cambió a v0.17.2, que usa `SHOW REPLICA STATUS` y publica
`mysql_slave_status_replica_io_running`, `mysql_slave_status_replica_sql_running` y
`mysql_slave_status_seconds_behind_source`.
