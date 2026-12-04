# Evidencia: generador y repo de PostgreSQL (prueba local, una sola PC)

**Fecha:** 2026-12-04 · **Quién:** P2 · **Entorno:** una laptop con Docker Desktop 28.3.3 y un contenedor
`postgres:16` en el puerto 5442. Usa los mismos `initdb/01-roles.sh`, `initdb/02-schema.sh` y `schema.sql`
que PC2.

> ⚠️ Esto **no** es la prueba entre las 3 PCs. Comprueba el esquema, el generador y `pg_repo.py`; la
> replicación PC2 → PC3 se documenta aparte el día de integración.

## 1. Carga de datos (`python datagen/gen_postgres.py --host 127.0.0.1 --port 5442`)

```
Conteos reales en la base:
  sucursales                     5
  proveedores                  100
  productos                  2,000
  inventario                10,000
  movimientos_inventario    51,063
  compras_proveedor          2,000
  detalle_compra             6,000
  TOTAL                     71,168

Filas por fragmento de inventario:
  inventario_s1              2,000
  inventario_s2              2,000
  inventario_s3              2,000
  inventario_s4              2,000
  inventario_s5              2,000

PostgreSQL listo en 6.0 s
```

Segunda ejecución sin `--limpiar`: se niega
(`pos_inventario ya tiene datos. Usa --limpiar para borrarlos y cargar de nuevo.`).
Con `--limpiar` vuelve a cargar los mismos 71,168 registros en 5.6 s.

## 2. Partition pruning

```
EXPLAIN SELECT * FROM inventario WHERE sucursal_id = 3 AND producto_id = 10;
 Index Scan using inventario_s3_pkey on inventario_s3 inventario  (cost=0.28..8.30 rows=1 width=24)
   Index Cond: ((sucursal_id = 3) AND (producto_id = 10))
```

## 3. Secuencia y permisos

- `INSERT INTO compras_proveedor ... RETURNING compra_id` como `pos_app` devolvió **2001**: el `setval` del
  generador funcionó y la API no chocará con las compras históricas.
- `DELETE FROM detalle_compra` como `pos_app` → `ERROR: permission denied for table detalle_compra`.
- `SELECT count(*) FROM inventario WHERE existencia < 0` → **0**.

## 4. `python -m scripts.probar_pg_real` (pg_repo real sobre los datos generados)

```
1) Conexión y precios
  OK   ping
  OK   precios de 3 productos: {'nombre': 'Bebidas artículo 1', 'precio': 1544.27}
2) Descontar y devolver
  OK   descontó 2 (324 → 322)
  OK   devolvió 2
3) Atomicidad: si un producto no alcanza, no se descuenta NINGUNO
  OK   lanzó StockInsuficiente(2)
  OK   el producto 3 NO se descontó (rollback)
4) Concurrencia: 20 hilos venden 1 pieza del mismo producto al mismo tiempo
  OK   existencia exacta: 531 → 511 (sin ventas perdidas)
5) Fragmentación horizontal: partition pruning
  OK   el plan solo lee inventario_s3
6) Mínimo privilegio: pos_app no puede borrar
  OK   DELETE rechazado (permission denied)

Todo bien: 9 verificaciones OK
```

## 5. Pruebas automatizadas de la API (`cd api; python -m pytest -q`)

```
14 passed, 1 warning in 0.51s
```
