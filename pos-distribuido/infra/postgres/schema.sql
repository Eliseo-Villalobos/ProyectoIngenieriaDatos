-- =====================================================================================
--  pos_inventario — PostgreSQL (Persona 2)
--  7 tablas: sucursales, proveedores, productos, inventario*, movimientos_inventario*,
--            compras_proveedor, detalle_compra          (* = fragmentadas por sucursal)
--  Se ejecuta solo en el PRIMARIO; el standby lo recibe por streaming replication.
-- =====================================================================================

CREATE TABLE sucursales (
  sucursal_id  INT PRIMARY KEY,
  nombre       VARCHAR(80) NOT NULL,
  region       VARCHAR(20) NOT NULL,
  ciudad       VARCHAR(80) NOT NULL
);

CREATE TABLE proveedores (
  proveedor_id  INT PRIMARY KEY,
  nombre        VARCHAR(120) NOT NULL,
  rfc           VARCHAR(13),
  telefono      VARCHAR(20),
  dias_entrega  INT NOT NULL DEFAULT 3
);

-- Copia transaccional de precio y costo (respaldo si Mongo no responde).
-- El catálogo "bonito" (atributos, categoría, fotos) vive en MongoDB; aquí solo lo necesario para cobrar.
CREATE TABLE productos (
  producto_id   INT PRIMARY KEY,
  sku           VARCHAR(20) UNIQUE NOT NULL,
  nombre        VARCHAR(150) NOT NULL,
  precio        NUMERIC(10,2) NOT NULL CHECK (precio >= 0),
  costo         NUMERIC(10,2) NOT NULL CHECK (costo >= 0),
  proveedor_id  INT NOT NULL REFERENCES proveedores
);
CREATE INDEX ON productos (proveedor_id);

-- ===== FRAGMENTACIÓN HORIZONTAL: inventario por sucursal =====
-- PARTITION BY LIST: cada fila va a la partición cuya lista contiene su sucursal_id.
-- La llave primaria DEBE incluir la columna de partición (sucursal_id).
CREATE TABLE inventario (
  sucursal_id   INT NOT NULL REFERENCES sucursales,
  producto_id   INT NOT NULL REFERENCES productos,
  existencia    INT NOT NULL CHECK (existencia >= 0),   -- la BD impide vender lo que no hay
  stock_minimo  INT NOT NULL DEFAULT 20,
  actualizado   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (sucursal_id, producto_id)
) PARTITION BY LIST (sucursal_id);

CREATE TABLE inventario_s1    PARTITION OF inventario FOR VALUES IN (1);
CREATE TABLE inventario_s2    PARTITION OF inventario FOR VALUES IN (2);
CREATE TABLE inventario_s3    PARTITION OF inventario FOR VALUES IN (3);
CREATE TABLE inventario_s4    PARTITION OF inventario FOR VALUES IN (4);
CREATE TABLE inventario_s5    PARTITION OF inventario FOR VALUES IN (5);
CREATE TABLE inventario_otras PARTITION OF inventario DEFAULT;   -- red de seguridad para sucursales nuevas

-- ===== FRAGMENTACIÓN HORIZONTAL: movimientos por sucursal =====
CREATE TABLE movimientos_inventario (
  mov_id       BIGSERIAL,
  sucursal_id  INT NOT NULL,
  producto_id  INT NOT NULL,
  tipo         VARCHAR(12) NOT NULL CHECK (tipo IN ('VENTA','DEVOLUCION','COMPRA','AJUSTE')),
  cantidad     INT NOT NULL,              -- negativa = salida, positiva = entrada
  venta_id     BIGINT,                    -- referencia lógica a MySQL.ventas (otra BD, no puede ser FK)
  compra_id    INT,
  fecha        TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (sucursal_id, mov_id),
  FOREIGN KEY (sucursal_id, producto_id) REFERENCES inventario (sucursal_id, producto_id)
) PARTITION BY LIST (sucursal_id);

CREATE TABLE movimientos_s1    PARTITION OF movimientos_inventario FOR VALUES IN (1);
CREATE TABLE movimientos_s2    PARTITION OF movimientos_inventario FOR VALUES IN (2);
CREATE TABLE movimientos_s3    PARTITION OF movimientos_inventario FOR VALUES IN (3);
CREATE TABLE movimientos_s4    PARTITION OF movimientos_inventario FOR VALUES IN (4);
CREATE TABLE movimientos_s5    PARTITION OF movimientos_inventario FOR VALUES IN (5);
CREATE TABLE movimientos_otras PARTITION OF movimientos_inventario DEFAULT;
-- Un índice creado en la tabla padre se crea automáticamente en cada partición.
CREATE INDEX ON movimientos_inventario (venta_id);

CREATE TABLE compras_proveedor (
  compra_id     SERIAL PRIMARY KEY,
  proveedor_id  INT NOT NULL REFERENCES proveedores,
  sucursal_id   INT NOT NULL REFERENCES sucursales,
  fecha         TIMESTAMPTZ NOT NULL DEFAULT now(),
  estado        VARCHAR(12) NOT NULL DEFAULT 'SOLICITADA'
                CHECK (estado IN ('SOLICITADA','RECIBIDA','CANCELADA')),
  total         NUMERIC(12,2) NOT NULL DEFAULT 0
);
CREATE INDEX ON compras_proveedor (sucursal_id, fecha);

CREATE TABLE detalle_compra (
  compra_id       INT NOT NULL REFERENCES compras_proveedor ON DELETE CASCADE,
  producto_id     INT NOT NULL REFERENCES productos,
  cantidad        INT NOT NULL CHECK (cantidad > 0),
  costo_unitario  NUMERIC(10,2) NOT NULL,
  PRIMARY KEY (compra_id, producto_id)
);

-- ===== Permisos mínimos para la API (pos_app) =====
-- Puede leer, insertar y actualizar, pero NO borrar ni cambiar el esquema.
GRANT USAGE ON SCHEMA public TO pos_app;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO pos_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO pos_app;
-- Para tablas que se creen después (p. ej. la partición de una sucursal nueva):
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO pos_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO pos_app;
