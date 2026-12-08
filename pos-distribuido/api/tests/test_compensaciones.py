"""Saga: si la compensación cancelar_venta falla porque MySQL no está, se encola y se reintenta sola.

Reproduce el hallazgo del día de integración (venta 15332): MySQL dejó de ser alcanzable a mitad de la venta,
la API devolvió el stock en PostgreSQL pero no pudo cancelar en MySQL, y la venta se quedó ABIERTA.
"""
from app import cola_compensaciones
from app.db import mysql_repo, pg_repo
from app.errores import BDNoDisponible
from test_venta import abrir_turno, vender


def _mysql_se_cae(*_args, **_kwargs):
    """Simula el corte de red: MySQL deja de responder justo en este paso y se queda caído."""
    mysql_repo.CAIDO = True
    raise BDNoDisponible("mysql")


def test_pago_falla_con_mysql_caido_y_la_cancelacion_se_reintenta(client, monkeypatch):
    t = abrir_turno(client)
    monkeypatch.setattr(mysql_repo, "registrar_pago_y_cerrar", _mysql_se_cae)

    r = vender(client, t, [{"producto_id": 5, "cantidad": 2}])
    assert r.status_code == 503
    venta_id = max(mysql_repo.ventas)

    # Lo que pasó el día de integración: stock devuelto en PG, pero la venta sigue ABIERTA en MySQL...
    assert pg_repo.inventario[(1, 5)]["existencia"] == 100
    assert mysql_repo.ventas[venta_id]["estado"] == "ABIERTA"
    # ...pero ahora la cancelación quedó pendiente en vez de perderse
    assert cola_compensaciones.pendientes() == 1

    # Mientras MySQL siga caído, el reintento no la pierde
    assert cola_compensaciones.procesar_una_vez(mysql_repo) == 0
    assert cola_compensaciones.pendientes() == 1

    # Vuelve MySQL: el reintento termina la saga
    mysql_repo.CAIDO = False
    assert cola_compensaciones.procesar_una_vez(mysql_repo) == 1
    assert mysql_repo.ventas[venta_id]["estado"] == "CANCELADA"
    assert mysql_repo.ventas[venta_id]["motivo"] == "PAGO_FALLIDO"
    assert cola_compensaciones.pendientes() == 0


def test_postgres_y_mysql_caidos_la_venta_no_queda_abierta(client, monkeypatch):
    t = abrir_turno(client)

    def pg_cae_y_mysql_tambien(*_args, **_kwargs):
        mysql_repo.CAIDO = True
        raise BDNoDisponible("postgres")

    monkeypatch.setattr(pg_repo, "descontar_stock", pg_cae_y_mysql_tambien)

    r = vender(client, t, [{"producto_id": 5, "cantidad": 1}])
    assert r.status_code == 503
    venta_id = max(mysql_repo.ventas)
    assert cola_compensaciones.pendientes() == 1

    mysql_repo.CAIDO = False
    cola_compensaciones.procesar_una_vez(mysql_repo)
    assert mysql_repo.ventas[venta_id]["estado"] == "CANCELADA"
    assert mysql_repo.ventas[venta_id]["motivo"] == "INVENTARIO_NO_DISPONIBLE"


def test_si_mysql_esta_arriba_no_se_encola_nada(client):
    pg_repo.inventario[(1, 5)]["existencia"] = 1
    t = abrir_turno(client)
    r = vender(client, t, [{"producto_id": 5, "cantidad": 3}])
    assert r.status_code == 409                       # sin stock: cancelación inmediata, como antes
    assert cola_compensaciones.pendientes() == 0
