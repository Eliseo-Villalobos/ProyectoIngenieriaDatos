"""Paso 8 del proceso de negocio: reabasto automático.

Toca: PostgreSQL (inventario, productos, proveedores, compras_proveedor, detalle_compra, movimientos)
      MongoDB (alertas_inventario, eventos)
"""
import logging
from collections import defaultdict

from app.db import pg_repo
from app.metrics import COMPRAS, medir
from app.services.comun import ahora, evento, mongo_seguro

log = logging.getLogger("pos.reabasto")


def revisar(sucursal_id: int, producto_ids: list[int]) -> list[int]:
    """Revisa si los productos vendidos quedaron bajo su mínimo y genera órdenes de compra.
    Una orden por proveedor. Si algo falla solo se registra: NUNCA tumba la venta (ya está cobrada)."""
    try:
        with medir("postgres", "bajo_minimo"):
            faltantes = pg_repo.productos_bajo_minimo(sucursal_id, producto_ids)
        if not faltantes:
            return []

        por_proveedor: dict[int, list[dict]] = defaultdict(list)
        for f in faltantes:
            por_proveedor[f["proveedor_id"]].append(f)

        compras = []
        for proveedor_id, lista in sorted(por_proveedor.items()):
            with medir("postgres", "crear_compra"):
                compra_id = pg_repo.crear_compra(sucursal_id, lista)
            if compra_id is None:          # otra venta simultánea ya lo reabasteció
                continue
            compras.append(compra_id)
            COMPRAS.inc()
            mongo_seguro("guardar_alerta", {
                "alerta_id": f"compra-{compra_id}",
                "tipo": "STOCK_BAJO",
                "sucursal_id": sucursal_id,
                "proveedor_id": proveedor_id,
                "compra_id": compra_id,
                "productos": [{"producto_id": f["producto_id"], "existencia": f["existencia"],
                               "stock_minimo": f["stock_minimo"]} for f in lista],
                "fecha": ahora(),
            })
            evento("REABASTO_SOLICITADO", sucursal_id=sucursal_id, compra_id=compra_id,
                   proveedor_id=proveedor_id)
        return compras
    except Exception:  # noqa: BLE001
        log.exception("Reabasto falló en sucursal %s (la venta NO se afecta)", sucursal_id)
        return []
