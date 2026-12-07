# Sección API (Persona 2)

## 1. Papel de la API

Las tres bases de datos **nunca se conectan entre sí**: todo pasa por la API (FastAPI, Python 3.12). La API
valida la petición, coordina los pasos del proceso de venta en MySQL, PostgreSQL y MongoDB, compensa si
algo falla a la mitad y expone métricas para Prometheus.

| | PC2 | PC3 |
|---|---|---|
| Papel | API principal | API secundaria (misma versión del código) |
| Comando | `uvicorn app.main:app --host 0.0.0.0 --port 8000` | igual |
| Swagger | `http://<PC2_IP>:8000/docs` | `http://<PC3_IP>:8000/docs` |

El simulador reparte las peticiones entre las dos APIs. Si una no responde o devuelve 503, reintenta en la
otra. Se ejecuta **un solo proceso** por API (sin `--workers`) para que los contadores de Prometheus no se
repartan entre procesos. Las rutas de venta son `def` (no `async def`), así que FastAPI las atiende en un
*pool* de hilos y una llamada lenta a una BD no frena a las demás peticiones.

## 2. Organización del código

```
api/app/
├── main.py              endpoints, validación (Pydantic), manejadores de error, arranque/apagado
├── config.py            lee infra/.env (IPs, contraseñas, FAKE_*)
├── errores.py           BDNoDisponible("mysql" | "postgres" | "mongo")
├── metrics.py           métricas de Prometheus
├── disponibilidad.py    "circuit breaker" para MongoDB
├── cola_reintentos.py   cola en disco para lo que no se pudo guardar en Mongo
├── db/
│   ├── mysql_repo.py    (Persona 1)   pg_repo.py (Persona 2)   mongo_repo.py (Persona 3)
│   └── fake/            versiones en memoria de los 3 repos, para desarrollar y para las pruebas
└── services/
    ├── venta_service.py   proceso de negocio "Venta en caja" (saga)
    └── reabasto_service.py  órdenes de compra automáticas
```

Cada repositorio expone las **firmas fijas del contrato** (guía 00, §6.2). Así cada persona pudo programar
su parte por separado, y la API funcionó desde el primer día con los repos falsos.

## 3. Endpoints

| Método | Ruta | Qué hace | Respuestas |
|---|---|---|---|
| GET | `/health` | `ping()` a las 3 BD | `{"mysql": true, "postgres": true, "mongo": true}` |
| GET | `/estado` | Salud, servidor PostgreSQL actual, cola pendiente | Útil en la demo de failover |
| GET | `/productos?q=` | Búsqueda en el catálogo (Mongo) | lista |
| POST | `/turnos` | Abre turno de caja | 200, 400 (empleado inválido) |
| POST | `/turnos/{id}/cerrar` | Cierra turno y devuelve el resumen | 200, 409 |
| POST | `/ventas` | Proceso de venta completo | 200 (ticket), 404, 409, 422, 503 |
| POST | `/resenas` | Reseña del cliente (Mongo) | 200 |
| GET | `/metrics` | Métricas para Prometheus | texto |

Códigos de error:

| Código | Cuándo |
|---|---|
| **400** | La petición no cuadra con los datos: empleado inexistente o de otra sucursal, venta que ya no está ABIERTA. Los repos lanzan `ValueError` y `main.py` lo traduce. |
| **404** | Producto inexistente. |
| **409** | Turno cerrado o sin stock. |
| **422** | Pydantic rechazó la entrada (cantidad ≤ 0, lista vacía, calificación fuera de 1–5...). |
| **503** | Una BD crítica (MySQL o PostgreSQL) no está disponible (`BDNoDisponible`). |

## 4. Proceso de negocio "Venta en caja" (patrón saga)

No hay transacción distribuida (2PC) entre tres gestores distintos. Cada paso confirma en su propia BD y, si
un paso posterior falla, se ejecuta una **compensación** que deshace lo anterior.

| # | Paso | BD (tablas / colecciones) | Si falla |
|---|---|---|---|
| 1 | Validar turno abierto | MySQL: `turnos_caja`, `empleados` | 409 |
| 2 | Catálogo y promociones | Mongo: `catalogo_productos`, `promociones` | Precios de respaldo en PostgreSQL `productos` |
| 3 | Calcular renglones, descuento e IVA | (memoria, con `Decimal`) | — |
| 4 | Identificar cliente | MySQL: `cliente_identidad` | Se vende a "público general" |
| 5 | Crear venta ABIERTA | MySQL: `ventas`, `detalle_venta` | 503 |
| 6 | Descontar inventario | PG: `inventario`, `movimientos_inventario` | **Compensa**: cancelar la venta en MySQL |
| 7 | Cobrar → PAGADA | MySQL: `pagos`, `ventas` | **Compensa**: devolver el stock en PG y cancelar la venta |
| 8 | Ticket y evento | Mongo: `tickets`, `eventos` | Cola de reintentos (la venta sigue) |
| 9 | Reabasto automático | PG: `proveedores`, `compras_proveedor`, `detalle_compra`; Mongo: `alertas_inventario` | Solo se registra (la venta ya está cobrada) |

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente / Simulador
    participant A as API (PC2 o PC3)
    participant M as MySQL (PC1 → PC3)
    participant P as PostgreSQL (PC2 → PC3)
    participant G as MongoDB (mongos)
    participant Q as Cola de reintentos

    C->>A: POST /ventas {turno, sucursal, cliente, items}
    A->>M: turno_abierto(turno_id)
    M-->>A: turno + empleado
    A->>G: obtener_productos + promociones_vigentes
    alt Mongo caído (circuito abierto)
        A->>P: precios(ids)  (respaldo)
    end
    A->>M: obtener_cliente(cliente_id)
    A->>M: crear_venta(...)  → ABIERTA
    M-->>A: venta_id
    A->>P: descontar_stock(sucursal, venta_id, items)  [1 transacción]
    alt Sin stock / PG caído
        P-->>A: StockInsuficiente / BDNoDisponible
        A->>M: cancelar_venta(venta_id)  (compensación)
        A-->>C: 409 / 503
    end
    A->>M: registrar_pago_y_cerrar(venta_id)  → PAGADA
    alt Pago falla
        A->>P: devolver_stock(...)  (compensación)
        A->>M: cancelar_venta(venta_id, PAGO_FALLIDO)
        A-->>C: 503 / 400
    end
    A->>G: guardar_ticket + registrar_evento
    alt Mongo no responde
        A->>Q: encolar(ticket, evento)
        Q-->>G: reintenta cada pocos segundos
    end
    A->>P: productos_bajo_minimo → crear_compra (por proveedor)
    A->>G: guardar_alerta + evento REABASTO_SOLICITADO
    A-->>C: 200 ticket
```

### Detalles que evitan inconsistencias

- **Descuento atómico**: los renglones de una venta se descuentan en **una** transacción. El `UPDATE` solo
  toca la fila si `existencia >= cantidad`. Si algún renglón no alcanza, se hace `ROLLBACK` de todos.
- **Sin deadlocks**: los productos se recorren siempre ordenados por `producto_id`. Así dos ventas nunca se
  bloquean esperando cada una la fila de la otra.
- **Sin compras dobles**: `crear_compra` vuelve a leer los faltantes con `SELECT ... FOR UPDATE`. Si dos
  ventas detectaron el mismo faltante, la segunda espera, ve que ya se reabasteció y no compra.
- **Idempotencia en Mongo**: el ticket usa `_id = venta_id` y los eventos llevan `evento_id`. Un reintento
  de la cola no duplica documentos (garantía "al menos una vez").
- **Compensaciones que fallan**: no tapan el error original. Se cuentan en
  `pos_compensaciones_total{resultado="fallida"}` y generan un evento `COMPENSACION_FALLIDA` para revisarlo a
  mano.

## 5. Tolerancia a fallas en la API

| Falla | Qué hace la API |
|---|---|
| PostgreSQL primario cae y se promueve PC3 | El pool usa `host=PC2,PC3` con `target_session_attrs=read-write`: las conexiones nuevas llegan solas a PC3. |
| MySQL primario cae y se promueve PC3 | `mysql_repo` prueba PC1 y PC3 y usa el que no está en solo lectura. |
| MongoDB sin mayoría o `mongos` caído | El *circuit breaker* deja de intentar Mongo 15 s. Precios de PostgreSQL; tickets y eventos a la cola en disco (`cola_reintentos.jsonl`), que se vacía sola cuando Mongo vuelve. |
| Una API completa cae (PC2 apagada) | El simulador cambia a la API de PC3. |

## 6. Métricas (`/metrics`)

| Métrica | Tipo | Para qué |
|---|---|---|
| `pos_ventas_total{resultado}` | Counter | Ventas ok, sin stock, rechazadas, BD caída, error → transacciones por segundo |
| `pos_db_latencia_segundos{db,operacion}` | Histogram | Latencia p95 por BD y operación |
| `pos_db_disponible{db}` | Gauge | 1/0 por BD (se actualiza cada 10 s aunque nadie llame `/health`) |
| `pos_cola_reintentos` | Gauge | Operaciones de Mongo pendientes |
| `pos_cola_reintentos_ok_total` | Counter | Reintentos que sí se guardaron |
| `pos_compensaciones_total{accion,resultado}` | Counter | Compensaciones de la saga |
| `pos_compras_reabasto_total` | Counter | Órdenes de compra automáticas |

## 7. Pruebas automatizadas

`api/tests/test_venta.py` tiene 14 pruebas con los repos falsos, así que no necesitan ninguna BD. Cubren:

- La venta completa y que se toquen las tres bases.
- Cerrar turno.
- Sin stock, que debe cancelar la venta.
- El reabasto automático.
- Producto inexistente (404) y entradas inválidas (422).
- Empleado inválido (400).
- PostgreSQL caído (503 y cancelación), MySQL caído (503) y pago fallido (devolución del stock).
- Mongo caído: la venta sigue y la cola se vacía al volver.
- Un dato inválido en la cola no bloquea a los demás.
- Las métricas.

```powershell
cd api
python -m pytest -q
```

*(Pegar la salida real. Resultado más reciente: `14 passed`.)*

`api/scripts/probar_pg_real.py` prueba `pg_repo.py` contra un PostgreSQL de verdad.
