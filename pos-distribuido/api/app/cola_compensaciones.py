"""Cola de compensaciones pendientes de la saga de venta (hoy: cancelar_venta en MySQL).

Por qué existe (hallazgo del día de integración, 2026-12-07 21:05): la API creó la venta ABIERTA en MySQL,
el siguiente paso falló, y al compensar (cancelar la venta) MySQL ya no era alcanzable por un corte de WiFi.
La compensación se intentaba UNA sola vez, así que la venta 15332 se quedó ABIERTA para siempre aunque en
PostgreSQL ya se había devuelto el stock. Hubo que cancelarla a mano.

Ahora, si la cancelación falla porque MySQL no está (BDNoDisponible), se guarda aquí como una línea JSON y un
hilo la reintenta cada INTERVALO segundos hasta que MySQL vuelva. Así la saga termina sola: consistencia
eventual en vez de un hueco permanente.

Es seguro reintentar porque cancelar_venta es idempotente: hace UPDATE ... WHERE estado = 'ABIERTA', así que
si la venta ya estaba CANCELADA (o alguien la canceló a mano) no cambia nada.

Mismo diseño que cola_reintentos.py (la de Mongo): el candado solo protege el archivo, nunca la llamada a la
BD; si MySQL sigue caído se deja de intentar hasta la siguiente vuelta; un error que NO es de conexión se
aparta a *_errores.jsonl para que no bloquee a las demás.
"""
import json
import logging
import os
import threading
import time

from app.config import settings
from app.errores import BDNoDisponible
from app.metrics import COMPENSACIONES, COMPENSACIONES_PENDIENTES

log = logging.getLogger("pos.compensaciones")

ARCHIVO = os.path.join(os.path.dirname(str(settings.COLA_ARCHIVO)), "cola_compensaciones.jsonl")
ARCHIVO_ERRORES = ARCHIVO.replace(".jsonl", "_errores.jsonl")
INTERVALO = 5  # segundos

_lock = threading.Lock()


def _leer_lineas() -> list[str]:
    if not os.path.exists(ARCHIVO):
        return []
    with open(ARCHIVO, encoding="utf-8") as f:
        return [l for l in f if l.strip()]


def pendientes() -> int:
    with _lock:
        return len(_leer_lineas())


def encolar_cancelacion(venta_id: int, motivo: str) -> None:
    linea = json.dumps({"accion": "cancelar_venta", "venta_id": venta_id, "motivo": motivo}, ensure_ascii=False)
    with _lock:
        with open(ARCHIVO, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    COMPENSACIONES_PENDIENTES.inc()
    log.warning("MySQL no disponible: cancelación de la venta %s encolada para reintento", venta_id)


def procesar_una_vez(mysql_repo) -> int:
    """Reintenta en orden las cancelaciones pendientes. Devuelve cuántas se resolvieron."""
    with _lock:
        lineas = _leer_lineas()
    if not lineas:
        COMPENSACIONES_PENDIENTES.set(0)
        return 0

    resueltas, errores = 0, []
    for linea in lineas:
        try:
            op = json.loads(linea)
            mysql_repo.cancelar_venta(op["venta_id"], op["motivo"])
            COMPENSACIONES.labels("cancelar_venta", "reintento_ok").inc()
            log.info("Cancelación de la venta %s completada en el reintento", op["venta_id"])
        except BDNoDisponible:
            break                          # MySQL sigue caído: se intenta en la siguiente vuelta
        except Exception as e:  # noqa: BLE001
            log.error("Compensación inválida apartada a %s: %s", ARCHIVO_ERRORES, e)
            errores.append(linea)
        resueltas += 1

    if resueltas:
        with _lock:
            # encolar solo agrega al final: basta con quitar las primeras `resueltas`
            actuales = _leer_lineas()
            tmp = ARCHIVO + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(actuales[resueltas:])
            os.replace(tmp, ARCHIVO)
            if errores:
                with open(ARCHIVO_ERRORES, "a", encoding="utf-8") as f:
                    f.writelines(errores)
            COMPENSACIONES_PENDIENTES.set(len(actuales) - resueltas)
    else:
        COMPENSACIONES_PENDIENTES.set(len(lineas))
    return resueltas


def _ciclo(mysql_repo) -> None:
    while True:
        time.sleep(INTERVALO)
        try:
            procesar_una_vez(mysql_repo)
        except Exception:  # el hilo nunca debe morir
            log.exception("Error procesando la cola de compensaciones")


def iniciar(mysql_repo) -> None:
    COMPENSACIONES_PENDIENTES.set(pendientes())   # si la API se reinició con pendientes, se ven desde el inicio
    threading.Thread(target=_ciclo, args=(mysql_repo,), daemon=True, name="cola-compensaciones").start()
