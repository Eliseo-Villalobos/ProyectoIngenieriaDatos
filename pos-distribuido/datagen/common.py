"""
datagen/common.py — Datos compartidos por los 3 generadores (Persona 3).

Con la misma semilla, gen_mysql.py, gen_postgres.py y gen_mongo.py producen EXACTAMENTE
las mismas ventas, turnos y productos, así que los IDs coinciden en MySQL, PostgreSQL y MongoDB.

⚠️ NO cambiar nada de este archivo después de que los otros dos lo usen: si cambia la semilla
   o el orden de las llamadas a random, los datos dejan de coincidir entre bases.
"""
import random
from datetime import datetime, timedelta

SEED = 2026
N_SUCURSALES, N_PRODUCTOS, N_CLIENTES = 5, 2000, 8000
N_EMPLEADOS, N_PROVEEDORES, N_TURNOS, N_VENTAS = 150, 100, 1500, 15000
INICIO = datetime(2026, 1, 1, 8, 0)

SUCURSALES = [(1, "Centro", "CENTRO", "CDMX"), (2, "Norte", "NORTE", "Monterrey"),
              (3, "Occidente", "OCCIDENTE", "Guadalajara"), (4, "Sur", "SUR", "Oaxaca"),
              (5, "Bajío", "CENTRO", "León")]
CATEGORIAS = ["Abarrotes", "Bebidas", "Limpieza", "Electrónica", "Papelería", "Ferretería", "Farmacia", "Ropa"]
METODOS = ["EFECTIVO"] * 5 + ["TARJETA"] * 4 + ["TRANSFERENCIA"]


def rnd(n: int) -> random.Random:
    """Generador aleatorio propio para cada uso (n distinto → secuencia distinta, pero reproducible)."""
    return random.Random(SEED + n)


def sucursal_de_empleado(empleado_id: int) -> int:
    return ((empleado_id - 1) % N_SUCURSALES) + 1


def empleado_de_turno(turno_id: int) -> int:
    return ((turno_id - 1) % N_EMPLEADOS) + 1


def producto_base(pid: int) -> dict:
    r = random.Random(SEED * 100000 + pid)
    cat = CATEGORIAS[pid % len(CATEGORIAS)]
    precio = round(r.uniform(8, 2500), 2)
    return {"producto_id": pid, "sku": f"SKU-{pid:06d}", "nombre": f"{cat} artículo {pid}",
            "categoria": cat, "marca": r.choice(["Acme", "Norteña", "Sol", "Max", "Prisma", "Delta"]),
            "precio": precio, "costo": round(precio * r.uniform(0.55, 0.8), 2),
            "proveedor_id": (pid % N_PROVEEDORES) + 1}


def generar_turnos():
    for t in range(1, N_TURNOS + 1):
        e = empleado_de_turno(t)
        apertura = INICIO + timedelta(hours=8 * (t - 1) // 5)
        yield {"turno_id": t, "empleado_id": e, "sucursal_id": sucursal_de_empleado(e),
               "caja_num": (t % 4) + 1, "apertura": apertura, "cierre": apertura + timedelta(hours=8)}


def generar_ventas():
    """Siempre produce las mismas 15,000 ventas (≈3 renglones c/u)."""
    r = rnd(2)
    turnos = {t["turno_id"]: t for t in generar_turnos()}
    for venta_id in range(1, N_VENTAS + 1):
        t = turnos[r.randint(1, N_TURNOS)]
        items = []
        for pid in r.sample(range(1, N_PRODUCTOS + 1), r.randint(1, 5)):
            precio, cant = producto_base(pid)["precio"], r.randint(1, 4)
            items.append({"producto_id": pid, "cantidad": cant, "precio_unitario": precio,
                          "descuento": 0.0, "importe": round(precio * cant, 2)})
        subtotal = round(sum(i["importe"] for i in items), 2)
        iva = round(subtotal * 0.16, 2)
        yield {"venta_id": venta_id, "turno_id": t["turno_id"], "sucursal_id": t["sucursal_id"],
               "empleado_id": t["empleado_id"],
               "cliente_id": r.randint(1, N_CLIENTES) if r.random() < 0.6 else None,
               "fecha": t["apertura"] + timedelta(minutes=r.randint(0, 479)),
               "items": items, "subtotal": subtotal, "descuento": 0.0, "iva": iva,
               "total": round(subtotal + iva, 2), "metodo_pago": r.choice(METODOS),
               "referencia": f"REF{venta_id:08d}"}


if __name__ == "__main__":
    # Prueba rápida: python datagen/common.py  → los 3 deben ver los mismos números.
    v = list(generar_ventas())
    print("ventas:", len(v), "| renglones:", sum(len(x["items"]) for x in v),
          "| venta 1:", v[0]["sucursal_id"], v[0]["total"], "| venta 15000:", v[-1]["total"])


def leer_env() -> dict:
    """Lee infra/.env (o el archivo en POS_ENV_FILE) sin dependencias extra. Lo usa gen_mysql.py."""
    import os
    from pathlib import Path
    ruta = Path(os.environ.get("POS_ENV_FILE") or Path(__file__).resolve().parents[1] / "infra" / ".env")
    if not ruta.exists():
        raise SystemExit(f"No encuentro {ruta}. Copia infra/.env.example como infra/.env")
    cfg = {}
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, v = linea.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg
