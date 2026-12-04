-- =====================================================================
-- POS distribuido - MySQL (pos_ventas)
-- Se ejecuta SOLO en el primario; llega a la replica por replicacion.
-- Lo corre: infra\mysql\scripts\3-crear-esquema.ps1
-- =====================================================================

CREATE DATABASE IF NOT EXISTS pos_ventas
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE pos_ventas;

-- ---------------------------------------------------------------------
-- Empleados (sucursal_id es referencia logica a PostgreSQL.sucursales)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS empleados (
  empleado_id  INT PRIMARY KEY,
  nombre       VARCHAR(120) NOT NULL,
  puesto       ENUM('CAJERO','SUPERVISOR','GERENTE') NOT NULL DEFAULT 'CAJERO',
  sucursal_id  INT NOT NULL,
  activo       BOOLEAN NOT NULL DEFAULT TRUE,
  INDEX idx_emp_suc (sucursal_id)
) ENGINE=InnoDB;

-- =====================================================================
-- FRAGMENTACION VERTICAL de la entidad CLIENTE
--   cliente = cliente_identidad  JOIN  cliente_contacto  (clave comun cliente_id)
-- =====================================================================

-- Fragmento 1 (caliente): lo que la caja usa en cada venta
CREATE TABLE IF NOT EXISTS cliente_identidad (
  cliente_id      INT PRIMARY KEY,
  nombre          VARCHAR(80)  NOT NULL,
  apellidos       VARCHAR(120) NOT NULL,
  rfc             VARCHAR(13),
  fecha_registro  DATE NOT NULL,
  nivel           ENUM('BASICO','PLATA','ORO') NOT NULL DEFAULT 'BASICO',
  puntos          INT NOT NULL DEFAULT 0
) ENGINE=InnoDB;

-- Fragmento 2 (frio y sensible): datos de contacto y entrega
CREATE TABLE IF NOT EXISTS cliente_contacto (
  cliente_id  INT PRIMARY KEY,
  email       VARCHAR(150),
  telefono    VARCHAR(25),
  calle       VARCHAR(150),
  ciudad      VARCHAR(80),
  cp          CHAR(5),
  CONSTRAINT fk_contacto_identidad FOREIGN KEY (cliente_id)
      REFERENCES cliente_identidad(cliente_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Reconstruccion de la entidad original sin perdida
CREATE OR REPLACE VIEW v_clientes AS
SELECT i.cliente_id, i.nombre, i.apellidos, i.rfc, i.fecha_registro, i.nivel, i.puntos,
       c.email, c.telefono, c.calle, c.ciudad, c.cp
FROM cliente_identidad i
JOIN cliente_contacto  c USING (cliente_id);

-- ---------------------------------------------------------------------
-- Turnos de caja
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS turnos_caja (
  turno_id       INT AUTO_INCREMENT PRIMARY KEY,
  empleado_id    INT NOT NULL,
  sucursal_id    INT NOT NULL,
  caja_num       TINYINT NOT NULL,
  apertura       DATETIME NOT NULL,
  cierre         DATETIME NULL,
  fondo_inicial  DECIMAL(10,2) NOT NULL DEFAULT 1000,
  total_vendido  DECIMAL(12,2) NULL,
  CONSTRAINT fk_turno_empleado FOREIGN KEY (empleado_id) REFERENCES empleados(empleado_id),
  INDEX idx_turno_abierto (sucursal_id, cierre)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- Ventas, detalle y pagos
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ventas (
  venta_id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  turno_id            INT NOT NULL,
  cliente_id          INT NULL,
  sucursal_id         INT NOT NULL,
  fecha               DATETIME NOT NULL,
  subtotal            DECIMAL(12,2) NOT NULL,
  descuento           DECIMAL(12,2) NOT NULL DEFAULT 0,
  iva                 DECIMAL(12,2) NOT NULL,
  total               DECIMAL(12,2) NOT NULL,
  estado              ENUM('ABIERTA','PAGADA','CANCELADA') NOT NULL DEFAULT 'ABIERTA',
  motivo_cancelacion  VARCHAR(60) NULL,
  CONSTRAINT fk_venta_turno   FOREIGN KEY (turno_id)   REFERENCES turnos_caja(turno_id),
  CONSTRAINT fk_venta_cliente FOREIGN KEY (cliente_id) REFERENCES cliente_identidad(cliente_id),
  INDEX idx_venta_suc_fecha (sucursal_id, fecha),
  INDEX idx_venta_turno_estado (turno_id, estado)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS detalle_venta (
  detalle_id       BIGINT AUTO_INCREMENT PRIMARY KEY,
  venta_id         BIGINT NOT NULL,
  producto_id      INT NOT NULL,            -- referencia logica a Mongo/PostgreSQL
  cantidad         INT NOT NULL,
  precio_unitario  DECIMAL(10,2) NOT NULL,
  descuento        DECIMAL(10,2) NOT NULL DEFAULT 0,
  importe          DECIMAL(12,2) NOT NULL,
  CONSTRAINT fk_detalle_venta FOREIGN KEY (venta_id) REFERENCES ventas(venta_id) ON DELETE CASCADE,
  INDEX idx_detalle_producto (producto_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS pagos (
  pago_id     BIGINT AUTO_INCREMENT PRIMARY KEY,
  venta_id    BIGINT NOT NULL,
  metodo      ENUM('EFECTIVO','TARJETA','TRANSFERENCIA') NOT NULL,
  monto       DECIMAL(12,2) NOT NULL,
  referencia  VARCHAR(40),
  fecha       DATETIME NOT NULL,
  CONSTRAINT fk_pago_venta FOREIGN KEY (venta_id) REFERENCES ventas(venta_id)
) ENGINE=InnoDB;
