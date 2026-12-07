"""MySQL FALSO (en memoria). Persona 1 escribe el real en app/db/mysql_repo.py con estas mismas firmas."""
import threading

from app.errores import BDNoDisponible

N_CLIENTES = 8000
N_EMPLEADOS = 150
CAIDO = False
FALLAR_PAGO = False   # para probar la compensación "devolver stock"

_lock = threading.Lock()
turnos: dict[int, dict] = {}
ventas: dict[int, dict] = {}
puntos: dict[int, int] = {}
_sig = {"turno": 1501, "venta": 15001}   # continúan después de los datos históricos


def reiniciar() -> None:
    with _lock:
        turnos.clear(); ventas.clear(); puntos.clear()
        _sig.update(turno=1501, venta=15001)


def _revisar():
    if CAIDO:
        raise BDNoDisponible("mysql")


def ping() -> bool:
    return not CAIDO


def abrir_turno(empleado_id: int, sucursal_id: int, caja_num: int) -> int:
    _revisar()
    # Mismas reglas que el repo real: 150 empleados y cada uno pertenece a ((id-1) % 5) + 1
    if not 1 <= empleado_id <= N_EMPLEADOS:
        raise ValueError(f"El empleado {empleado_id} no existe o no esta activo")
    if ((empleado_id - 1) % 5) + 1 != sucursal_id:
        raise ValueError(f"El empleado {empleado_id} no pertenece a la sucursal {sucursal_id}")
    with _lock:
        tid = _sig["turno"]; _sig["turno"] += 1
        turnos[tid] = {"turno_id": tid, "empleado_id": empleado_id, "sucursal_id": sucursal_id,
                       "caja_num": caja_num, "estado": "ABIERTO"}
        return tid


def turno_abierto(turno_id: int) -> dict | None:
    _revisar()
    t = turnos.get(turno_id)
    if not t or t["estado"] != "ABIERTO":
        return None
    return {"turno_id": turno_id, "empleado_id": t["empleado_id"], "sucursal_id": t["sucursal_id"],
            "nombre_empleado": f"Empleado {t['empleado_id']}"}


def cerrar_turno(turno_id: int) -> dict:
    _revisar()
    with _lock:
        turnos[turno_id]["estado"] = "CERRADO"
        pagadas = [v for v in ventas.values() if v["turno_id"] == turno_id and v["estado"] == "PAGADA"]
        return {"turno_id": turno_id, "ventas": len(pagadas),
                "total_vendido": round(sum(v["total"] for v in pagadas), 2)}


def obtener_cliente(cliente_id: int) -> dict | None:
    _revisar()
    if not 1 <= cliente_id <= N_CLIENTES:
        return None
    return {"cliente_id": cliente_id, "nombre": f"Cliente{cliente_id}", "apellidos": "Prueba",
            "nivel": "ORO" if cliente_id % 10 == 0 else "BASICO", "puntos": puntos.get(cliente_id, 0)}


def crear_venta(turno_id, sucursal_id, cliente_id, items, subtotal, descuento, iva, total) -> int:
    _revisar()
    with _lock:
        vid = _sig["venta"]; _sig["venta"] += 1
        ventas[vid] = {"venta_id": vid, "turno_id": turno_id, "sucursal_id": sucursal_id, "cliente_id": cliente_id,
                       "items": items, "subtotal": subtotal, "descuento": descuento, "iva": iva, "total": total,
                       "estado": "ABIERTA"}
        return vid


def registrar_pago_y_cerrar(venta_id: int, metodo: str, monto: float, referencia: str | None) -> None:
    _revisar()
    if FALLAR_PAGO:
        raise RuntimeError("pago rechazado (simulado)")
    ventas[venta_id].update(estado="PAGADA", metodo=metodo, monto=monto)


def cancelar_venta(venta_id: int, motivo: str) -> None:
    _revisar()
    ventas[venta_id].update(estado="CANCELADA", motivo=motivo)


def sumar_puntos(cliente_id: int, pts: int) -> None:
    _revisar()
    with _lock:
        puntos[cliente_id] = puntos.get(cliente_id, 0) + pts
