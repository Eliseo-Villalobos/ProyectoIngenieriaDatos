-- =====================================================================================
--  DATOS DE PRUEBA MÍNIMOS — solo para probar la API mientras no existe el generador real.
--  5 sucursales, 3 proveedores, 20 productos, inventario en las 5 sucursales.
--
--  Antes de correr datagen/gen_postgres.py borra todo con:
--      docker compose --env-file ..\.env down -v      (desde infra\pc2)
--  y vuelve a levantar; el generador inserta los ids 1..2000 y chocaría con estos.
-- =====================================================================================

INSERT INTO sucursales VALUES
  (1, 'Centro',        'CENTRO', 'Aguascalientes'),
  (2, 'Norte',         'NORTE',  'Aguascalientes'),
  (3, 'Sur',           'SUR',    'Aguascalientes'),
  (4, 'Jesús María',   'NORTE',  'Jesús María'),
  (5, 'Calvillo',      'PONIENTE','Calvillo');

INSERT INTO proveedores VALUES
  (1, 'Distribuidora Uno SA de CV',  'DUN010101AB1', '4491000001', 2),
  (2, 'Abarrotes del Bajío',         'ABA020202CD2', '4491000002', 3),
  (3, 'Comercial Hidrocálida',       'CHI030303EF3', '4491000003', 5);

-- 20 productos: precio entre 10 y 200, costo = 70% del precio, proveedor rotando 1..3
INSERT INTO productos (producto_id, sku, nombre, precio, costo, proveedor_id)
SELECT g,
       'SKU-' || lpad(g::text, 5, '0'),
       'Producto de prueba ' || g,
       round((10 + g * 9.5)::numeric, 2),
       round((10 + g * 9.5)::numeric * 0.70, 2),
       ((g - 1) % 3) + 1
FROM generate_series(1, 20) AS g;

-- Inventario: el producto 1 casi agotado (para probar "sin stock" y el reabasto)
INSERT INTO inventario (sucursal_id, producto_id, existencia, stock_minimo)
SELECT s, p, CASE WHEN p = 1 THEN 3 ELSE 100 END, 20
FROM generate_series(1, 5) AS s, generate_series(1, 20) AS p;
