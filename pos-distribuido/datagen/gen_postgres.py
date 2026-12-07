"""Carga los datos historicos de PostgreSQL (pos_inventario) en el PRIMARIO — Persona 2.

    python datagen/gen_postgres.py                  # usa PC2_IP:5432 de infra/.env
    python datagen/gen_postgres.py --host 127.0.0.1 --port 5432
    python datagen/gen_postgres.py --limpiar        # vacia las 7 tablas antes de cargar
    python datagen/gen_postgres.py --simular        # NO se conecta: solo cuenta lo que insertaria

Volumen (~71,000 registros en 7 tablas):
    sucursales 5 | proveedores 100 | productos 2,000 | inventario 10,000 (5 x 2000)
    movimientos_inventario ~51,000 (uno por renglon de venta historica + uno por renglon de compra)
    compras_proveedor 2,000 | detalle_compra 6,000

Los ids salen de datagen/common.py (misma semilla que gen_mysql.py y gen_mongo.py), asi que
movimientos_inventario.venta_id apunta a las mismas ventas que existen en MySQL.
El standby de PC3 recibe todo solo por streaming replication: NO correr este script ahi.
"""
import argparse
import sys
import time
from datetime import timedelta

from faker import Faker

from common import (SEED, INICIO, N_SUCURSALES, N_PRODUCTOS, N_PROVEEDORES, SUCURSALES,
                    producto_base, generar_ventas, rnd, leer_env)

# Orden de borrado: primero las hijas. TRUNCATE ... CASCADE lo resolveria solo, pero asi queda explicito.
TABLAS = ["detalle_compra", "compras_proveedor", "movimientos_inventario", "inventario",
          "productos", "proveedores", "sucursales"]

N_COMPRAS = 2000
PRODUCTOS_POR_COMPRA = 3


def datos_proveedores():
    fake = Faker("es_MX")
    Faker.seed(SEED)
    r = rnd(3)
    for p in range(1, N_PROVEEDORES + 1):
        yield (p, fake.company()[:120], fake.rfc()[:13], fake.phone_number()[:20], r.randint(1, 7))


def datos_inventario():
    """(sucursal, producto, existencia, stock_minimo). Existencias holgadas para que el simulador venda."""
    r = rnd(4)
    for s in range(1, N_SUCURSALES + 1):
        for pid in range(1, N_PRODUCTOS + 1):
            yield (s, pid, r.randint(80, 600), r.choice([10, 20, 30]))


def datos_movimientos_venta():
    """Un movimiento 'VENTA' (cantidad negativa) por cada renglon de las 15,000 ventas historicas."""
    for v in generar_ventas():
        for it in v["items"]:
            yield (v["sucursal_id"], it["producto_id"], "VENTA", -it["cantidad"], v["venta_id"], None, v["fecha"])


def datos_compras(productos: dict):
    """Genera N_COMPRAS ordenes ya RECIBIDAS, cada una de UN proveedor con 3 de sus productos.

    Devuelve (compras, detalles, movimientos). En common.py el proveedor de un producto es
    (pid % N_PROVEEDORES) + 1, asi que cada proveedor surte 20 productos.
    """
    r = rnd(5)
    por_proveedor = {}
    for pid, p in productos.items():
        por_proveedor.setdefault(p["proveedor_id"], []).append(pid)

    compras, detalles, movimientos = [], [], []
    for compra_id in range(1, N_COMPRAS + 1):
        proveedor_id = r.randint(1, N_PROVEEDORES)
        sucursal_id = r.randint(1, N_SUCURSALES)
        fecha = INICIO + timedelta(minutes=r.randint(0, 330 * 24 * 60))
        total = 0.0
        for pid in sorted(r.sample(por_proveedor[proveedor_id], PRODUCTOS_POR_COMPRA)):
            cantidad = r.choice([50, 100, 150, 200])
            costo = productos[pid]["costo"]
            total += costo * cantidad
            detalles.append((compra_id, pid, cantidad, costo))
            movimientos.append((sucursal_id, pid, "COMPRA", cantidad, None, compra_id, fecha))
        compras.append((compra_id, proveedor_id, sucursal_id, fecha, "RECIBIDA", round(total, 2)))
    return compras, detalles, movimientos


def main():
    cfg = leer_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=cfg.get("PC2_IP"))
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--limpiar", action="store_true", help="vacia las 7 tablas antes de cargar")
    ap.add_argument("--simular", action="store_true", help="no se conecta; solo muestra los conteos")
    args = ap.parse_args()

    t0 = time.perf_counter()
    productos = {pid: producto_base(pid) for pid in range(1, N_PRODUCTOS + 1)}
    proveedores = list(datos_proveedores())
    inventario = list(datos_inventario())
    mov_venta = list(datos_movimientos_venta())
    compras, detalles, mov_compra = datos_compras(productos)

    conteos = {
        "sucursales": len(SUCURSALES), "proveedores": len(proveedores), "productos": len(productos),
        "inventario": len(inventario), "movimientos_inventario": len(mov_venta) + len(mov_compra),
        "compras_proveedor": len(compras), "detalle_compra": len(detalles),
    }

    if args.simular:
        for t, n in conteos.items():
            print(f"  {t:<24}{n:>8,}")
        print(f"  {'TOTAL':<24}{sum(conteos.values()):>8,}")
        return

    import psycopg  # solo hace falta si de verdad vamos a conectar

    dsn = (f"host={args.host} port={args.port} dbname=pos_inventario user=postgres "
           f"password={cfg['PG_SUPERUSER_PASSWORD']} connect_timeout=5 application_name=gen_postgres")
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_is_in_recovery()")
        if cur.fetchone()[0]:
            sys.exit(f"{args.host}:{args.port} es un STANDBY (solo lectura). Carga los datos en el primario.")

        cur.execute("SELECT count(*) FROM productos")
        if cur.fetchone()[0] and not args.limpiar:
            sys.exit("pos_inventario ya tiene datos. Usa --limpiar para borrarlos y cargar de nuevo.")

        if args.limpiar:
            print("Vaciando tablas...")
            # RESTART IDENTITY reinicia las secuencias (mov_id, compra_id) para que los ids empiecen en 1.
            cur.execute(f"TRUNCATE {', '.join(TABLAS)} RESTART IDENTITY CASCADE")

        print("sucursales, proveedores, productos...")
        cur.executemany("INSERT INTO sucursales VALUES (%s, %s, %s, %s)", SUCURSALES)
        cur.executemany("INSERT INTO proveedores VALUES (%s, %s, %s, %s, %s)", proveedores)
        cur.executemany("INSERT INTO productos VALUES (%s, %s, %s, %s, %s, %s)",
                        [(p["producto_id"], p["sku"], p["nombre"], p["precio"], p["costo"], p["proveedor_id"])
                         for p in productos.values()])

        # COPY es mucho mas rapido que INSERT fila por fila. PostgreSQL manda cada fila a su particion
        # (inventario_s1..s5) segun sucursal_id, sin que el script tenga que saberlo.
        print("inventario (COPY)...")
        with cur.copy("COPY inventario (sucursal_id, producto_id, existencia, stock_minimo) FROM STDIN") as cp:
            for fila in inventario:
                cp.write_row(fila)

        print("compras_proveedor y detalle_compra...")
        with cur.copy("COPY compras_proveedor (compra_id, proveedor_id, sucursal_id, fecha, estado, total) "
                      "FROM STDIN") as cp:
            for fila in compras:
                cp.write_row(fila)
        with cur.copy("COPY detalle_compra (compra_id, producto_id, cantidad, costo_unitario) FROM STDIN") as cp:
            for fila in detalles:
                cp.write_row(fila)

        print("movimientos_inventario (COPY)...")
        with cur.copy("COPY movimientos_inventario (sucursal_id, producto_id, tipo, cantidad, venta_id, "
                      "compra_id, fecha) FROM STDIN") as cp:
            for fila in mov_venta + mov_compra:
                cp.write_row(fila)

        # compra_id lo pusimos a mano: la secuencia SERIAL no se entero. Sin esto, la primera compra que
        # haga la API intentaria usar compra_id = 1 y chocaria con la llave primaria.
        cur.execute("SELECT setval('compras_proveedor_compra_id_seq', (SELECT max(compra_id) FROM compras_proveedor))")
        conn.commit()

        # Estadisticas frescas para que el planificador elija bien los planes (y el EXPLAIN de la demo).
        conn.autocommit = True
        cur.execute("ANALYZE")

        print("\nConteos reales en la base:")
        total = 0
        for t in reversed(TABLAS):
            cur.execute(f"SELECT count(*) FROM {t}")
            n = cur.fetchone()[0]
            total += n
            print(f"  {t:<24}{n:>8,}")
        print(f"  {'TOTAL':<24}{total:>8,}")

        print("\nFilas por fragmento de inventario:")
        cur.execute("SELECT tableoid::regclass, count(*) FROM inventario GROUP BY 1 ORDER BY 1")
        for frag, n in cur.fetchall():
            print(f"  {str(frag):<24}{n:>8,}")

    print(f"\nPostgreSQL listo en {time.perf_counter() - t0:.1f} s")


if __name__ == "__main__":
    main()
