"""
api/app/db/mongo_repo.py — Acceso a MongoDB (Persona 3). Cumple el contrato de 00-PLAN-GENERAL §6.2.

- Se conecta a LOS DOS mongos (PC1 y PC2): si cae uno, el driver usa el otro.
- w="majority": una escritura se confirma cuando 2 de 3 miembros del shard la tienen →
  si cae una PC no se pierde nada.
- Idempotente: la cola de reintentos de la API puede mandar lo mismo dos veces, así que
    * ticket   → upsert por _id (= venta_id)
    * evento   → _id = evento_id (lo genera la API); un duplicado se ignora
    * alerta   → _id = alerta_id (lo genera la API); un duplicado se ignora
- Si llegan con "fecha" (la hora real de la operación) se respeta; si no, se usa la hora actual.
- Solo los errores de CONEXIÓN se convierten en BDNoDisponible("mongo") (la API abre el circuito y encola).
  Cualquier otro error (dato inválido, bug) se deja pasar tal cual, para que la cola lo aparte a
  cola_errores.jsonl en vez de reintentarlo para siempre.
"""
from datetime import datetime, timezone

from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, DuplicateKeyError, WTimeoutError

from app.config import settings
from app.errores import BDNoDisponible

cli = MongoClient(f"mongodb://pos_app:{settings.MONGO_APP_PASSWORD}@{settings.PC1_IP}:27017,"
                  f"{settings.PC2_IP}:27017/pos_docs?authSource=admin",
                  serverSelectionTimeoutMS=3000, connectTimeoutMS=3000,
                  w="majority", wtimeoutMS=5000, retryWrites=True, retryReads=True,
                  tz_aware=True)
db = cli.pos_docs


def ahora():
    return datetime.now(timezone.utc)


def _seguro(fn):
    """Errores de conexión (incluye timeouts y 'no hay mayoría') → BDNoDisponible('mongo')."""
    def envoltura(*a, **kw):
        try:
            return fn(*a, **kw)
        except (ConnectionFailure, WTimeoutError) as e:
            raise BDNoDisponible("mongo") from e
    envoltura.__name__ = fn.__name__
    envoltura.__doc__ = fn.__doc__
    return envoltura


def _insertar_una_vez(col, doc):
    try:
        col.insert_one(doc)
    except DuplicateKeyError:
        pass                       # ya estaba (reintento): no es error


# ------------------------------------------------------------------ ciclo de vida (lo llama main.py)
def cerrar() -> None:
    cli.close()


# ------------------------------------------------------------------ lecturas
def ping() -> bool:
    try:
        cli.admin.command("ping")
        return True
    except Exception:
        return False


@_seguro
def obtener_productos(producto_ids: list[int]) -> dict[int, dict]:
    """{id: {nombre, precio_lista, categoria}} solo de productos activos."""
    ids = [int(i) for i in producto_ids]
    cur = db.catalogo_productos.find({"_id": {"$in": ids}, "activo": True},
                                     {"nombre": 1, "precio_lista": 1, "categoria": 1})
    return {d["_id"]: d for d in cur}


@_seguro
def buscar_catalogo(texto: str, limite: int = 20) -> list[dict]:
    """Búsqueda de texto (índice text sobre nombre, descripcion, marca), ordenada por relevancia."""
    cur = (db.catalogo_productos
           .find({"$text": {"$search": texto}, "activo": True}, {"score": {"$meta": "textScore"}})
           .sort([("score", {"$meta": "textScore"})])
           .limit(int(limite)))
    return list(cur)


@_seguro
def promociones_vigentes(producto_ids: list[int], sucursal_id: int) -> dict[int, float]:
    """{producto_id: % de descuento}. Si un producto está en varias promos, se toma la mayor."""
    ids = {int(i) for i in producto_ids}
    t = ahora()
    out: dict[int, float] = {}
    for p in db.promociones.find({"producto_ids": {"$in": list(ids)}, "inicio": {"$lte": t},
                                  "fin": {"$gte": t}, "sucursales": int(sucursal_id),
                                  "activa": {"$ne": False}},
                                 {"producto_ids": 1, "valor": 1}):
        for pid in p["producto_ids"]:
            if pid in ids:
                out[pid] = max(out.get(pid, 0.0), float(p["valor"]))
    return out


# ------------------------------------------------------------------ escrituras
@_seguro
def guardar_ticket(ticket: dict) -> None:
    """Upsert por _id (= venta_id): si la cola de reintentos lo manda dos veces, no se duplica."""
    doc = {"fecha": ahora(), **ticket, "_id": int(ticket["_id"])}
    db.tickets.replace_one({"_id": doc["_id"]}, doc, upsert=True)


@_seguro
def registrar_evento(tipo: str, datos: dict) -> None:
    doc = {"fecha": ahora(), **datos, "tipo": tipo}
    if datos.get("evento_id"):
        doc["_id"] = str(datos["evento_id"])
    _insertar_una_vez(db.eventos, doc)


def registrar_evento_dict(d: dict) -> None:
    """Envoltorio de un solo argumento (la API y la cola de reintentos llaman con {"tipo": ..., **datos})."""
    d = dict(d)                    # copia: no modificar el dict de quien llama
    registrar_evento(d.pop("tipo"), d)


@_seguro
def guardar_resena(resena: dict) -> None:
    db.resenas.insert_one({"fecha": ahora(), **resena})


@_seguro
def guardar_alerta(alerta: dict) -> None:
    doc = {"fecha": ahora(), "atendida": False, **alerta}
    if alerta.get("alerta_id"):
        doc["_id"] = str(alerta["alerta_id"])
    _insertar_una_vez(db.alertas_inventario, doc)
