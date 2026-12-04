"""Verifica el repo REAL de PostgreSQL contra la base de datos de verdad.

Correr desde la carpeta api/ (con pg-primary arriba y datos cargados):
    python -m scripts.probar_pg_real

Deja el inventario como estaba: todo lo que descuenta lo devuelve (los movimientos de prueba quedan
registrados con venta_id = -1 para distinguirlos).
"""
import sys
import threading

import psycopg

from app.db import pg_repo

SUC = 5          # sucursal de prueba
VENTA_PRUEBA = -1
ok_total = 0


def check(cond, msg):
    global ok_total
    print(("  OK   " if cond else "  FALLA ") + msg)
    if not cond:
        sys.exit(1)
    ok_total += 1


def existencia(pid):
    with pg_repo._con() as conn:
        return conn.execute("SELECT existencia FROM inventario WHERE sucursal_id=%s AND producto_id=%s",
                            (SUC, pid)).fetchone()["existencia"]


pg_repo.pool.open(wait=True, timeout=15)
print(f"Conectado a PostgreSQL en: {pg_repo.servidor_actual()}   (hosts configurados: {pg_repo.HOSTS})")

print("\n1) Conexión y precios")
check(pg_repo.ping(), "ping")
p = pg_repo.precios([1, 2, 3])
check(len(p) == 3 and all("precio" in v for v in p.values()), f"precios de 3 productos: {p[1]}")

print("\n2) Descontar y devolver")
antes = existencia(2)
pg_repo.descontar_stock(SUC, VENTA_PRUEBA, [{"producto_id": 2, "cantidad": 2}])
check(existencia(2) == antes - 2, f"descontó 2 ({antes} → {antes - 2})")
pg_repo.devolver_stock(SUC, VENTA_PRUEBA, [{"producto_id": 2, "cantidad": 2}])
check(existencia(2) == antes, "devolvió 2")

print("\n3) Atomicidad: si un producto no alcanza, no se descuenta NINGUNO")
a3, a2 = existencia(3), existencia(2)
try:
    pg_repo.descontar_stock(SUC, VENTA_PRUEBA, [{"producto_id": 3, "cantidad": 1},
                                                {"producto_id": 2, "cantidad": a2 + 1}])
    check(False, "debió lanzar StockInsuficiente")
except pg_repo.StockInsuficiente as e:
    check(e.producto_id == 2, "lanzó StockInsuficiente(2)")
check(existencia(3) == a3, "el producto 3 NO se descontó (rollback)")

print("\n4) Concurrencia: 20 hilos venden 1 pieza del mismo producto al mismo tiempo")
a4 = existencia(4)
errores = []
def vender_uno():
    try:
        pg_repo.descontar_stock(SUC, VENTA_PRUEBA, [{"producto_id": 4, "cantidad": 1}])
    except Exception as e:  # noqa: BLE001
        errores.append(e)
hilos = [threading.Thread(target=vender_uno) for _ in range(20)]
[h.start() for h in hilos]; [h.join() for h in hilos]
check(not errores and existencia(4) == a4 - 20, f"existencia exacta: {a4} → {existencia(4)} (sin ventas perdidas)")
pg_repo.devolver_stock(SUC, VENTA_PRUEBA, [{"producto_id": 4, "cantidad": 20}])

print("\n5) Fragmentación horizontal: partition pruning")
with pg_repo._con() as conn:
    plan = "\n".join(r["QUERY PLAN"] for r in conn.execute(
        "EXPLAIN SELECT * FROM inventario WHERE sucursal_id = 3 AND producto_id = 10").fetchall())
    frag = conn.execute("SELECT tableoid::regclass::text AS f, count(*) AS n FROM inventario GROUP BY 1 ORDER BY 1"
                        ).fetchall()
print("   " + plan.replace("\n", "\n   "))
check("inventario_s3" in plan and "inventario_s1" not in plan, "el plan solo lee inventario_s3")
print("   filas por fragmento:", {f["f"]: f["n"] for f in frag})

print("\n6) Mínimo privilegio: pos_app no puede borrar")
try:
    with pg_repo._con() as conn:
        conn.execute("DELETE FROM movimientos_inventario WHERE venta_id = -999")
    check(False, "pos_app pudo hacer DELETE")
except psycopg.errors.InsufficientPrivilege:
    check(True, "DELETE rechazado (permission denied)")

print(f"\nTodo bien: {ok_total} verificaciones OK")
pg_repo.cerrar()
