"""Cola de reintentos para MongoDB.

Si Mongo no responde, el ticket/evento/reseña/alerta NO se pierde: se escribe como una línea JSON en un
archivo (cola_reintentos.jsonl) y un hilo en segundo plano lo reintenta cada INTERVALO segundos.

Diferencias con la versión de la guía (corrigen que la API se congelara con Mongo caído):
  * El candado (_lock) solo se usa para LEER/ESCRIBIR el archivo, nunca mientras se habla con Mongo.
    Así encolar() (que llaman las ventas) nunca espera a que Mongo haga timeout.
  * En cuanto un reintento falla por conexión, se deja de intentar hasta la siguiente vuelta
    (no se pagan N timeouts seguidos).
  * Si una operación falla por OTRA razón (dato inválido, bug), se aparta a cola_errores.jsonl para
    que no bloquee a las demás para siempre.
  * Las fechas (datetime) sobreviven al viaje por JSON (se guardan como {"__dt__": "..."}).

Garantía: "al menos una vez". Si la API se apaga justo después de guardar en Mongo y antes de borrar la
línea, se reintentará al volver. Por eso las operaciones de mongo_repo deben ser idempotentes
(tickets con _id = venta_id y upsert; eventos con evento_id).
"""
import json
import logging
import os
import threading
import time
from datetime import datetime
from decimal import Decimal

from app import disponibilidad
from app.config import settings
from app.metrics import COLA, REINTENTOS

log = logging.getLogger("pos.cola")

ARCHIVO = str(settings.COLA_ARCHIVO)
ARCHIVO_ERRORES = ARCHIVO.replace(".jsonl", "_errores.jsonl")
INTERVALO = 5  # segundos

_lock = threading.Lock()


# ---------- JSON con fechas ----------
def _a_json(o):
    if isinstance(o, datetime):
        return {"__dt__": o.isoformat()}
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(f"No se puede guardar {type(o).__name__} en la cola")


def _de_json(d: dict):
    if len(d) == 1 and "__dt__" in d:
        return datetime.fromisoformat(d["__dt__"])
    return d


# ---------- archivo ----------
def _leer_lineas() -> list[str]:
    if not os.path.exists(ARCHIVO):
        return []
    with open(ARCHIVO, encoding="utf-8") as f:
        return [l for l in f if l.strip()]


def pendientes() -> int:
    with _lock:
        return len(_leer_lineas())


def encolar(tipo: str, datos: dict) -> None:
    """tipo = nombre de la función de mongo_repo que hay que llamar (p. ej. "guardar_ticket")."""
    linea = json.dumps({"tipo": tipo, "datos": datos}, default=_a_json, ensure_ascii=False)
    with _lock:
        with open(ARCHIVO, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    COLA.inc()
    log.info("Mongo no disponible: %s encolado", tipo)


def procesar_una_vez(mongo_repo) -> int:
    """Intenta mandar a Mongo lo pendiente, en orden. Devuelve cuántas operaciones se resolvieron."""
    with _lock:
        lineas = _leer_lineas()          # foto de lo pendiente; luego se suelta el candado
    if not lineas:
        COLA.set(0)
        return 0

    resueltas, errores = 0, []
    for linea in lineas:
        try:
            op = json.loads(linea, object_hook=_de_json)
            getattr(mongo_repo, op["tipo"])(op["datos"])
            REINTENTOS.inc()
        except Exception as e:  # noqa: BLE001
            if disponibilidad.es_error_de_conexion(e):
                disponibilidad.marcar_mongo_caido()
                break                     # Mongo sigue caído: no tiene caso intentar las demás
            log.error("Operación inválida apartada a %s: %s", ARCHIVO_ERRORES, e)
            errores.append(linea)         # dato malo: se aparta y se sigue con las demás
        resueltas += 1

    if resueltas:
        if resueltas > len(errores):
            disponibilidad.marcar_mongo_ok()
        with _lock:
            # Mientras procesábamos pudieron llegar líneas nuevas, pero SOLO al final del archivo
            # (encolar solo agrega). Así que basta con quitar las primeras `resueltas`.
            actuales = _leer_lineas()
            tmp = ARCHIVO + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(actuales[resueltas:])
            os.replace(tmp, ARCHIVO)     # reemplazo atómico: nunca queda un archivo a medias
            if errores:
                with open(ARCHIVO_ERRORES, "a", encoding="utf-8") as f:
                    f.writelines(errores)
            COLA.set(len(actuales) - resueltas)
    else:
        COLA.set(len(lineas))
    return resueltas


def _ciclo(mongo_repo) -> None:
    while True:
        time.sleep(INTERVALO)
        try:
            procesar_una_vez(mongo_repo)
        except Exception:  # el hilo nunca debe morir
            log.exception("Error procesando la cola de reintentos")


def iniciar(mongo_repo) -> None:
    COLA.set(pendientes())   # si la API se reinició con pendientes, se ven en Grafana desde el inicio
    threading.Thread(target=_ciclo, args=(mongo_repo,), daemon=True, name="cola-reintentos").start()
