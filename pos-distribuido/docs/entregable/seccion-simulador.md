# Sección Simulador y rendimiento (Persona 3)

## 1. Qué hace el simulador

`simulator/simular.py` simula **cajeros concurrentes** contra la API (no toca las bases directamente). Cada
cajero, en paralelo con los demás (`asyncio` + `httpx`):

1. Abre turno (`POST /turnos`) con un empleado al azar, en la sucursal que le corresponde según el contrato
   (`sucursal = ((empleado_id - 1) % 5) + 1`).
2. Hace N ventas (`POST /ventas`) de 1 a 6 productos al azar; el 60 % con cliente identificado.
3. En el 10 % de las ventas exitosas deja una reseña (`POST /resenas`).
4. Cierra el turno (`POST /turnos/{id}/cerrar`).

Así cada corrida ejercita el proceso de negocio completo: MySQL (turnos, ventas, pagos), PostgreSQL
(inventario, movimientos, compras) y MongoDB (catálogo, promociones, tickets, eventos, reseñas, alertas).

**Tolerancia a fallas**: el simulador conoce las dos APIs (PC2 y PC3). Si una no contesta o responde 503,
reintenta en la otra (dos vueltas, con 0.5 s entre intentos). Por eso en la prueba F8 (se apaga PC2) las
ventas continúan a través de la API de PC3.

**Métricas que reporta**: duración, peticiones/s, ventas/s, latencia p50/p95/p99/máx por operación, conteo
de resultados (ventas OK, 409 sin stock, 5xx, sin respuesta), códigos HTTP y cuántas peticiones atendió cada
API. Con `--salida` guarda todo en `.txt` y `.json`.

## 2. Escenarios

| Escenario | Comando | Ventas aprox. |
|---|---|---|
| Decenas | `python simulator\simular.py --cajeros 5 --ventas 5 --salida docs\entregable\pruebas` | 25 |
| Cientos | `python simulator\simular.py --cajeros 20 --ventas 20 --salida docs\entregable\pruebas` | 400 |
| Miles | `python simulator\simular.py --cajeros 50 --ventas 60 --pausa 0.05 --salida docs\entregable\pruebas` | 3,000 |
| Estrés | `python simulator\simular.py --cajeros 150 --ventas 50 --pausa 0 --salida docs\entregable\pruebas` | 7,500 |

Para repetir exactamente la misma corrida: `--semilla 123`.

## 3. Prueba de integración previa (una sola PC, 04-dic)

Antes de tener la red se corrió la API de Persona 2 con el `mongo_repo.py` **real** contra el clúster Mongo
de prueba (`infra/local-prueba/`); MySQL y PostgreSQL en modo falso (`FAKE_MYSQL=1`, `FAKE_POSTGRES=1`).

Escenario "cientos" (`--cajeros 20 --ventas 20`): 6.6 s, **400 ventas OK, 0 errores** (471 respuestas 200),
60.7 ventas/s, latencia de venta p50 63 ms / p95 196 ms. En Mongo quedaron exactamente 400 tickets nuevos,
31 reseñas y 840 eventos (20 TURNO_ABIERTO, 20 TURNO_CERRADO, 400 VENTA_INICIADA, 400 VENTA_COMPLETADA),
sin duplicados. *No son los números finales:* con MySQL y PostgreSQL reales y la red de 3 PCs la latencia
será mayor.

## 4. Resultados (llenar con las corridas reales)

| Escenario | Duración (s) | Ventas OK | 409 sin stock | 5xx / sin resp. | Ventas/s | p50 venta (ms) | p95 venta (ms) |
|---|---|---|---|---|---|---|---|
| Decenas | | | | | | | |
| Cientos | | | | | | | |
| Miles | | | | | | | |
| Estrés | | | | | | | |

Adjuntar para cada escenario: el `.txt` generado y una captura del tablero de Grafana "POS — Vista general"
durante la corrida (ventas/s, latencia por BD, CPU/RAM de las 3 PCs, cola de reintentos).

## 5. Análisis (guía para redactar)

- **¿Dónde se va el tiempo?** Ver en Grafana `pos_db_latencia_segundos` por BD y operación. Lo esperado es
  que `descontar_stock` (PostgreSQL, bloqueo por fila) y `crear_venta` (MySQL) sean lo más lento, y las
  lecturas de catálogo en Mongo lo más rápido.
- **Concurrencia de inventario**: los 409 (sin stock) no son errores del sistema, son el `CHECK
  (existencia >= 0)` funcionando; aumentan en el escenario de estrés porque muchos cajeros compiten por el
  mismo producto.
- **Punto de saturación**: comparar ventas/s entre "miles" y "estrés". Si ventas/s deja de subir y el p95 se
  dispara, se alcanzó el límite (normalmente el pool de conexiones de la API o la CPU de PC2).
- **Escalamiento horizontal**: "Peticiones atendidas por API" muestra el reparto entre PC2 y PC3.
- **Consistencia al final**: después de cada corrida, el número de ventas `PAGADA` en MySQL debe ser igual al
  de tickets nuevos en Mongo (una vez que `pos_cola_reintentos` = 0), y no debe haber existencias negativas.

Consultas de verificación:

```javascript
// mongos
db.getSiblingDB("pos_docs").tickets.countDocuments({ _id: { $gt: 15000 } })
db.getSiblingDB("pos_docs").eventos.aggregate([{ $group: { _id: "$tipo", n: { $sum: 1 } } }])
```

```sql
-- MySQL
SELECT COUNT(*) FROM ventas WHERE venta_id > 15000 AND estado = 'PAGADA';
-- PostgreSQL
SELECT COUNT(*) FROM inventario WHERE existencia < 0;   -- debe ser 0
```
