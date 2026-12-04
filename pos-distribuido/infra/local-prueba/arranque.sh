#!/bin/bash
# Arranque de un "PC" simulado: config server :27019 + shardA :27018 (+ mongos :27017 si MONGOS=1).
set -e
cp /kf/mongo-keyfile /etc/mongo-keyfile && chmod 400 /etc/mongo-keyfile
mkdir -p /data/cfg /data/shard
mongod --configsvr --replSet cfgRS --port 27019 --bind_ip_all --dbpath /data/cfg \
  --keyFile /etc/mongo-keyfile --wiredTigerCacheSizeGB 0.25 --fork --logpath /data/cfg.log
mongod --shardsvr --replSet shardA --port 27018 --bind_ip_all --dbpath /data/shard \
  --keyFile /etc/mongo-keyfile --wiredTigerCacheSizeGB 0.25 --fork --logpath /data/shard.log
set +e
if [ "$MONGOS" = "1" ]; then
  # mongos espera a que cfgRS exista; si sale, se reintenta
  while true; do
    mongos --configdb cfgRS/pc1:27019,pc2:27019,pc3:27019 --port 27017 --bind_ip_all \
      --keyFile /etc/mongo-keyfile
    sleep 3
  done
else
  exec sleep infinity
fi
