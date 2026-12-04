-- Consultas para la demo y la defensa (correr en primario o replica)
USE pos_ventas;

-- 1) Conteos por tabla (deben ser iguales en primario y replica, total > 50,000)
SELECT 'empleados' AS tabla, COUNT(*) AS registros FROM empleados
UNION ALL SELECT 'cliente_identidad', COUNT(*) FROM cliente_identidad
UNION ALL SELECT 'cliente_contacto',  COUNT(*) FROM cliente_contacto
UNION ALL SELECT 'turnos_caja',       COUNT(*) FROM turnos_caja
UNION ALL SELECT 'ventas',            COUNT(*) FROM ventas
UNION ALL SELECT 'detalle_venta',     COUNT(*) FROM detalle_venta
UNION ALL SELECT 'pagos',             COUNT(*) FROM pagos;

-- 2) Fragmentacion vertical: cada fragmento tiene solo sus columnas ...
SELECT * FROM cliente_identidad WHERE cliente_id = 10;
SELECT * FROM cliente_contacto  WHERE cliente_id = 10;
-- ... y la vista reconstruye la entidad completa
SELECT * FROM v_clientes WHERE cliente_id = 10;
-- Comprobacion de que no se pierde nada: ambos fragmentos tienen las mismas claves
SELECT (SELECT COUNT(*) FROM cliente_identidad) AS identidad,
       (SELECT COUNT(*) FROM cliente_contacto)  AS contacto,
       (SELECT COUNT(*) FROM v_clientes)        AS reconstruidos;

-- 3) Tamanio de cada fragmento (el caliente es mas chico)
SELECT table_name, table_rows, ROUND(data_length/1024) AS kb
FROM information_schema.tables
WHERE table_schema = 'pos_ventas' AND table_name LIKE 'cliente_%';

-- 4) Rol del nodo
SELECT @@hostname AS nodo, @@server_id AS server_id,
       @@global.read_only AS read_only, @@global.super_read_only AS super_read_only,
       @@global.gtid_executed AS gtid_executed;

-- 5) Ventas por sucursal
SELECT sucursal_id, COUNT(*) AS ventas, SUM(total) AS total
FROM ventas WHERE estado = 'PAGADA' GROUP BY sucursal_id ORDER BY sucursal_id;

-- 6) Ultimas ventas (para ver en vivo lo que mete el simulador)
SELECT venta_id, sucursal_id, fecha, total, estado FROM ventas ORDER BY venta_id DESC LIMIT 10;
