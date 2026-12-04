"""Repositorio MySQL de la API (dueño: Persona 1).

Cumple el contrato de docs/guia/00-PLAN-GENERAL.md (seccion 6.2).

Failover: prueba los nodos en orden (PC1, PC3) y solo usa el que NO es de solo
lectura (super_read_only = 0). Si se promueve la replica, la siguiente llamada
la encuentra sola, sin reiniciar la API. Si ninguno sirve lanza BDNoDisponible.
"""
import threading
from contextlib import contextmanager
from decimal import Decimal

import pymysql
from pymysql.cursors import DictCursor

from app.config import settings
from app.errores import BDNoDisponible

# Errores que significan "el nodo no esta" (o dejo de ser primario), no un error de datos
_CAIDA = {2003, 2006, 2013, 2055}   # no conecta / se fue el servidor / conexion perdida
_SOLO_LECTURA = {1290, 1836}        # --super-read-only / read-only


# MYSQL_HOSTS y MYSQL_APP_USER son opcionales: si config.py no los define se usan PC1/PC3 y pos_app.
_MYSQL_HOSTS = getattr(settings, "MYSQL_HOSTS", "") or ""
_MYSQL_USER = getattr(settings, "MYSQL_APP_USER", "pos_app") or "pos_app"


def _leer_hosts():
    if _MYSQL_HOSTS:
        hosts = []
        for h in _MYSQL_HOSTS.split(","):
            host, _, port = h.strip().partition(":")
            hosts.append((host, int(port or 3306)))
        return hosts
    return [(settings.PC1_IP, 3306), (settings.PC3_IP, 3306)]


HOSTS = _leer_hosts()
_lock = threading.Lock()
_primario = None   # (host, port) del ultimo primario encontrado


def _olvidar_primario():
    global _primario
    with _lock:
        _primario = None


def _conectar():
    global _primario
    with _lock:
        actual = _primario
    orden = ([actual] if actual else []) + [h for h in HOSTS if h != actual]
    for host, port in orden:
        try:
            c = pymysql.connect(host=host, port=port, user=_MYSQL_USER,
                                password=settings.MYSQL_APP_PASSWORD, database="pos_ventas",
                                charset="utf8mb4", connect_timeout=2, read_timeout=5,
                                write_timeout=5, autocommit=False, cursorclass=DictCursor)
        except pymysql.MySQLError:
            continue
        try:
            with c.cursor() as cur:
                cur.execute("SELECT @@global.super_read_only AS ro")
                if cur.fetchone()["ro"] == 0:
                    with _lock:
                        _primario = (host, port)
                    return c
        except pymysql.MySQLError:
            pass
        c.close()
    _olvidar_primario()
    raise BDNoDisponible("mysql")


@contextmanager
def _tx():
    """Una transaccion en el primario. Commit al salir, rollback si hay error."""
    c = _conectar()
    try:
        with c.cursor() as cur:
            yield cur
        c.commit()
    except pymysql.MySQLError as e:
        try:
            c.rollback()
        except pymysql.MySQLError:
            pass
        codigo = e.args[0] if e.args else None
        if codigo in _CAIDA or codigo in _SOLO_LECTURA:
            _olvidar_primario()
            raise BDNoDisponible("mysql") from e
        raise
    except Exception:
        try:
            c.rollback()
        except pymysql.MySQLError:
            pass
        raise
    finally:
        try:
            c.close()
        except pymysql.MySQLError:
            pass


def _limpio(fila):
    """Decimal -> float para que el resultado se pueda mandar como JSON."""
    if fila is None:
        return None
    return {k: float(v) if isinstance(v, Decimal) else v for k, v in fila.items()}


# ------------------------------------------------------------------ contrato

def ping() -> bool:
    try:
        _conectar().close()
        return True
    except BDNoDisponible:
        return False


def nodo_actual() -> str | None:
    """'host:puerto' del primario en uso (para /health y para la demo)."""
    with _lock:
        return f"{_primario[0]}:{_primario[1]}" if _primario else None


def abrir_turno(empleado_id: int, sucursal_id: int, caja_num: int) -> int:
    with _tx() as cur:
        cur.execute("SELECT sucursal_id FROM empleados WHERE empleado_id = %s AND activo", (empleado_id,))
        emp = cur.fetchone()
        if not emp:
            raise ValueError(f"El empleado {empleado_id} no existe o no esta activo")
        if emp["sucursal_id"] != sucursal_id:
            raise ValueError(f"El empleado {empleado_id} no pertenece a la sucursal {sucursal_id}")
        cur.execute("""INSERT INTO turnos_caja (empleado_id, sucursal_id, caja_num, apertura)
                       VALUES (%s, %s, %s, NOW())""", (empleado_id, sucursal_id, caja_num))
        return cur.lastrowid


def turno_abierto(turno_id: int) -> dict | None:
    with _tx() as cur:
        cur.execute("""SELECT t.turno_id, t.empleado_id, t.sucursal_id, t.caja_num, t.apertura,
                              e.nombre AS nombre_empleado
                       FROM turnos_caja t JOIN empleados e USING (empleado_id)
                       WHERE t.turno_id = %s AND t.cierre IS NULL""", (turno_id,))
        return _limpio(cur.fetchone())


def cerrar_turno(turno_id: int) -> dict:
    with _tx() as cur:
        cur.execute("""SELECT COUNT(*) AS ventas, COALESCE(SUM(total), 0) AS total
                       FROM ventas WHERE turno_id = %s AND estado = 'PAGADA'""", (turno_id,))
        r = cur.fetchone()
        cur.execute("""UPDATE turnos_caja SET cierre = NOW(), total_vendido = %s
                       WHERE turno_id = %s AND cierre IS NULL""", (r["total"], turno_id))
        if cur.rowcount == 0:
            raise ValueError(f"El turno {turno_id} no existe o ya estaba cerrado")
        return {"turno_id": turno_id, "ventas": int(r["ventas"]), "total_vendido": float(r["total"])}


def obtener_cliente(cliente_id: int) -> dict | None:
    """Lee SOLO el fragmento caliente (cliente_identidad)."""
    with _tx() as cur:
        cur.execute("""SELECT cliente_id, nombre, apellidos, nivel, puntos
                       FROM cliente_identidad WHERE cliente_id = %s""", (cliente_id,))
        return _limpio(cur.fetchone())


def obtener_contacto(cliente_id: int) -> dict | None:
    """Fragmento frio (cliente_contacto): solo cuando se necesita, p. ej. factura."""
    with _tx() as cur:
        cur.execute("SELECT * FROM cliente_contacto WHERE cliente_id = %s", (cliente_id,))
        return _limpio(cur.fetchone())


def crear_venta(turno_id, sucursal_id, cliente_id, items, subtotal, descuento, iva, total) -> int:
    """Crea la venta en estado ABIERTA con su detalle, en una sola transaccion."""
    with _tx() as cur:
        cur.execute("""INSERT INTO ventas (turno_id, cliente_id, sucursal_id, fecha, subtotal,
                                           descuento, iva, total, estado)
                       VALUES (%s, %s, %s, NOW(), %s, %s, %s, %s, 'ABIERTA')""",
                    (turno_id, cliente_id, sucursal_id, subtotal, descuento, iva, total))
        venta_id = cur.lastrowid
        cur.executemany("""INSERT INTO detalle_venta (venta_id, producto_id, cantidad,
                                                      precio_unitario, descuento, importe)
                           VALUES (%s, %s, %s, %s, %s, %s)""",
                        [(venta_id, i["producto_id"], i["cantidad"], i["precio_unitario"],
                          i.get("descuento", 0), i["importe"]) for i in items])
        return venta_id


def registrar_pago_y_cerrar(venta_id: int, metodo: str, monto: float, referencia: str | None = None) -> None:
    """Inserta el pago y marca la venta PAGADA, todo o nada."""
    with _tx() as cur:
        cur.execute("""UPDATE ventas SET estado = 'PAGADA'
                       WHERE venta_id = %s AND estado = 'ABIERTA'""", (venta_id,))
        if cur.rowcount == 0:
            raise ValueError(f"La venta {venta_id} no existe o no esta ABIERTA")
        cur.execute("""INSERT INTO pagos (venta_id, metodo, monto, referencia, fecha)
                       VALUES (%s, %s, %s, %s, NOW())""", (venta_id, metodo, monto, referencia))


def cancelar_venta(venta_id: int, motivo: str) -> None:
    with _tx() as cur:
        cur.execute("""UPDATE ventas SET estado = 'CANCELADA', motivo_cancelacion = %s
                       WHERE venta_id = %s AND estado = 'ABIERTA'""", (motivo[:60], venta_id))


def sumar_puntos(cliente_id: int, puntos: int) -> None:
    """Suma puntos y sube de nivel (nunca baja). MySQL evalua el SET en orden,
    asi que el CASE ya ve los puntos actualizados."""
    with _tx() as cur:
        cur.execute("""UPDATE cliente_identidad
                       SET puntos = puntos + %s,
                           nivel = CASE WHEN puntos >= 10000 THEN 'ORO'
                                        WHEN puntos >= 3000 AND nivel = 'BASICO' THEN 'PLATA'
                                        ELSE nivel END
                       WHERE cliente_id = %s""", (puntos, cliente_id))
