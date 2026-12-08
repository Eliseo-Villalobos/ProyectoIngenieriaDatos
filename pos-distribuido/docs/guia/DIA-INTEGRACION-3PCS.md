# Día de integración: secuencia común de las 3 PCs

Este es el orden único. Cada persona (o su Claude) tiene el detalle de sus pasos en su archivo:

- [PREPARAR-P1-Santiago.md](PREPARAR-P1-Santiago.md): **PC1**: MySQL primario, Mongo (cfg, shardA, mongos) y monitoreo.
- [PREPARAR-P2-Eliseo.md](PREPARAR-P2-Eliseo.md): **PC2**: PostgreSQL primario, Mongo (cfg, shardA, mongos) y API.
- [PREPARAR-P3-Rodrigo.md](PREPARAR-P3-Rodrigo.md): **PC3**: MySQL réplica, PostgreSQL standby, Mongo (cfg, shardA), API y simulador.

**Regla:** nadie empieza un paso hasta que el anterior esté en verde y quien lo hizo lo diga en voz alta.

## Antes de juntarse

Cada quien sigue la parte **A** de su archivo hasta que esto diga `PCx LISTA`:

```powershell
powershell -ExecutionPolicy Bypass -File infra\verificar-pc.ps1 -PC <1|2|3>
```

En esa revisión, el aviso sobre la IP es normal mientras no estén en la misma red.

## Secuencia

| Paso | PC | Quién | Qué | Listo cuando |
|---|---|---|---|---|
| **S0** | Las 3 | Todos | Red común, IP reales en `.env`, red Privada, firewall, `verificar-pc.ps1 -DiaIntegracion` | Las 3 dicen `LISTA` y se hacen `ping` entre sí |
| **S1** | PC2 | Eliseo | `pg-primary` | `docker ps` lo muestra `healthy` |
| **S2** | PC3 | Rodrigo + Eliseo | `pg-standby` | `pg_stat_replication` en PC2 muestra PC3 en `streaming` |
| **S3** | PC1 | Santiago | `mysql-primary` + `1-preparar-primario.ps1` | El script termina sin error |
| **S4** | PC3 | Rodrigo | `mysql-replica` + `2-preparar-replica.ps1` | `Replica_IO_Running: Yes` y `Replica_SQL_Running: Yes` |
| **S5** | PC1 | Santiago | `3-crear-esquema.ps1` | `estado.ps1` en PC3 muestra las tablas |
| **S6** | Las 3 | Todos | `mongo-cfg` y `mongo-shard-a` | `docker ps` en las 3 |
| **S7** | PC1 | Santiago | `ejecutar.ps1 01-cfg.js` y `02-shard.js` | 1 PRIMARY + 2 SECONDARY |
| **S8** | PC1 y PC2 | Santiago, Eliseo | `mongos` | `docker ps` |
| **S9** | PC1 | Santiago | `ejecutar.ps1 03-mongos.js` | Termina sin error |
| **S10** | Las 3 | Cada uno en paralelo | Cargar datos: PC1 `gen_mysql.py`, PC2 `gen_postgres.py`, PC3 `gen_mongo.py` | 92,713 / 71,168 / 71,100, y las réplicas con los mismos conteos |
| **S11** | PC2 y PC3 | Eliseo, Rodrigo | API (`uvicorn`) | `/estado` con las 3 bases en `True` y `repos_falsos` vacío, en las 2 API |
| **S12** | PC2 | Eliseo | Venta manual (guía 04, §2) | La venta aparece en las 3 bases y sus réplicas |
| **S13** | PC1 | Santiago | Prometheus, Grafana y exporters | Todos los targets UP en `:9090/targets` |
| **S14** | PC3 | Rodrigo | Simulador, escenario "cientos" | 0 errores 5xx y Grafana se mueve |

## Pruebas de falla

Siempre con el simulador corriendo (Rodrigo). Hagan una captura de Grafana y una fila en `docs/entregable/bitacora.md`.

Van ordenadas de la menos a la más invasiva:

| # | Provoca | Recupera |
|---|---|---|
| F4 cae un mongos | PC1: `docker stop mongos` | PC1: `docker start mongos` |
| F5 cae un config server | Cualquiera: `docker stop mongo-cfg` | `docker start mongo-cfg` |
| F3 cae el PRIMARY de shardA | Rodrigo dice qué PC es PRIMARY; esa PC: `docker stop mongo-shard-a` | `docker start mongo-shard-a` |
| F6 Mongo sin mayoría | 2 PCs: `docker stop mongo-shard-a` | Levantarlos; la cola de reintentos baja a 0 |
| F7 PC3 sin red | Rodrigo desconecta el WiFi | Reconecta; las réplicas se ponen al día solas |
| F1 cae MySQL | PC1: `docker stop mysql-primary` | PC3: `promover-replica.ps1`; PC1: `docker start mysql-primary` + `reincorporar-como-replica.ps1` |
| F2 cae PostgreSQL | PC2: `docker stop pg-primary` | PC3: `pg_promote()`; luego Eliseo reincorpora PC2 (PASOS-PERSONA2, paso 6) |
| F10 carga alta | Rodrigo: escenario "estrés" | Ver latencias y CPU en Grafana |
| F9 se apaga PC1 / F8 se apaga PC2 | Apagar la laptop | Como F1 / F2 |

**Después de F1 y F2, PC3 queda como primario de MySQL y PostgreSQL.** Antes de la demo vuelvan al esquema
original:

- **MySQL:** sección "Failover" de `docs/persona1/LEEME.md`.
- **PostgreSQL:** mismo procedimiento que en F2, pero al revés.

**Consistencia después de cada prueba:**

- Las ventas `PAGADA` en MySQL deben ser iguales a los tickets en Mongo, con la cola en 0.
- No debe haber existencias negativas en PostgreSQL.

## Al terminar el día

- **Apagar:** `docker compose --env-file ..\.env stop` en cada PC. **Nunca** `down -v`: borra los datos y la
  replicación.
- **Volver a levantar:** después basta `up -d` en el orden S1 → S4 → S6 → S8 → S11 → S13. La replicación se
  reanuda sola.
- **Guardar evidencia:** las salidas y capturas de `docs/entregable/pruebas/` se suben en un PR.
