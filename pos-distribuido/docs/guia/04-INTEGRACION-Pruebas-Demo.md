# Integración, pruebas de falla, demo y entregable (los 3 juntos)

---

## 1. Cómo se une todo (hitos)

Cada hito se hace **con las 3 PCs juntas en la misma mesa**. No avancen al siguiente sin cerrar el anterior.

| # | Hito | Quién | Prueba de que está listo |
|---|---|---|---|
| H1 | Red y firewall | Todos | `Test-NetConnection` de cada PC a cada puerto de las otras |
| H2 | Cada BD sola en su PC con esquema | Cada uno | Conteo de tablas/colecciones |
| H3 | Replicación entre PCs | P1, P2, P3 | `SHOW REPLICA STATUS`, `pg_stat_replication`, `rs.status()` |
| H4 | Datos ≥50k cargados | Cada uno | Mismos conteos en primario y réplica |
| H5 | API con repos reales | P2 + los 3 repos | `GET /health` → todo `true`; una venta manual completa |
| H6 | Simulador | P3 | Escenario "cientos" sin errores 5xx |
| H7 | Monitoreo | P1 | Grafana mostrando la corrida del simulador |
| H8 | Pruebas de falla | Todos | Tabla de la sección 3 completa con evidencias |
| H9 | Documento y ensayo | Todos | Dos ensayos completos de la demo |

**Para integrar código:** cada quien hace PR de su rama a `main`; otra persona lo revisa y lo aprueba. Antes del
día de integración, todos hacen `git pull` en `main`.

## 2. Orden de arranque (día de integración y día de la demo)

```
1. PC2: pg-primary                        → 2. PC3: pg-standby
3. PC1: mysql-primary                     → 4. PC3: mysql-replica
5. PC1, PC2, PC3: mongo-cfg, mongo-shard-a (y shard-b)
6. PC1, PC2: mongos
7. PC2 y PC3: API (uvicorn)
8. PC1: prometheus, grafana, exporters
9. Simulador
```

Como todos tienen `restart: unless-stopped`, después de la primera vez basta con
`docker compose --env-file ..\.env up -d` en cada PC (la replicación se reanuda sola).

### Prueba de humo (en PowerShell, desde cualquier PC)

```powershell
Invoke-RestMethod http://192.168.1.102:8000/health
```

```powershell
$t = Invoke-RestMethod -Method Post -Uri http://192.168.1.102:8000/turnos -ContentType "application/json" -Body '{"empleado_id":1,"sucursal_id":1,"caja_num":1}'
```

```powershell
$venta = @{ turno_id = $t.turno_id; sucursal_id = 1; cliente_id = 10; metodo_pago = "TARJETA"; items = @(@{ producto_id = 5; cantidad = 2 }, @{ producto_id = 77; cantidad = 1 }) } | ConvertTo-Json -Depth 4
```

```powershell
Invoke-RestMethod -Method Post -Uri http://192.168.1.102:8000/ventas -ContentType "application/json" -Body $venta
```

Y verifiquen la misma venta en **las 3 BD y en sus réplicas**:

```sql
-- MySQL (PC1 y PC3)
SELECT * FROM pos_ventas.ventas ORDER BY venta_id DESC LIMIT 1;
-- PostgreSQL (PC2 y PC3)
SELECT * FROM movimientos_inventario WHERE venta_id = <id>;
```

```javascript
// Mongo (mongos)
db.getSiblingDB("pos_docs").tickets.findOne({ _id: <id> })
db.getSiblingDB("pos_docs").eventos.find({ venta_id: <id> })
```

## 3. Pruebas de falla (el profesor hará algo parecido; ensáyenlas TODAS)

Para cada una: corran el simulador en escenario "cientos" **mientras** provocan la falla, tomen captura de
Grafana y anoten en la bitácora qué pasó.

| # | Falla | Cómo provocarla | Qué debe pasar | Cómo se recupera |
|---|---|---|---|---|
| F1 | Cae MySQL primario | PC1: `docker stop mysql-primary` | Ventas devuelven 503; `mysql_up` en 0 | Promover PC3 (guía 01, Paso 8). La API lo encuentra sola. Luego reincorporar PC1 como réplica |
| F2 | Cae PostgreSQL primario | PC2: `docker stop pg-primary` | Ventas canceladas con motivo `INVENTARIO_NO_DISPONIBLE` | `pg_promote()` en PC3; la API se reconecta sola (`target_session_attrs`) |
| F3 | Cae el PRIMARY de `shardA` | En el PC que sea primario: `docker stop mongo-shard-a` | Elección automática en ~10 s; las ventas siguen (cola de reintentos absorbe el hueco) | `docker start mongo-shard-a`; vuelve como SECONDARY y se pone al día |
| F4 | Cae un `mongos` | PC1: `docker stop mongos` | El driver usa el de PC2; sin errores | `docker start mongos` |
| F5 | Cae un config server | Cualquiera: `docker stop mongo-cfg` | Nada visible (quedan 2 de 3) | `docker start mongo-cfg` |
| F6 | Mongo sin mayoría | Detener `mongo-shard-a` en 2 PCs | Ventas siguen en MySQL/PG; tickets y eventos van a la cola (`pos_cola_reintentos` sube) | Levantar los nodos; la cola baja a 0 sola |
| F7 | Se desconecta PC3 de la red | Quitar el WiFi/cable de PC3 | Primarios siguen; Grafana muestra el retraso de las réplicas | Reconectar: réplicas se ponen al día solas (slot de PG, GTID de MySQL) |
| F8 | Se apaga PC2 completo | Apagar PC2 | Cae la API principal y el PG primario; el simulador cambia a la API de PC3 | Promover PG en PC3; Mongo sigue con mayoría |
| F9 | Se apaga PC1 completo | Apagar PC1 | Cae MySQL primario y el monitoreo | Promover MySQL en PC3; levantar PC1 y reincorporar |
| F10 | Carga alta | Escenario "estrés" | Latencia p95 sube pero sin pérdida de datos | Mostrar en Grafana CPU/latencias y explicar el cuello de botella |

**Después de cada prueba** comprueben la consistencia: el número de ventas `PAGADA` en MySQL debe coincidir con
el de tickets en Mongo (una vez vacía la cola), y no debe haber existencias negativas en PostgreSQL.

## 4. Seguridad (resumen para el documento)

- Usuarios distintos por función y con **mínimo privilegio** en las 3 BD (`pos_app`, `repl`/`replicator`, `exporter`).
- Contraseñas solo en `infra/.env` (fuera de Git); `.env.example` sin secretos.
- MongoDB con **keyFile** (autenticación interna) y autorización por roles.
- PostgreSQL con **SCRAM-SHA-256**; MySQL 8.4 con `caching_sha2_password`.
- Firewall de Windows limitado a la subred `192.168.1.0/24` y solo a los puertos necesarios.
- La API valida todas las entradas (Pydantic) y las BD **nunca** se exponen al cliente final.
- *(Mejoras opcionales que suman: TLS en MySQL/PostgreSQL/Mongo, HTTPS en la API.)*

## 5. Guion de la demo (~20 min)

1. **(2 min) Problema y arquitectura**: diagrama de red; qué corre en cada PC y por qué cada gestor.
2. **(3 min) Datos**: conteos ≥50k en las 3 BD; `v_clientes` (fragmentación vertical); `EXPLAIN` con *pruning*
   (horizontal); `sh.status()` y `getShardDistribution()` (sharding).
3. **(2 min) Replicación**: insertar en el primario → aparece en la réplica (en MySQL, PostgreSQL y Mongo).
4. **(4 min) Proceso de negocio**: una venta desde Swagger y su recorrido por las 3 BD (eventos en Mongo).
5. **(4 min) Simulador + Grafana**: escenario "miles" con el tablero "POS — Vista general" en pantalla.
6. **(5 min) Fallas en vivo**: F3 (elección de Mongo), F2 (promover PostgreSQL) y F1 (promover MySQL), con el
   simulador corriendo.

## 6. Defensa individual: cómo prepararse

Semana 4: hagan **una sesión de intercambio** de 1 h por persona donde cada quien explica su parte a los otros dos
y les hace levantar/promover su BD. Preguntas probables:

- ¿Qué diferencia hay entre fragmentación vertical y horizontal? ¿Por qué eligieron esos criterios?
- ¿La replicación de MySQL es síncrona o asíncrona? ¿Qué se puede perder si cae el primario?
- ¿Para qué sirve el *replication slot* en PostgreSQL?
- ¿Qué es la clave de shard y por qué *hashed*? ¿Qué hace `mongos`? ¿Qué guardan los config servers?
- ¿Qué pasa si caen 2 de 3 miembros de un replica set? (Pierde la mayoría → no hay PRIMARY → solo lecturas.)
- ¿Cómo mantienen la consistencia entre 3 BD sin transacción distribuida? (Saga + compensación + reintentos idempotentes.)
- ¿Qué métricas recoge Prometheus y cómo llegan? (*pull* a los exporters cada 5 s.)

## 7. Entregable digital (`docs/entregable/`)

```
docs/entregable/
├── Documento_Final.pdf          # lo consolida Persona 1
├── diagramas/red.drawio(.png)   # diagrama de red y distribución de servicios
├── inventario.md                # tabla de equipos
├── instalacion/                 # paso a paso por servicio (pueden partir de estas guías)
├── configs/                     # copia de infra/ sin secretos
├── pruebas/                     # salidas del simulador + capturas de Grafana + fallas
└── bitacora.md
```

**Inventario** (llenarlo con datos reales: `docker version`, `SELECT VERSION();`, `db.version()`):

| Equipo | Persona | SO / RAM | IP | Servicio | Puerto | Versión |
|---|---|---|---|---|---|---|
| PC1 | | | 192.168.1.101 | MySQL primario | 3306 | 8.4.x |
| PC1 | | | 192.168.1.101 | mongo cfg / shardA / mongos | 27019 / 27018 / 27017 | 7.0.x |
| PC1 | | | 192.168.1.101 | Prometheus / Grafana | 9090 / 3000 | 2.53 / 11.1 |
| PC2 | | | 192.168.1.102 | PostgreSQL primario | 5432 | 16.x |
| ... | | | | | | |

**Bitácora** (una fila por problema; llénenla *mientras* trabajan, no al final):

| Fecha | Quién | Servicio | Problema / síntoma | Causa | Solución |
|---|---|---|---|---|---|
| 2026-11-20 | P1 | MySQL réplica | `Replica_IO_Running: Connecting` | Firewall bloqueaba 3306 | Regla `POS-Distribuido` |
