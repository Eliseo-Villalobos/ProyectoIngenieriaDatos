"""Prueba mysql_repo.py contra el cluster real (o la prueba local), sin el resto de la API.

    cd api
    python pruebas/probar_mysql_repo.py

Recorre el flujo de caja completo: abrir turno, cliente, venta, pago, puntos,
cancelacion y cierre de turno. Al final dice que nodo uso (primario).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import mysql_repo as repo  # noqa: E402
from app.errores import BDNoDisponible  # noqa: E402


def paso(texto):
    print(f"\n-- {texto}")


try:
    paso(f"ping  (nodos configurados: {repo.HOSTS})")
    assert repo.ping(), "MySQL no responde"
    print("   ok, primario:", repo.nodo_actual())

    paso("abrir turno (empleado 1, sucursal 1, caja 1)")
    turno = repo.abrir_turno(1, 1, 1)
    print("   turno_id =", turno)
    print("  ", repo.turno_abierto(turno))

    paso("cliente 10 (fragmento cliente_identidad)")
    cli = repo.obtener_cliente(10)
    print("  ", cli)
    print("   contacto:", repo.obtener_contacto(10))

    paso("crear venta ABIERTA con 2 renglones")
    items = [{"producto_id": 5, "cantidad": 2, "precio_unitario": 100.0, "descuento": 0, "importe": 200.0},
             {"producto_id": 77, "cantidad": 1, "precio_unitario": 50.0, "descuento": 5.0, "importe": 45.0}]
    venta = repo.crear_venta(turno, 1, 10, items, 250.0, 5.0, 39.2, 284.2)
    print("   venta_id =", venta)

    paso("pagar y confirmar")
    repo.registrar_pago_y_cerrar(venta, "TARJETA", 284.2, "PRUEBA")
    try:
        repo.registrar_pago_y_cerrar(venta, "TARJETA", 284.2, "DOBLE")
        print("   ERROR: permitio pagar dos veces")
    except ValueError as e:
        print("   segundo pago rechazado correctamente:", e)

    paso("sumar puntos al cliente")
    antes = cli["puntos"]
    repo.sumar_puntos(10, 28)
    print(f"   puntos {antes} -> {repo.obtener_cliente(10)['puntos']}")

    paso("venta que se cancela (compensacion por falta de stock)")
    v2 = repo.crear_venta(turno, 1, None, items[:1], 200.0, 0, 32.0, 232.0)
    repo.cancelar_venta(v2, "SIN_STOCK")
    print("   venta", v2, "cancelada")

    paso("cerrar turno")
    print("  ", repo.cerrar_turno(turno))

    print(f"\nTODO BIEN. Nodo usado: {repo.nodo_actual()}")
except BDNoDisponible as e:
    sys.exit(f"\nBD NO DISPONIBLE: {e}")
