"""Carga los datos historicos de MySQL (pos_ventas) en el PRIMARIO.

    python datagen/gen_mysql.py                 # usa PC1_IP:3306 de infra/.env
    python datagen/gen_mysql.py --host 127.0.0.1 --port 3306
    python datagen/gen_mysql.py --limpiar       # vacia las tablas antes de cargar

Volumen: ~92,000 registros en 7 tablas. Tarda menos de un minuto en red local.
La replica recibe todo sola por replicacion.
"""
import argparse
import string
import sys
import time

import pymysql
from faker import Faker

from common import (SEED, N_EMPLEADOS, N_CLIENTES, sucursal_de_empleado, generar_turnos,
                    generar_ventas, rnd, leer_env)

TABLAS = ["pagos", "detalle_venta", "ventas", "turnos_caja", "cliente_contacto",
          "cliente_identidad", "empleados"]


def rfc_aleatorio(r, fecha):
    letras = "".join(r.choice(string.ascii_uppercase) for _ in range(4))
    homoclave = "".join(r.choice(string.ascii_uppercase + string.digits) for _ in range(3))
    return f"{letras}{fecha:%y%m%d}{homoclave}"


def main():
    cfg = leer_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=cfg.get("PC1_IP"))
    ap.add_argument("--port", type=int, default=3306)
    ap.add_argument("--limpiar", action="store_true", help="vacia las 7 tablas antes de cargar")
    args = ap.parse_args()

    conn = pymysql.connect(host=args.host, port=args.port, user="root",
                           password=cfg["MYSQL_ROOT_PASSWORD"], database="pos_ventas",
                           charset="utf8mb4", autocommit=False, connect_timeout=5)
    cur = conn.cursor()

    cur.execute("SELECT @@global.super_read_only")
    if cur.fetchone()[0] == 1:
        sys.exit(f"{args.host}:{args.port} es una REPLICA (solo lectura). Carga los datos en el primario.")

    cur.execute("SELECT COUNT(*) FROM ventas")
    if cur.fetchone()[0] and not args.limpiar:
        sys.exit("pos_ventas ya tiene datos. Usa --limpiar para borrarlos y cargar de nuevo.")

    t0 = time.perf_counter()
    if args.limpiar:
        print("Vaciando tablas...")
        cur.execute("SET FOREIGN_KEY_CHECKS = 0")
        for t in TABLAS:
            cur.execute(f"TRUNCATE TABLE {t}")
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")
        conn.commit()

    def lote(nombre, sql, filas, n=2000):
        for i in range(0, len(filas), n):
            cur.executemany(sql, filas[i:i + n])
            conn.commit()
        print(f"  {nombre:<18} {len(filas):>7,}")

    fake = Faker("es_MX")
    Faker.seed(SEED)
    r = rnd(1)

    print(f"Cargando en {args.host}:{args.port} ...")
    lote("empleados", "INSERT INTO empleados VALUES (%s,%s,%s,%s,TRUE)",
         [(e, fake.name()[:120], r.choice(["CAJERO"] * 8 + ["SUPERVISOR", "GERENTE"]),
           sucursal_de_empleado(e)) for e in range(1, N_EMPLEADOS + 1)])

    identidad, contacto = [], []
    for c in range(1, N_CLIENTES + 1):
        registro = fake.date_between("-5y", "-30d")
        identidad.append((c, fake.first_name()[:80], f"{fake.last_name()} {fake.last_name()}"[:120],
                          rfc_aleatorio(r, registro), registro,
                          r.choice(["BASICO"] * 6 + ["PLATA"] * 3 + ["ORO"]), r.randint(0, 5000)))
        contacto.append((c, fake.unique.email()[:150], fake.phone_number()[:25],
                         fake.street_address()[:150], fake.city()[:80], f"{r.randint(1000, 99999):05d}"))
    lote("cliente_identidad", "INSERT INTO cliente_identidad VALUES (%s,%s,%s,%s,%s,%s,%s)", identidad)
    lote("cliente_contacto", "INSERT INTO cliente_contacto VALUES (%s,%s,%s,%s,%s,%s)", contacto)

    lote("turnos_caja", "INSERT INTO turnos_caja VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
         [(t["turno_id"], t["empleado_id"], t["sucursal_id"], t["caja_num"], t["apertura"],
           t["cierre"], 1000, None) for t in generar_turnos()])

    ventas, detalles, pagos = [], [], []
    for v in generar_ventas():
        ventas.append((v["venta_id"], v["turno_id"], v["cliente_id"], v["sucursal_id"], v["fecha"],
                       v["subtotal"], v["descuento"], v["iva"], v["total"], "PAGADA", None))
        for it in v["items"]:
            detalles.append((v["venta_id"], it["producto_id"], it["cantidad"], it["precio_unitario"],
                             it["descuento"], it["importe"]))
        pagos.append((v["venta_id"], v["metodo_pago"], v["total"], v["referencia"], v["fecha"]))
    lote("ventas", "INSERT INTO ventas VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", ventas)
    lote("detalle_venta", "INSERT INTO detalle_venta (venta_id, producto_id, cantidad, precio_unitario, "
         "descuento, importe) VALUES (%s,%s,%s,%s,%s,%s)", detalles)
    lote("pagos", "INSERT INTO pagos (venta_id, metodo, monto, referencia, fecha) "
         "VALUES (%s,%s,%s,%s,%s)", pagos)

    # Total vendido por turno historico
    cur.execute("""UPDATE turnos_caja t JOIN (SELECT turno_id, SUM(total) s FROM ventas
                   WHERE estado = 'PAGADA' GROUP BY turno_id) v USING (turno_id)
                   SET t.total_vendido = v.s""")
    conn.commit()

    total = 0
    print("\nConteos finales:")
    for t in reversed(TABLAS):
        cur.execute(f"SELECT COUNT(*) FROM {t}")
        n = cur.fetchone()[0]
        total += n
        print(f"  {t:<18} {n:>7,}")
    print(f"  {'TOTAL':<18} {total:>7,}   ({time.perf_counter() - t0:.1f} s)")
    conn.close()


if __name__ == "__main__":
    main()
