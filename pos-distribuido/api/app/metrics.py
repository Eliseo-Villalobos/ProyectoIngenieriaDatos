"""Métricas de la API que Prometheus (Persona 1) lee en GET /metrics."""
import time
from contextlib import contextmanager

from prometheus_client import Counter, Gauge, Histogram

# resultado: ok | sin_stock | rechazada (turno/producto inválido) | bd_caida | error
VENTAS = Counter("pos_ventas_total", "Ventas procesadas", ["resultado"])

LATENCIA = Histogram("pos_db_latencia_segundos", "Latencia por BD y operación", ["db", "operacion"],
                     buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5))

DB_UP = Gauge("pos_db_disponible", "1 si la BD responde", ["db"])

COLA = Gauge("pos_cola_reintentos", "Operaciones de Mongo pendientes de reintento")
REINTENTOS = Counter("pos_cola_reintentos_ok_total", "Operaciones de la cola que se lograron guardar en Mongo")

# accion: cancelar_venta | devolver_stock ;  resultado: ok | fallida | reintento_ok
COMPENSACIONES = Counter("pos_compensaciones_total", "Compensaciones del patrón saga", ["accion", "resultado"])
COMPENSACIONES_PENDIENTES = Gauge("pos_compensaciones_pendientes",
                                  "Cancelaciones de venta en MySQL esperando reintento (cola_compensaciones)")

COMPRAS = Counter("pos_compras_reabasto_total", "Órdenes de compra automáticas generadas")


@contextmanager
def medir(db: str, operacion: str):
    """Uso:  with medir("postgres", "descontar_stock"): ...
    Registra cuánto tardó el bloque, aunque termine con excepción (por eso el finally)."""
    t = time.perf_counter()
    try:
        yield
    finally:
        LATENCIA.labels(db, operacion).observe(time.perf_counter() - t)
