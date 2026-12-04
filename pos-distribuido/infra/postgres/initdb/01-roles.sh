#!/bin/bash
# Se ejecuta SOLO la primera vez que arranca pg-primary (cuando el volumen de datos está vacío).
# La imagen oficial de postgres corre automáticamente todo lo que esté en /docker-entrypoint-initdb.d/.
#
# Las contraseñas llegan como variables de entorno desde infra/.env (ver docker-compose de PC2),
# así nunca quedan escritas en el repositorio.
set -euo pipefail

# psql -v nombre=valor crea una variable de psql; dentro del SQL se usa como :'nombre'
# (las comillas simples hacen que psql la escape como texto, evitando inyección SQL).
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
     -v repl_pass="$PG_REPL_PASSWORD" \
     -v app_pass="$PG_APP_PASSWORD" \
     -v exp_pass="$PG_EXPORTER_PASSWORD" <<'EOSQL'

-- Usuario que usa el standby (PC3) para recibir el WAL. Solo puede replicar.
CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD :'repl_pass';

-- Slot de replicación: el primario NO borra WAL que el standby todavía no recibe.
-- Si PC3 se apaga un rato, al volver se pone al día solo.
SELECT pg_create_physical_replication_slot('standby_pc3');

-- Usuario de la API (mínimo privilegio: los permisos se dan en schema.sql)
CREATE ROLE pos_app LOGIN PASSWORD :'app_pass';

-- Usuario del monitoreo (postgres_exporter de Persona 1). pg_monitor = solo lectura de estadísticas.
CREATE ROLE exporter LOGIN PASSWORD :'exp_pass';
GRANT pg_monitor TO exporter;

CREATE DATABASE pos_inventario;

-- Nadie se conecta a pos_inventario salvo quien lo necesita.
REVOKE CONNECT ON DATABASE pos_inventario FROM PUBLIC;
GRANT  CONNECT ON DATABASE pos_inventario TO pos_app, exporter;
EOSQL

echo ">> Roles, slot y base pos_inventario creados"
