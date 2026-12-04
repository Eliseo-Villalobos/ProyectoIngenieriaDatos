"""
datagen/gen_mongo.py — Carga ~71,000 documentos en pos_docs (Persona 3).

| Colección          | Documentos                                   |
|--------------------|----------------------------------------------|
| catalogo_productos | 2,000                                        |
| promociones        | 100                                          |
| tickets            | 15,000 (mismas ventas que MySQL)             |
| eventos            | 48,000 (3 por venta + apertura/cierre turno) |
| resenas            | 5,000                                        |
| alertas_inventario | 1,000                                        |

Uso (desde la carpeta del proyecto, con el venv activado):
    python datagen\\gen_mongo.py            # carga (si ya hay datos, avisa y se detiene)
    python datagen\\gen_mongo.py --reset    # borra el contenido de las 6 colecciones y vuelve a cargar

Lee PC1_IP / PC2_IP / MONGO_ADMIN_PASSWORD de las variables de entorno o de infra/.env.
Se conecta a los DOS mongos, así que funciona aunque uno esté caído.
"""
import argparse
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

from faker import Faker
from pymongo import MongoClient
from pymongo.errors import BulkWriteError

from common import (SEED, N_PRODUCTOS, N_SUCURSALES, N_CLIENTES, N_PROVEEDORES, CATEGORIAS,
                    producto_base, generar_ventas, generar_turnos, rnd)

COLECCIONES = ["catalogo_productos", "promociones", "tickets", "eventos", "resenas", "alertas_inventario"]


# ---------------------------------------------------------------- configuración
def cargar_env():
    """Carga infra/.env sin dependencias extra (las variables ya definidas tienen prioridad)."""
    env = Path(__file__).resolve().parent.parent / "infra" / ".env"
    if env.exists():
        for linea in env.read_text(encoding="utf-8").splitlines():
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                k, v = linea.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def conectar():
    cargar_env()
    faltan = [k for k in ("PC1_IP", "PC2_IP", "MONGO_ADMIN_PASSWORD") if k not in os.environ]
    if faltan:
        sys.exit(f"Faltan variables: {faltan}. Copia infra/.env.example a infra/.env y llénalo.")
    uri = (f"mongodb://admin:{os.environ['MONGO_ADMIN_PASSWORD']}@{os.environ['PC1_IP']}:27017,"
           f"{os.environ['PC2_IP']}:27017/?authSource=admin")
    cli = MongoClient(uri, serverSelectionTimeoutMS=5000, w="majority")
    cli.admin.command("ping")
    return cli


def lotes(col, docs, n=5000):
    """insert_many por bloques; ignora duplicados (por si se corre dos veces)."""
    buf, total = [], 0

    def vaciar():
        nonlocal total
        try:
            total += len(col.insert_many(buf, ordered=False).inserted_ids)
        except BulkWriteError as e:
            total += e.details.get("nInserted", 0)

    for d in docs:
        buf.append(d)
        if len(buf) == n:
            vaciar(); buf = []
    if buf:
        vaciar()
    print(f"  {col.name:<20} +{total:,}")


# ---------------------------------------------------------------- generadores
fake = Faker("es_MX")
Faker.seed(SEED)


def gen_catalogo():
    r = rnd(10)
    atributos = {
        "Abarrotes":   lambda: {"contenido_g": r.choice([250, 500, 1000]), "perecedero": r.random() < 0.4},
        "Bebidas":     lambda: {"volumen_ml": r.choice([355, 600, 1000, 2000]), "retornable": r.random() < 0.3},
        "Limpieza":    lambda: {"presentacion": r.choice(["líquido", "polvo", "gel"]), "litros": r.choice([0.5, 1, 5])},
        "Electrónica": lambda: {"voltaje": "127V", "garantia_meses": r.choice([6, 12, 24])},
        "Papelería":   lambda: {"piezas": r.choice([1, 12, 50, 100])},
        "Ferretería":  lambda: {"material": r.choice(["acero", "aluminio", "PVC"]), "medida": f"{r.randint(1, 30)} cm"},
        "Farmacia":    lambda: {"requiere_receta": r.random() < 0.2, "caducidad_meses": r.choice([12, 18, 24])},
        "Ropa":        lambda: {"talla": r.choice(["CH", "M", "G", "XG"]), "color": fake.color_name()},
    }
    for pid in range(1, N_PRODUCTOS + 1):
        p = producto_base(pid)
        yield {"_id": pid, "sku": p["sku"], "nombre": p["nombre"], "categoria": p["categoria"],
               "marca": p["marca"], "precio_lista": p["precio"], "proveedor_id": p["proveedor_id"],
               "descripcion": fake.sentence(nb_words=12), "atributos": atributos[p["categoria"]](),
               "tags": fake.words(nb=3), "activo": True}


def gen_promociones():
    """100 promociones vigentes todo diciembre 2026, cada una con 5–20 productos."""
    r = rnd(11)
    inicio, fin = datetime(2026, 12, 1), datetime(2026, 12, 31, 23, 59, 59)
    for i in range(1, 101):
        cat = r.choice(CATEGORIAS)
        yield {"_id": i, "nombre": f"Promo {cat} #{i}", "tipo": "PORCENTAJE",
               "valor": r.choice([5, 10, 15, 20, 25, 30]),          # % de descuento
               "producto_ids": sorted(r.sample(range(1, N_PRODUCTOS + 1), r.randint(5, 20))),
               "sucursales": sorted(r.sample(range(1, N_SUCURSALES + 1), r.randint(1, N_SUCURSALES))),
               "inicio": inicio, "fin": fin, "activa": True}


def gen_tickets_y_eventos(ventas):
    tickets, eventos = [], []
    for v in ventas:
        tickets.append({"_id": v["venta_id"], "sucursal_id": v["sucursal_id"], "turno_id": v["turno_id"],
                        "empleado_id": v["empleado_id"], "cliente_id": v["cliente_id"], "fecha": v["fecha"],
                        "items": v["items"], "subtotal": v["subtotal"], "descuento": v["descuento"],
                        "iva": v["iva"], "total": v["total"], "metodo_pago": v["metodo_pago"],
                        "referencia": v["referencia"]})
        for k, tipo in enumerate(["VENTA_INICIADA", "STOCK_DESCONTADO", "VENTA_COMPLETADA"]):
            eventos.append({"tipo": tipo, "venta_id": v["venta_id"], "sucursal_id": v["sucursal_id"],
                            "fecha": v["fecha"] + timedelta(seconds=k)})
    for t in generar_turnos():
        base = {"turno_id": t["turno_id"], "sucursal_id": t["sucursal_id"], "empleado_id": t["empleado_id"]}
        eventos.append({"tipo": "TURNO_ABIERTO", **base, "fecha": t["apertura"]})
        eventos.append({"tipo": "TURNO_CERRADO", **base, "fecha": t["cierre"]})
    return tickets, eventos


def gen_resenas(ventas):
    """5,000 reseñas sobre productos de ventas históricas."""
    r = rnd(12)
    comentarios = ["Excelente producto", "Buena calidad", "Cumple lo prometido", "Regular",
                   "Llegó dañado", "Muy caro para lo que es", "Lo volvería a comprar", "No me gustó"]
    for i in range(1, 5001):
        v = ventas[r.randrange(len(ventas))]
        it = r.choice(v["items"])
        cal = r.choices([1, 2, 3, 4, 5], weights=[5, 8, 17, 35, 35])[0]
        yield {"_id": i, "venta_id": v["venta_id"], "producto_id": it["producto_id"],
               "sucursal_id": v["sucursal_id"],
               "cliente_id": v["cliente_id"] or r.randint(1, N_CLIENTES),
               "calificacion": cal, "comentario": r.choice(comentarios),
               "fecha": v["fecha"] + timedelta(days=r.randint(1, 10))}


def gen_alertas():
    """1,000 alertas de inventario bajo (como las que crea reabasto_service)."""
    r = rnd(13)
    for i in range(1, 1001):
        pid = r.randint(1, N_PRODUCTOS)
        minimo = r.choice([10, 15, 20, 30])
        fecha = datetime(2026, 1, 1) + timedelta(minutes=r.randint(0, 60 * 24 * 330))
        yield {"_id": i, "sucursal_id": r.randint(1, N_SUCURSALES), "producto_id": pid,
               "proveedor_id": (pid % N_PROVEEDORES) + 1, "existencia": r.randint(0, minimo - 1),
               "stock_minimo": minimo, "cantidad_pedida": minimo * 3,
               "atendida": r.random() < 0.85, "fecha": fecha}


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="vacía las 6 colecciones antes de cargar")
    args = ap.parse_args()

    cli = conectar()
    db = cli.pos_docs
    if args.reset:
        # delete_many (no drop) para NO perder la configuración de sharding ni los índices
        for c in COLECCIONES:
            print(f"  vaciando {c}: {db[c].delete_many({}).deleted_count:,}")
    elif db.tickets.estimated_document_count() > 0:
        sys.exit("pos_docs ya tiene datos. Usa --reset para recargar.")

    print("Generando ventas compartidas (common.py)...")
    ventas = list(generar_ventas())
    tickets, eventos = gen_tickets_y_eventos(ventas)

    print("Insertando:")
    lotes(db.catalogo_productos, gen_catalogo())
    lotes(db.promociones, gen_promociones())
    lotes(db.tickets, tickets)
    lotes(db.eventos, eventos)
    lotes(db.resenas, gen_resenas(ventas))
    lotes(db.alertas_inventario, gen_alertas())

    conteos = {c: db[c].count_documents({}) for c in COLECCIONES}
    print("\nConteos:", conteos)
    print(f"TOTAL: {sum(conteos.values()):,} documentos")


if __name__ == "__main__":
    main()
