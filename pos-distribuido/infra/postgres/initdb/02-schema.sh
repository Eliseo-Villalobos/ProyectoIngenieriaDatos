#!/bin/bash
# Crea las tablas dentro de pos_inventario (01-roles.sh ya creó la base).
# schema.sql se monta aparte en /opt/pos/ para que la imagen no lo ejecute contra la base "postgres".
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname pos_inventario -f /opt/pos/schema.sql
echo ">> Esquema de pos_inventario creado"
