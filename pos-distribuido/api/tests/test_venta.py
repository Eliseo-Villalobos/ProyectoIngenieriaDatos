"""Pruebas del proceso de venta con repos FALSOS (no necesitan ninguna base de datos).

Correr desde la carpeta api/:   python -m pytest -v
"""
from app import cola_reintentos
from app.db import mongo_repo, mysql_repo, pg_repo
from app.db.fake import precio_fake


def abrir_turno(client, sucursal_id=1):
    # El empleado N (1..5) pertenece a la sucursal N: regla ((empleado-1) % 5) + 1 del contrato
    r = client.post("/turnos", json={"empleado_id": sucursal_id, "sucursal_id": sucursal_id, "caja_num": 1})
    assert r.status_code == 200
    return r.json()["turno_id"]


def vender(client, turno_id, items, sucursal_id=1, cliente_id=None):
    return client.post("/ventas", json={"turno_id": turno_id, "sucursal_id": sucursal_id,
                                        "cliente_id": cliente_id, "metodo_pago": "TARJETA", "items": items})


# ------------------------------------------------------------------ camino feliz
def test_health(client):
    assert client.get("/health").json() == {"mysql": True, "postgres": True, "mongo": True}


def test_venta_completa_toca_las_tres_bd(client):
    t = abrir_turno(client)
    r = vender(client, t, [{"producto_id": 7, "cantidad": 2}, {"producto_id": 10, "cantidad": 1},
                           {"producto_id": 7, "cantidad": 1}], cliente_id=25)
    assert r.status_code == 200, r.text
    ticket = r.json()

    # Totales: producto 7 sin promo (x3), producto 10 con 10% de descuento (x1)
    p7, p10 = precio_fake(7), precio_fake(10)
    subtotal = round(p7 * 3 + p10, 2)
    descuento = round(p10 * 0.10, 2)
    assert ticket["subtotal"] == subtotal
    assert ticket["descuento"] == descuento
    assert ticket["iva"] == round((subtotal - descuento) * 0.16, 2)
    assert ticket["total"] == round(subtotal - descuento + ticket["iva"], 2)
    assert [i["cantidad"] for i in ticket["items"]] == [3, 1]          # el 7 repetido se juntó

    venta_id = ticket["_id"]
    assert mysql_repo.ventas[venta_id]["estado"] == "PAGADA"            # MySQL
    assert pg_repo.inventario[(1, 7)]["existencia"] == 97                # PostgreSQL
    assert venta_id in mongo_repo.tickets                                # Mongo
    tipos = [e["tipo"] for e in mongo_repo.eventos]
    assert {"TURNO_ABIERTO", "VENTA_INICIADA", "VENTA_COMPLETADA"} <= set(tipos)
    assert mysql_repo.puntos[25] == int(ticket["total"] // 10)


def test_cerrar_turno(client):
    t = abrir_turno(client)
    vender(client, t, [{"producto_id": 1, "cantidad": 1}])
    r = client.post(f"/turnos/{t}/cerrar")
    assert r.status_code == 200 and r.json()["ventas"] == 1
    assert client.post(f"/turnos/{t}/cerrar").status_code == 409          # ya cerrado
    assert vender(client, t, [{"producto_id": 1, "cantidad": 1}]).status_code == 409


# ------------------------------------------------------------------ reglas de negocio
def test_sin_stock_cancela_la_venta_y_no_toca_inventario(client):
    pg_repo.inventario[(1, 5)]["existencia"] = 1
    t = abrir_turno(client)
    r = vender(client, t, [{"producto_id": 4, "cantidad": 2}, {"producto_id": 5, "cantidad": 3}])
    assert r.status_code == 409
    venta = list(mysql_repo.ventas.values())[-1]
    assert venta["estado"] == "CANCELADA" and venta["motivo"] == "SIN_STOCK"
    assert pg_repo.inventario[(1, 4)]["existencia"] == 100               # atomicidad: no se descontó nada


def test_reabasto_automatico(client):
    pg_repo.inventario[(2, 3)]["existencia"] = 21                         # mínimo = 20
    t = abrir_turno(client, sucursal_id=2)
    r = vender(client, t, [{"producto_id": 3, "cantidad": 5}], sucursal_id=2)
    assert r.status_code == 200
    assert len(r.json()["compras_generadas"]) == 1
    assert pg_repo.inventario[(2, 3)]["existencia"] == 20 * 5             # se repuso a 5x el mínimo
    assert mongo_repo.alertas and mongo_repo.alertas[0]["tipo"] == "STOCK_BAJO"


def test_producto_inexistente(client):
    t = abrir_turno(client)
    assert vender(client, t, [{"producto_id": 99999, "cantidad": 1}]).status_code == 404


def test_validacion_de_entrada(client):
    t = abrir_turno(client)
    assert vender(client, t, [{"producto_id": 1, "cantidad": 0}]).status_code == 422
    assert vender(client, t, []).status_code == 422


def test_turno_con_empleado_invalido_responde_400(client):
    """El repo lanza ValueError y main.py lo convierte en 400 (antes salía como 500)."""
    otra_sucursal = client.post("/turnos", json={"empleado_id": 1, "sucursal_id": 2, "caja_num": 1})
    assert otra_sucursal.status_code == 400
    assert "no pertenece" in otra_sucursal.json()["detail"]
    inexistente = client.post("/turnos", json={"empleado_id": 9999, "sucursal_id": 1, "caja_num": 1})
    assert inexistente.status_code == 400


# ------------------------------------------------------------------ fallas (saga)
def test_postgres_caido_responde_503_y_cancela(client):
    t = abrir_turno(client)
    pg_repo.CAIDO = True
    r = vender(client, t, [{"producto_id": 1, "cantidad": 1}])
    assert r.status_code == 503
    venta = list(mysql_repo.ventas.values())[-1]
    assert venta["estado"] == "CANCELADA" and venta["motivo"] == "INVENTARIO_NO_DISPONIBLE"


def test_mysql_caido_responde_503(client):
    t = abrir_turno(client)
    mysql_repo.CAIDO = True
    assert vender(client, t, [{"producto_id": 1, "cantidad": 1}]).status_code == 503
    assert client.post("/turnos", json={"empleado_id": 1, "sucursal_id": 1, "caja_num": 1}).status_code == 503


def test_pago_fallido_devuelve_stock(client):
    t = abrir_turno(client)
    mysql_repo.FALLAR_PAGO = True
    r = vender(client, t, [{"producto_id": 8, "cantidad": 4}])
    assert r.status_code == 500
    assert pg_repo.inventario[(1, 8)]["existencia"] == 100               # se devolvió
    tipos = [m["tipo"] for m in pg_repo.movimientos]
    assert tipos == ["VENTA", "DEVOLUCION"]


def test_mongo_caido_la_venta_sigue_y_la_cola_se_vacia_al_volver(client):
    t = abrir_turno(client)
    mongo_repo.CAIDO = True
    r = vender(client, t, [{"producto_id": 2, "cantidad": 1}])
    assert r.status_code == 200
    ticket = r.json()
    assert ticket["fuente_precios"] == "postgres"                         # usó el respaldo
    assert ticket["_id"] not in mongo_repo.tickets
    assert cola_reintentos.pendientes() >= 3                              # evento(s) + ticket

    # Mientras sigue caído, procesar la cola no pierde nada
    cola_reintentos.procesar_una_vez(mongo_repo)
    assert cola_reintentos.pendientes() >= 3

    # Mongo vuelve
    mongo_repo.CAIDO = False
    cola_reintentos.procesar_una_vez(mongo_repo)
    assert cola_reintentos.pendientes() == 0
    assert ticket["_id"] in mongo_repo.tickets
    # La fecha sobrevivió al viaje por el archivo JSON como datetime, no como texto
    assert type(mongo_repo.tickets[ticket["_id"]]["fecha"]).__name__ == "datetime"


def test_dato_invalido_en_la_cola_no_bloquea_a_los_demas(client):
    cola_reintentos.encolar("funcion_que_no_existe", {"x": 1})
    cola_reintentos.encolar("guardar_resena", {"venta_id": 1, "calificacion": 5})
    cola_reintentos.procesar_una_vez(mongo_repo)
    assert cola_reintentos.pendientes() == 0
    assert len(mongo_repo.resenas) == 1


def test_metricas(client):
    t = abrir_turno(client)
    vender(client, t, [{"producto_id": 1, "cantidad": 1}])
    texto = client.get("/metrics/").text
    assert 'pos_ventas_total{resultado="ok"}' in texto
    assert "pos_db_latencia_segundos_bucket" in texto
