"""PostgreSQL FALSO (en memoria). Mismas firmas que app/db/pg_repo.py."""
import threading

from app.db.fake import precio_fake
from app.errores import BDNoDisponible

N_SUCURSALES, N_PRODUCTOS, N_PROVEEDORES = 5, 2000, 100
FACTOR_REABASTO = 5
CAIDO = False

_lock = threading.Lock()
inventario: dict[tuple[int, int], dict] = {}
movimientos: list[dict] = []
compras: list[dict] = []


class StockInsuficiente(Exception):
    def __init__(self, producto_id: int):
        super().__init__(f"sin stock {producto_id}")
        self.producto_id = producto_id


def reiniciar(existencia: int = 100, stock_minimo: int = 20) -> None:
    with _lock:
        inventario.clear(); movimientos.clear(); compras.clear()
        for s in range(1, N_SUCURSALES + 1):
            for p in range(1, N_PRODUCTOS + 1):
                inventario[(s, p)] = {"existencia": existencia, "stock_minimo": stock_minimo}


reiniciar()


def _revisar():
    if CAIDO:
        raise BDNoDisponible("postgres")


def abrir(): pass
def cerrar(): pass


def ping() -> bool:
    return not CAIDO


def servidor_actual() -> str | None:
    return None if CAIDO else "fake"


def precios(producto_ids):
    _revisar()
    return {p: {"nombre": f"Producto {p}", "precio": precio_fake(p)} for p in producto_ids if 1 <= p <= N_PRODUCTOS}


def descontar_stock(sucursal_id, venta_id, items):
    _revisar()
    with _lock:
        for it in items:  # primero valida todo (simula la atomicidad de la transacción)
            if inventario[(sucursal_id, it["producto_id"])]["existencia"] < it["cantidad"]:
                raise StockInsuficiente(it["producto_id"])
        for it in items:
            inventario[(sucursal_id, it["producto_id"])]["existencia"] -= it["cantidad"]
            movimientos.append({"sucursal_id": sucursal_id, "producto_id": it["producto_id"], "tipo": "VENTA",
                                "cantidad": -it["cantidad"], "venta_id": venta_id})


def devolver_stock(sucursal_id, venta_id, items):
    _revisar()
    with _lock:
        for it in items:
            inventario[(sucursal_id, it["producto_id"])]["existencia"] += it["cantidad"]
            movimientos.append({"sucursal_id": sucursal_id, "producto_id": it["producto_id"],
                                "tipo": "DEVOLUCION", "cantidad": it["cantidad"], "venta_id": venta_id})


def productos_bajo_minimo(sucursal_id, producto_ids):
    _revisar()
    with _lock:
        return [{"producto_id": p, **inventario[(sucursal_id, p)],
                 "proveedor_id": ((p - 1) % N_PROVEEDORES) + 1, "costo": round(precio_fake(p) * 0.7, 2)}
                for p in sorted(producto_ids)
                if inventario[(sucursal_id, p)]["existencia"] < inventario[(sucursal_id, p)]["stock_minimo"]]


def crear_compra(sucursal_id, faltantes):
    _revisar()
    if not faltantes:
        return None
    with _lock:
        pendientes = [f for f in faltantes
                      if inventario[(sucursal_id, f["producto_id"])]["existencia"]
                      < inventario[(sucursal_id, f["producto_id"])]["stock_minimo"]]
        if not pendientes:
            return None
        compra_id = len(compras) + 2001  # las históricas son 1..2000
        for f in pendientes:
            fila = inventario[(sucursal_id, f["producto_id"])]
            cantidad = fila["stock_minimo"] * FACTOR_REABASTO - fila["existencia"]
            fila["existencia"] += cantidad
            movimientos.append({"sucursal_id": sucursal_id, "producto_id": f["producto_id"], "tipo": "COMPRA",
                                "cantidad": cantidad, "compra_id": compra_id})
        compras.append({"compra_id": compra_id, "sucursal_id": sucursal_id,
                        "proveedor_id": pendientes[0]["proveedor_id"],
                        "productos": [f["producto_id"] for f in pendientes]})
        return compra_id
