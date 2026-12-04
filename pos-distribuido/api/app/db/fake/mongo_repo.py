"""MongoDB FALSO (en memoria). Persona 3 escribe el real en app/db/mongo_repo.py con estas mismas firmas."""
import threading

from app.db.fake import precio_fake
from app.errores import BDNoDisponible

N_PRODUCTOS = 2000
CATEGORIAS = ["Abarrotes", "Bebidas", "Lácteos", "Limpieza", "Botanas"]
CAIDO = False

_lock = threading.Lock()
tickets: dict[int, dict] = {}
eventos: list[dict] = []
resenas: list[dict] = []
alertas: list[dict] = []


def reiniciar() -> None:
    with _lock:
        tickets.clear(); eventos.clear(); resenas.clear(); alertas.clear()


def _revisar():
    if CAIDO:
        raise BDNoDisponible("mongo")


def ping() -> bool:
    return not CAIDO


def obtener_productos(producto_ids: list[int]) -> dict[int, dict]:
    _revisar()
    return {p: {"nombre": f"Producto {p}", "precio_lista": precio_fake(p), "categoria": CATEGORIAS[p % 5]}
            for p in producto_ids if 1 <= p <= N_PRODUCTOS}


def buscar_catalogo(texto: str, limite: int = 20) -> list[dict]:
    _revisar()
    res = []
    for p in range(1, N_PRODUCTOS + 1):
        if texto.lower() in f"producto {p}":
            res.append({"producto_id": p, "nombre": f"Producto {p}", "precio_lista": precio_fake(p)})
            if len(res) >= limite:
                break
    return res


def promociones_vigentes(producto_ids: list[int], sucursal_id: int) -> dict[int, float]:
    _revisar()
    return {p: 10.0 for p in producto_ids if p % 10 == 0}   # 10% a los múltiplos de 10


# guardar_ticket usa el _id = venta_id: si se reintenta, REEMPLAZA (idempotente), no duplica.
# Pídele a Persona 3 que el real haga lo mismo: replace_one({"_id": ...}, ticket, upsert=True)
def guardar_ticket(ticket: dict) -> None:
    _revisar()
    with _lock:
        tickets[ticket["_id"]] = ticket


def registrar_evento(tipo: str, datos: dict) -> None:
    _revisar()
    with _lock:
        eventos.append({"tipo": tipo, **datos})


def registrar_evento_dict(evento: dict) -> None:
    """Envoltorio de un solo argumento (la cola de reintentos llama a todo con un dict)."""
    _revisar()
    with _lock:
        eventos.append(evento)


def guardar_resena(resena: dict) -> None:
    _revisar()
    with _lock:
        resenas.append(resena)


def guardar_alerta(alerta: dict) -> None:
    _revisar()
    with _lock:
        alertas.append(alerta)
