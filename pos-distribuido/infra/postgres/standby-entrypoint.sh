#!/bin/bash
# =====================================================================================
#  Arranque de un PostgreSQL STANDBY (réplica en streaming).
#  Lo usan:  - pg-standby      en PC3 (réplica de PC2)                    → SLOT_NAME=standby_pc3
#            - pg-standby-pc2  en PC2 al reincorporarlo tras un failover  → SLOT_NAME=standby_pc2
#
#  Variables que recibe del docker-compose: PRIMARY_HOST, SLOT_NAME, PG_REPL_PASSWORD
#
#  1ª vez (volumen vacío): clona el primario con pg_basebackup y queda como standby.
#  Siguientes veces: solo arranca postgres (si ya lo promovieron, arranca como primario).
# =====================================================================================
set -euo pipefail
PGDATA=/var/lib/postgresql/data

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  echo ">> Volumen vacío: clonando el primario $PRIMARY_HOST (slot $SLOT_NAME)"
  export PGPASSWORD="$PG_REPL_PASSWORD"

  # Espera a que el primario acepte conexiones (por si las dos PCs arrancan al mismo tiempo)
  until pg_isready -h "$PRIMARY_HOST" -p 5432 -q; do
    echo "   esperando a $PRIMARY_HOST:5432 ..."; sleep 3
  done

  # -Fp  formato plano (copia de archivos)   -Xs  trae el WAL por streaming mientras copia
  # -R   escribe standby.signal + primary_conninfo   -S  usa el slot creado en el primario
  if ! pg_basebackup -h "$PRIMARY_HOST" -p 5432 -U replicator -D "$PGDATA" -Fp -Xs -P -R -S "$SLOT_NAME"; then
    echo "!! pg_basebackup falló; limpio el directorio para reintentar en el próximo arranque"
    rm -rf "${PGDATA:?}"/*
    exit 1
  fi

  # Se agrega application_name para identificar a esta réplica en pg_stat_replication del primario.
  # (Si una línea se repite en postgresql.auto.conf, gana la última.)
  echo "primary_conninfo = 'host=$PRIMARY_HOST port=5432 user=replicator password=$PG_REPL_PASSWORD application_name=$SLOT_NAME'" \
    >> "$PGDATA/postgresql.auto.conf"
  chmod 700 "$PGDATA"
  echo ">> Clon terminado"
fi

# IMPORTANTE: en un hot standby, max_connections, max_wal_senders, max_worker_processes, etc. deben ser
# >= que en el primario o PostgreSQL se niega a arrancar. Por eso se repiten los mismos valores que en PC2.
exec postgres -D "$PGDATA" \
  -c hot_standby=on \
  -c wal_level=replica \
  -c max_connections=300 \
  -c max_wal_senders=10 \
  -c max_replication_slots=10 \
  -c wal_keep_size=512MB \
  -c max_slot_wal_keep_size=4GB \
  -c hba_file=/etc/postgresql/pg_hba.conf
