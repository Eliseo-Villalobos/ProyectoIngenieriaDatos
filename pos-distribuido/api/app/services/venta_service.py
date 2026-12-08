"""El proceso de negocio "Venta en caja" — el corazón del proyecto.

Las tres bases de datos NUNCA se hablan entre sí: esta función las coordina. No hay una transacción
distribuida (2PC); se usa el patrón SAGA: cada paso confirma en su propia BD y, si un paso posterior falla,
se ejecuta una COMPENSACIÓN que deshace lo anterior.

  Paso                                     BD           Si falla...
  1. Validar turno abierto ............... MySQL        409
  2. Catálogo + promociones .............. Mongo        → precios de respaldo en PostgreSQL
  3. Calcular renglones e IVA ............ (memoria)
  4. Identificar cliente ................. MySQL
  5. Crear venta ABIERTA ................. MySQL        503
  6. Descontar inventario ................ PostgreSQL   → compensa: cancelar venta en MySQL
                                                          (si MySQL no está: cola_compensaciones la reintenta)
  7. Cobrar (venta PAGADA) ............... MySQL        → compensa: devolver stock en PostgreSQL
  8. Ticket + evento ..................... Mongo        → cola de reintentos (la venta sigue)
  9. Reabasto automático ................. PG + Mongo   → solo se registra (la venta sigue)
"""
import logging
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from app import cola_compensaciones, disponibilidad
from app.db import mongo_repo, mysql_repo, pg_repo
from app.errores import BDNoDisponible
from app.metrics import COMPENSACIONES, VENTAS, medir
from app.services import reabasto_service
from app.services.comun import ahora, evento, mongo_seguro

log = logging.getLogger("pos.venta")

IVA = Decimal("0.16")


def q(x) -> Decimal:
    """Redondea a centavos. Decimal(str(x)) evita arrastrar el error binario de los float
    (Decimal(0.1) = 0.1000000000000000055..., Decimal("0.1") = 0.1 exacto)."""
    return Decimal(str(x)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _compensar(accion: str, venta_id: int, fn, si_bd_caida=None) -> None:
    """Ejecuta una compensación sin dejar que su propia falla tape el error original.
    Si falla, queda registrada (métrica + evento). Si falló porque la BD no está y se dio `si_bd_caida`,
    se llama para dejarla pendiente de reintento en vez de abandonarla."""
    try:
        fn()
        COMPENSACIONES.labels(accion, "ok").inc()
    except Exception as e:  # noqa: BLE001
        COMPENSACIONES.labels(accion, "fallida").inc()
        log.error("Compensación %s de la venta %s FALLÓ: %s", accion, venta_id, e)
        evento("COMPENSACION_FALLIDA", venta_id=venta_id, accion=accion, error=str(e))
        if si_bd_caida and isinstance(e, BDNoDisponible):
            si_bd_caida()


def _cancelar_venta(venta_id: int, motivo: str) -> None:
    """Compensación en MySQL. Si MySQL no está, la cancelación se encola y se reintenta sola
    (antes se quedaba ABIERTA para siempre: hallazgo del día de integración, venta 15332)."""
    _compensar("cancelar_venta", venta_id, lambda: mysql_repo.cancelar_venta(venta_id, motivo),
               si_bd_caida=lambda: cola_compensaciones.encolar_cancelacion(venta_id, motivo))


def procesar_venta(req) -> dict:
    try:
        return _procesar(req)
    except BDNoDisponible as e:
        VENTAS.labels("bd_caida").inc()
        raise HTTPException(503, str(e)) from e
    except HTTPException:
        raise                      # 404/409: ya se contaron como "rechazada" o "sin_stock" donde se lanzaron
    except Exception:
        VENTAS.labels("error").inc()
        log.exception("Error inesperado procesando la venta")
        raise


def _procesar(req) -> dict:
    # ---- 1) Turno abierto (MySQL: turnos_caja + empleados) ----
    with medir("mysql", "turno_abierto"):
        turno = mysql_repo.turno_abierto(req.turno_id)
    if not turno or turno["sucursal_id"] != req.sucursal_id:
        VENTAS.labels("rechazada").inc()
        raise HTTPException(409, "Turno cerrado o de otra sucursal")

    # ---- 2) Catálogo + promociones (Mongo); si Mongo no está, precios de respaldo (PostgreSQL) ----
    ids = sorted({i.producto_id for i in req.items})
    precios: dict[int, tuple[str, float]] | None = None
    promos: dict[int, float] = {}
    if disponibilidad.mongo_disponible():
        try:
            with medir("mongo", "catalogo"):
                catalogo = mongo_repo.obtener_productos(ids)
                promos = mongo_repo.promociones_vigentes(ids, req.sucursal_id)
            precios = {pid: (d["nombre"], d["precio_lista"]) for pid, d in catalogo.items()}
        except Exception as e:  # noqa: BLE001
            if disponibilidad.es_error_de_conexion(e):
                disponibilidad.marcar_mongo_caido()
            else:
                log.exception("Error inesperado leyendo el catálogo de Mongo")
            promos = {}
    fuente_precios = "mongo"
    if precios is None:
        fuente_precios = "postgres"
        with medir("postgres", "precios_respaldo"):
            precios = {pid: (d["nombre"], d["precio"]) for pid, d in pg_repo.precios(ids).items()}
    faltan = sorted(set(ids) - set(precios))
    if faltan:
        VENTAS.labels("rechazada").inc()
        raise HTTPException(404, f"Productos inexistentes: {faltan}")

    # ---- 3) Calcular renglones (si el mismo producto viene dos veces se juntan) ----
    cant: dict[int, int] = {}
    for i in req.items:
        cant[i.producto_id] = cant.get(i.producto_id, 0) + i.cantidad

    items, subtotal, descuento = [], Decimal("0"), Decimal("0")
    for pid in sorted(cant):
        c = cant[pid]
        precio = q(precios[pid][1])
        desc = q(precio * c * Decimal(str(promos.get(pid, 0))) / 100)
        subtotal += precio * c
        descuento += desc
        items.append({"producto_id": pid, "nombre": precios[pid][0], "cantidad": c,
                      "precio_unitario": float(precio), "descuento": float(desc),
                      "importe": float(q(precio * c - desc))})
    subtotal, descuento = q(subtotal), q(descuento)
    iva = q((subtotal - descuento) * IVA)
    total = q(subtotal - descuento + iva)

    # ---- 4) Cliente (MySQL: fragmento cliente_identidad). Si no existe, se vende a "público general" ----
    cliente = None
    if req.cliente_id:
        with medir("mysql", "obtener_cliente"):
            cliente = mysql_repo.obtener_cliente(req.cliente_id)
    cliente_id = cliente["cliente_id"] if cliente else None

    # ---- 5) Crear venta ABIERTA (MySQL: ventas + detalle_venta) ----
    with medir("mysql", "crear_venta"):
        venta_id = mysql_repo.crear_venta(req.turno_id, req.sucursal_id, cliente_id, items,
                                          float(subtotal), float(descuento), float(iva), float(total))
    evento("VENTA_INICIADA", venta_id=venta_id, sucursal_id=req.sucursal_id)

    # ---- 6) Descontar inventario (PostgreSQL). Si falla → compensar: cancelar la venta en MySQL ----
    try:
        with medir("postgres", "descontar_stock"):
            pg_repo.descontar_stock(req.sucursal_id, venta_id, items)
    except pg_repo.StockInsuficiente as e:
        _cancelar_venta(venta_id, "SIN_STOCK")
        evento("VENTA_RECHAZADA", venta_id=venta_id, motivo="SIN_STOCK", producto_id=e.producto_id)
        VENTAS.labels("sin_stock").inc()
        raise HTTPException(409, f"Sin stock del producto {e.producto_id}") from e
    except BDNoDisponible:
        _cancelar_venta(venta_id, "INVENTARIO_NO_DISPONIBLE")
        evento("VENTA_RECHAZADA", venta_id=venta_id, motivo="INVENTARIO_NO_DISPONIBLE")
        raise

    # ---- 7) Cobrar y confirmar (MySQL: pagos + ventas). Si falla → compensar: devolver el stock ----
    try:
        with medir("mysql", "pago"):
            mysql_repo.registrar_pago_y_cerrar(venta_id, req.metodo_pago, float(total), None)
    except Exception:
        _compensar("devolver_stock", venta_id, lambda: pg_repo.devolver_stock(req.sucursal_id, venta_id, items))
        # Si MySQL sigue arriba, también cancelamos; si está caído, la cancelación se encola y se reintenta.
        _cancelar_venta(venta_id, "PAGO_FALLIDO")
        evento("VENTA_RECHAZADA", venta_id=venta_id, motivo="PAGO_FALLIDO")
        raise

    # A partir de aquí la venta YA está cobrada: nada de lo que sigue puede hacerla fallar.
    if cliente:
        try:
            mysql_repo.sumar_puntos(cliente_id, int(total // 10))   # 1 punto por cada $10
        except Exception:  # noqa: BLE001
            log.warning("No se pudieron sumar puntos al cliente %s (venta %s)", cliente_id, venta_id)

    # ---- 8) Ticket + evento (Mongo, con cola de reintentos) ----
    ticket = {
        "_id": venta_id,
        "fecha": ahora(),
        "sucursal_id": req.sucursal_id,
        "turno_id": req.turno_id,
        "cajero": turno["nombre_empleado"],
        # Solo campos simples del cliente (un Decimal de MySQL no se puede guardar en Mongo)
        "cliente": ({"cliente_id": cliente_id, "nombre": f"{cliente['nombre']} {cliente.get('apellidos', '')}".strip(),
                     "nivel": cliente.get("nivel")} if cliente else None),
        "items": items,
        "subtotal": float(subtotal), "descuento": float(descuento), "iva": float(iva), "total": float(total),
        "metodo_pago": req.metodo_pago,
        "fuente_precios": fuente_precios,
    }
    mongo_seguro("guardar_ticket", ticket)
    evento("VENTA_COMPLETADA", venta_id=venta_id, sucursal_id=req.sucursal_id, total=float(total))

    # ---- 9) Reabasto automático (PostgreSQL + Mongo). Nunca lanza excepción ----
    ticket["compras_generadas"] = reabasto_service.revisar(req.sucursal_id, list(cant))

    VENTAS.labels("ok").inc()
    return ticket
