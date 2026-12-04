"""Utilidades compartidas por venta_service y reabasto_service.

(Están aparte para evitar una importación circular: venta_service usa reabasto_service y ambos
necesitan mongo_seguro.)
"""
import copy
import logging
import uuid
from datetime import datetime, timezone

from app import cola_reintentos, disponibilidad
from app.db import mongo_repo
from app.metrics import medir

log = logging.getLogger("pos.mongo")


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def mongo_seguro(tipo: str, datos: dict) -> None:
    """Llama mongo_repo.<tipo>(datos). Si Mongo no está disponible, lo manda a la cola de reintentos.
    NUNCA lanza excepción: guardar un ticket o un evento no debe tumbar una venta ya cobrada."""
    datos = copy.deepcopy(datos)   # el repo podría modificar el dict (p. ej. agregar campos); protegemos el original
    if not disponibilidad.mongo_disponible():
        cola_reintentos.encolar(tipo, datos)       # circuito abierto: ni lo intentamos
        return
    try:
        with medir("mongo", tipo):
            getattr(mongo_repo, tipo)(datos)
    except Exception as e:  # noqa: BLE001
        if disponibilidad.es_error_de_conexion(e):
            disponibilidad.marcar_mongo_caido()
        else:
            log.exception("Error inesperado en mongo_repo.%s (se encola igual)", tipo)
        cola_reintentos.encolar(tipo, datos)


def evento(tipo: str, **datos) -> None:
    """Registra un evento en la bitácora (colección eventos de Mongo).
    evento_id permite a Persona 3 hacer upsert y que un reintento no duplique el evento."""
    mongo_seguro("registrar_evento_dict",
                 {"evento_id": str(uuid.uuid4()), "tipo": tipo, "fecha": ahora(), **datos})
