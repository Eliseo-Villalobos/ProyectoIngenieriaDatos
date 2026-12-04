-- Usuarios con minimo privilegio. Se ejecuta en el PRIMARIO despues de activar la
-- replicacion, asi tambien existen en la replica.
-- Los marcadores __X__ los reemplaza 3-crear-esquema.ps1 con los valores de infra\.env.
-- Host '%': con Docker Desktop el contenedor no ve la IP real del cliente.
-- El control de acceso por red lo hace el firewall de Windows (solo la subred).

-- Usuario de la API: sin DELETE ni DDL
CREATE USER IF NOT EXISTS 'pos_app'@'%' IDENTIFIED BY '__MYSQL_APP_PASSWORD__';
GRANT SELECT, INSERT, UPDATE ON pos_ventas.* TO 'pos_app'@'%';
-- La API necesita leer @@global.super_read_only para saber cual nodo es el primario (no requiere permisos extra)

-- Usuario de monitoreo (mysqld_exporter)
CREATE USER IF NOT EXISTS 'exporter'@'%' IDENTIFIED BY '__MYSQL_EXPORTER_PASSWORD__' WITH MAX_USER_CONNECTIONS 3;
GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'exporter'@'%';
