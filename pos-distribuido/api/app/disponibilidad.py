"""Interruptor ("circuit breaker") para MongoDB.

Problema que resuelve: si Mongo está caído, cada llamada espera el timeout del driver (segundos). Una venta
hace varias llamadas a Mongo, así que la API se volvería lentísima justo durante la prueba de falla.

Solución: la primera vez que Mongo falla por conexión, se "abre el circuito" durante ESPERA segundos.
Mientras esté abierto, la API ni siquiera intenta hablar con Mongo: usa los precios de PostgreSQL y manda
tickets/eventos directo a la cola de reintentos. El hilo de la cola o el chequeo de salud lo "cierran"
en cuanto Mongo vuelve a responder.
"""
import threading
import time

from app.errores import BDNoDisponible

ESPERA = 15  # segundos sin intentar Mongo después de una falla

_lock = threading.Lock()
_caido_hasta = 0.0

# Errores que significan "no hay conexión" (y no "mi código tiene un bug").
_ERRORES_CONEXION: tuple[type[BaseException], ...] = (BDNoDisponible, ConnectionError, TimeoutError)
try:  # pymongo es dependencia de Persona 3; si está instalado, sus errores de red también cuentan
    from pymongo.errors import ConnectionFailure
    _ERRORES_CONEXION += (ConnectionFailure,)
except ImportError:  # pragma: no cover
    pass


def es_error_de_conexion(e: BaseException) -> bool:
    return isinstance(e, _ERRORES_CONEXION)


def mongo_disponible() -> bool:
    return time.monotonic() >= _caido_hasta


def marcar_mongo_caido() -> None:
    global _caido_hasta
    with _lock:
        _caido_hasta = time.monotonic() + ESPERA


def marcar_mongo_ok() -> None:
    global _caido_hasta
    with _lock:
        _caido_hasta = 0.0
