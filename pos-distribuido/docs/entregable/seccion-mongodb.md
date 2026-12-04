# Sección MongoDB (Persona 3)

## 1. Rol de MongoDB en el sistema

MongoDB (base `pos_docs`) guarda la información **documental** del punto de venta: el catálogo con
atributos que cambian según la categoría, los tickets completos, la bitácora de eventos, las reseñas,
las promociones y las alertas de inventario.

Por qué MongoDB y no una base relacional:

- **Esquema flexible**: un producto de Electrónica lleva `voltaje` y `garantia_meses`, uno de Ropa lleva
  `talla` y `color`, y uno de Farmacia `requiere_receta`. En SQL eso pediría muchas columnas nulas o un
  modelo EAV; en Mongo cada documento trae solo lo que necesita (subdocumento `atributos`).
- **El ticket se lee en una sola operación**: el encabezado, el cajero, el cliente y los renglones viven en
  un mismo documento, sin JOIN.
- **Volumen alto de escrituras**: cada venta genera 1 ticket y al menos 3 eventos. Son las colecciones que
  más crecen, y se reparten con **sharding**.

## 2. Colecciones (6) y volumen

| Colección | Documentos | Contenido | Ejemplo de campos |
|---|---|---|---|
| `catalogo_productos` | 2,000 | Producto con atributos variables | `_id`(=producto_id), `sku`, `nombre`, `categoria`, `marca`, `precio_lista`, `atributos{}`, `tags[]`, `activo` |
| `promociones` | 100 | % de descuento por producto y sucursal | `producto_ids[]`, `sucursales[]`, `valor`, `inicio`, `fin` |
| `tickets` | 15,000 | Venta completa (copia documental) | `_id`(=venta_id), `sucursal_id`, `turno_id`, `cliente_id`, `items[]`, `subtotal`, `iva`, `total`, `metodo_pago` |
| `eventos` | 48,000 | Bitácora de lo que pasa en el proceso | `tipo`, `venta_id`/`turno_id`, `sucursal_id`, `fecha` |
| `resenas` | 5,000 | Calificación del cliente a un producto | `venta_id`, `producto_id`, `cliente_id`, `calificacion`, `comentario` |
| `alertas_inventario` | 1,000 | Producto bajo su stock mínimo | `sucursal_id`, `producto_id`, `existencia`, `stock_minimo`, `atendida` |
| **Total** | **71,100** | | |

Los IDs coinciden con MySQL y PostgreSQL porque los tres generadores usan `datagen/common.py` con la misma
semilla (`SEED = 2026`): la venta 1234 de MySQL es el ticket `_id: 1234` de Mongo.

Ejemplo de ticket:

```json
{ "_id": 15023, "sucursal_id": 3, "turno_id": 1502, "cajero": "Ana López",
  "cliente": {"cliente_id": 77, "nombre": "Luis", "nivel": "ORO", "puntos": 340},
  "items": [{"producto_id": 10, "nombre": "Ferretería artículo 10", "cantidad": 2,
             "precio_unitario": 120.5, "descuento": 24.1, "importe": 216.9}],
  "subtotal": 241.0, "descuento": 24.1, "iva": 34.7, "total": 251.6,
  "metodo_pago": "TARJETA", "fecha": "2026-12-05T18:22:10Z" }
```

## 3. Arquitectura del clúster

| Componente | PC1 | PC2 | PC3 | Puerto |
|---|---|---|---|---|
| Config servers `cfgRS` (replica set) | ✔ | ✔ | ✔ | 27019 |
| Shard `shardA` (replica set, PRIMARY preferido en PC1) | ✔ | ✔ | ✔ | 27018 |
| Shard `shardB` (opcional) | ✔ | ✔ | ✔ | 27020 |
| Router `mongos` | ✔ | ✔ | — | 27017 |

- **Replica set de 3 miembros en 3 PCs** (`shardA`): una escritura con `w: "majority"` se confirma cuando
  2 de 3 miembros la tienen. Si cae una PC no se pierde nada y, si cae el PRIMARY, los otros dos eligen uno
  nuevo en unos ~10 s.
- **Config servers** (`cfgRS`): guardan los metadatos del clúster (qué shards hay, qué colecciones están
  shardeadas, en qué shard vive cada *chunk*). También son un replica set de 3 miembros.
- **mongos**: router sin estado. La aplicación se conecta a él como si fuera un solo servidor; mongos consulta
  a los config servers y manda cada operación al shard correcto. Hay **dos** (PC1 y PC2) y el driver de la API
  conoce ambos (`mongodb://...@PC1:27017,PC2:27017/...`): si uno cae, usa el otro.

## 4. Sharding

| Colección | ¿Shardeada? | Clave | Por qué |
|---|---|---|---|
| `tickets` | Sí | `{ _id: "hashed" }` | 1 documento por venta; crece sin límite |
| `eventos` | Sí | `{ _id: "hashed" }` | 3+ documentos por venta; la colección más grande |
| `catalogo_productos`, `promociones`, `resenas`, `alertas_inventario` | No | — | Pequeñas o de lectura; se quedan en el *primary shard* |

**¿Por qué clave *hashed*?** `venta_id` es creciente: con una clave por rango, todas las inserciones nuevas
caerían en el último *chunk* (un solo shard "caliente"). Con *hashed*, MongoDB aplica un hash al `_id` y las
inserciones se reparten de forma uniforme entre los shards. La contra es que las consultas por rango de
`_id` tienen que ir a todos los shards, pero el sistema siempre lee tickets por `_id` exacto (que sí va a un
solo shard) o por `sucursal_id + fecha` (índice secundario).

Con un solo shard el sharding existe pero no reparte; con `shardB` se puede mostrar la distribución real:

```javascript
db.getSiblingDB("pos_docs").tickets.getShardDistribution()
```

## 5. Índices

| Colección | Índice | Uso |
|---|---|---|
| `catalogo_productos` | texto sobre `nombre`, `descripcion`, `marca` (idioma español) | `GET /productos?q=...` |
| `catalogo_productos` | `{categoria: 1}` | filtros por categoría |
| `promociones` | `{producto_ids: 1, inicio: 1, fin: 1}` | promociones vigentes en cada venta |
| `tickets` | `{sucursal_id: 1, fecha: -1}` | reportes por sucursal |
| `eventos` | `{venta_id: 1}`, `{tipo: 1, fecha: -1}` | rastrear una venta / contar por tipo |
| `resenas` | `{producto_id: 1}` | reseñas por producto |
| `alertas_inventario` | `{sucursal_id: 1, atendida: 1}` | alertas pendientes por sucursal |

## 6. Seguridad

- **keyFile**: los miembros del clúster se autentican entre sí con un archivo de clave compartido
  (756 bytes aleatorios en base64), idéntico en las 3 PCs. No está en el repositorio (`.gitignore`); se
  copió por USB. Al activar `--keyFile` también se activa la **autorización**: nadie entra sin usuario.
- **Usuarios con mínimo privilegio**:

| Usuario | Dónde | Rol | Quién lo usa |
|---|---|---|---|
| `admin` | clúster (mongos) | `root` | administración / generador de datos |
| `pos_app` | clúster (mongos) | `readWrite` solo en `pos_docs` | la API |
| `exporter` | clúster y shard | `clusterMonitor` + `read` en `local` | Prometheus (mongodb_exporter) |
| `shardAdmin` | local del shard | `root` | administración directa del shard |

- Las contraseñas viven en `infra/.env` (fuera del repositorio). Los scripts `infra/mongo/*.js` las leen de
  variables de entorno que les pasa `ejecutar.ps1`; no están escritas en ningún archivo versionado.
- El puerto 27017–27020 solo está abierto en el firewall de Windows para la subred `192.168.1.0/24`.

## 7. Instalación (resumen; detalle en `README-PERSONA3.md`)

1. Generar el keyFile y copiarlo a las 3 PCs.
2. En cada PC: `docker compose --env-file ..\.env up -d mongo-cfg mongo-shard-a`.
3. En PC1: `.\infra\mongo\ejecutar.ps1 01-cfg.js` y luego `02-shard.js`.
4. En PC1 y PC2: `docker compose --env-file ..\.env up -d mongos`.
5. En PC1: `.\infra\mongo\ejecutar.ps1 03-mongos.js`.
6. Cargar datos: `python datagen\gen_mongo.py`.

## 8. Pruebas de falla de MongoDB (guía 04)

| Prueba | Acción | Resultado esperado | Resultado obtenido |
|---|---|---|---|
| F3 | `docker stop mongo-shard-a` en el PRIMARY | Elección en ~10 s; la cola de reintentos absorbe el hueco | _(llenar)_ |
| F4 | `docker stop mongos` en PC1 | El driver usa el mongos de PC2; sin errores | _(llenar)_ |
| F5 | `docker stop mongo-cfg` en una PC | Nada visible (quedan 2 de 3) | _(llenar)_ |
| F6 | Detener `mongo-shard-a` en 2 PCs | Ventas siguen en MySQL/PG; tickets y eventos van a la cola | _(llenar)_ |

### Prueba previa en una sola PC (clúster simulado, `infra/local-prueba/`)

Antes de armar la red se probó todo en un clúster de 3 contenedores que imitan las 3 PCs (mismos scripts):

- `01-cfg.js`, `02-shard.js`, `03-mongos.js`: correctos a la primera y se pueden volver a correr sin duplicar nada.
- `gen_mongo.py`: 71,100 documentos, verificados leyendo desde el segundo mongos.
- `mongo_repo.py` con el usuario `pos_app`: las 8 funciones del contrato funcionan; el ticket no se duplica
  al reintentar; `pos_app` no puede escribir fuera de `pos_docs` (mínimo privilegio).
- **Falla de una PC completa** (`docker stop pc1`: se caen su mongos, el PRIMARY de `shardA` y el PRIMARY de
  `cfgRS`) con escrituras cada 0.3 s durante 75 s: **193 escrituras, 0 fallidas**. El driver cambió solo al
  mongos de PC2 y los reintentos (`retryWrites`) cubrieron la elección. Al encender pc1, volvió a ser
  PRIMARY por su prioridad 2.

Comandos útiles para la evidencia:

```javascript
rs.status().members.map(m => m.name + " " + m.stateStr)   // en el shard
sh.status()                                               // en mongos
db.getSiblingDB("pos_docs").tickets.countDocuments()
```
