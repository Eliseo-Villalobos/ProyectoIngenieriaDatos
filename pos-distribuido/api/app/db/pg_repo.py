"""Repositorio de PostgreSQL (pos_inventario) — Persona 2.

Failover automático: la cadena de conexión lista DOS hosts (PC2 y PC3) y pide target_session_attrs=read-write.
libpq prueba en orden y se queda con el primero que acepte escrituras. Si cae PC2 y se promueve PC3,
las conexiones nuevas llegan solas a PC3 sin reiniciar la API.
"""
import logging
from contextlib import contextmanager
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from app.config import settings
from app.errores import BDNoDisponible

log = logging.getLogger("pos.pg")

HOSTS = settings.PG_HOSTS or f"{settings.PC2_IP},{settings.PC3_IP}"
CONNINFO = (f"host={HOSTS} port={settings.PG_PORTS} dbname=pos_inventario "
            f"user=pos_app password={settings.PG_APP_PASSWORD} "
            f"target_session_attrs=read-write connect_timeout=3 application_name=pos_api")

pool = ConnectionPool(
    CONNINFO, min_size=2, max_size=20, open=False, name="pg",
    kwargs={"row_factory": dict_row},          # cada fila llega como dict: fila["existencia"]
    check=ConnectionPool.check_connection,     # antes de prestar una conexión verifica que siga viva
)

# Cuando compramos al proveedor, dejamos la existencia en FACTOR_REABASTO × stock_minimo
FACTOR_REABASTO = 5


class StockInsuficiente(Exception):
    def __init__(self, producto_id: int):
        super().__init__(f"sin stock {producto_id}")
        self.producto_id = producto_id


# ---------------------------------------------------------------------------------------------
#  Conexiones
# ---------------------------------------------------------------------------------------------
def abrir() -> None:
    """La llama main.py al arrancar. wait=False: la API arranca aunque PostgreSQL aún no responda."""
    pool.open(wait=False)


def cerrar() -> None:
    pool.close()


@contextmanager
def _con(timeout: float = 5):
    """Presta una conexión del pool y traduce cualquier falla de conexión a BDNoDisponible.

    ¿Por qué un @contextmanager y no un simple try/return? Porque pool.connection() NO pide la conexión
    cuando se llama, sino al entrar al `with`. Con un try/return el error saldría fuera del try y nunca se
    convertiría en BDNoDisponible (la API respondería 500 en vez de 503).

    Al salir del with: si no hubo excepción, el pool hace COMMIT; si la hubo, ROLLBACK.
    Otras excepciones (como StockInsuficiente) pasan tal cual.
    """
    try:
        with pool.connection(timeout=timeout) as conn:
            yield conn
    except (PoolTimeout, psycopg.OperationalError) as e:
        # PoolTimeout: no hubo conexión disponible a tiempo (BD caída o pool lleno)
        # OperationalError: la conexión se cayó a la mitad (p. ej. apagaron PC2 durante la venta)
        raise BDNoDisponible("postgres") from e


def ping() -> bool:
    try:
        with _con(timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except BDNoDisponible:
        return False


def servidor_actual() -> str | None:
    """IP del servidor al que está conectada la API (sirve en la demo para ver el failover a PC3)."""
    try:
        with _con(timeout=2) as conn:
            return conn.info.host
    except BDNoDisponible:
        return None


# ---------------------------------------------------------------------------------------------
#  Funciones del contrato
# ---------------------------------------------------------------------------------------------
def precios(producto_ids: list[int]) -> dict[int, dict]:
    """Respaldo si Mongo cae: {id: {"nombre", "precio"}}."""
    with _con() as conn:
        filas = conn.execute("SELECT producto_id, nombre, precio FROM productos WHERE producto_id = ANY(%s)",
                             (list(producto_ids),)).fetchall()
    return {f["producto_id"]: {"nombre": f["nombre"], "precio": float(f["precio"])} for f in filas}


def descontar_stock(sucursal_id: int, venta_id: int, items: list[dict]) -> None:
    """Descuenta todos los renglones en UNA transacción: o se descuentan todos o ninguno.

    - El UPDATE solo afecta la fila si existencia >= cantidad. Si rowcount == 0 no alcanzó → StockInsuficiente
      y el ROLLBACK deshace lo que ya se había descontado de otros productos.
    - El UPDATE bloquea la fila hasta el COMMIT, así que dos cajas vendiendo el mismo producto se forman
      en fila y nunca venden de más (además del CHECK existencia >= 0 como última defensa).
    - Se recorren los productos SIEMPRE en el mismo orden (por producto_id) para que dos ventas no se
      bloqueen mutuamente esperando cada una la fila de la otra (deadlock).
    - Como el WHERE incluye sucursal_id, PostgreSQL solo toca la partición inventario_sN de esa sucursal.
    """
    with _con() as conn, conn.transaction():
        for it in sorted(items, key=lambda x: x["producto_id"]):
            cur = conn.execute(
                """UPDATE inventario SET existencia = existencia - %s, actualizado = now()
                   WHERE sucursal_id = %s AND producto_id = %s AND existencia >= %s""",
                (it["cantidad"], sucursal_id, it["producto_id"], it["cantidad"]))
            if cur.rowcount == 0:
                raise StockInsuficiente(it["producto_id"])
            conn.execute(
                """INSERT INTO movimientos_inventario (sucursal_id, producto_id, tipo, cantidad, venta_id)
                   VALUES (%s, %s, 'VENTA', %s, %s)""",
                (sucursal_id, it["producto_id"], -it["cantidad"], venta_id))


def devolver_stock(sucursal_id: int, venta_id: int, items: list[dict]) -> None:
    """Compensación: regresa al inventario lo que descontar_stock quitó (si el pago falló)."""
    with _con() as conn, conn.transaction():
        for it in sorted(items, key=lambda x: x["producto_id"]):
            conn.execute(
                """UPDATE inventario SET existencia = existencia + %s, actualizado = now()
                   WHERE sucursal_id = %s AND producto_id = %s""",
                (it["cantidad"], sucursal_id, it["producto_id"]))
            conn.execute(
                """INSERT INTO movimientos_inventario (sucursal_id, producto_id, tipo, cantidad, venta_id)
                   VALUES (%s, %s, 'DEVOLUCION', %s, %s)""",
                (sucursal_id, it["producto_id"], it["cantidad"], venta_id))


def productos_bajo_minimo(sucursal_id: int, producto_ids: list[int]) -> list[dict]:
    """De los productos recién vendidos, cuáles quedaron por debajo de su stock mínimo."""
    with _con() as conn:
        filas = conn.execute(
            """SELECT i.producto_id, i.existencia, i.stock_minimo, p.proveedor_id, p.costo
               FROM inventario i JOIN productos p USING (producto_id)
               WHERE i.sucursal_id = %s AND i.producto_id = ANY(%s) AND i.existencia < i.stock_minimo
               ORDER BY i.producto_id""",
            (sucursal_id, list(producto_ids))).fetchall()
    return [{**f, "costo": float(f["costo"])} for f in filas]


def crear_compra(sucursal_id: int, faltantes: list[dict]) -> int | None:
    """Crea UNA orden de compra para UN proveedor (reabasto_service agrupa por proveedor antes de llamar).

    Simulamos entrega inmediata: en la misma transacción se crea la compra, su detalle, se suma el inventario
    y se registra el movimiento 'COMPRA'. Por eso la compra queda en estado RECIBIDA.

    Devuelve el compra_id, o None si al final ya no hacía falta comprar nada.
    """
    if not faltantes:
        return None
    proveedores = {f["proveedor_id"] for f in faltantes}
    if len(proveedores) != 1:
        raise ValueError("crear_compra recibe faltantes de un solo proveedor")
    proveedor_id = proveedores.pop()
    ids = sorted(f["producto_id"] for f in faltantes)

    with _con() as conn, conn.transaction():
        # FOR UPDATE bloquea las filas y volvemos a revisar el mínimo: si dos ventas simultáneas detectaron el
        # mismo faltante, la segunda espera aquí, ve que la primera ya reabasteció y no compra doble.
        filas = conn.execute(
            """SELECT i.producto_id, i.existencia, i.stock_minimo, p.costo
               FROM inventario i JOIN productos p USING (producto_id)
               WHERE i.sucursal_id = %s AND i.producto_id = ANY(%s) AND i.existencia < i.stock_minimo
               ORDER BY i.producto_id
               FOR UPDATE OF i""",
            (sucursal_id, ids)).fetchall()
        if not filas:
            return None

        compra_id = conn.execute(
            """INSERT INTO compras_proveedor (proveedor_id, sucursal_id, estado)
               VALUES (%s, %s, 'RECIBIDA') RETURNING compra_id""",
            (proveedor_id, sucursal_id)).fetchone()["compra_id"]

        total = Decimal("0")
        for f in filas:
            cantidad = f["stock_minimo"] * FACTOR_REABASTO - f["existencia"]
            conn.execute("INSERT INTO detalle_compra VALUES (%s, %s, %s, %s)",
                         (compra_id, f["producto_id"], cantidad, f["costo"]))
            conn.execute(
                """UPDATE inventario SET existencia = existencia + %s, actualizado = now()
                   WHERE sucursal_id = %s AND producto_id = %s""",
                (cantidad, sucursal_id, f["producto_id"]))
            conn.execute(
                """INSERT INTO movimientos_inventario (sucursal_id, producto_id, tipo, cantidad, compra_id)
                   VALUES (%s, %s, 'COMPRA', %s, %s)""",
                (sucursal_id, f["producto_id"], cantidad, compra_id))
            total += f["costo"] * cantidad

        conn.execute("UPDATE compras_proveedor SET total = %s WHERE compra_id = %s", (total, compra_id))
        return compra_id
