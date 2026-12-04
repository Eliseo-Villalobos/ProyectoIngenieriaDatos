# POS Distribuido — Proyecto final Ingeniería de Datos

Punto de venta para una cadena de 5 sucursales que usa **MySQL**, **PostgreSQL** y **MongoDB** distribuidos en
3 computadoras, con replicación, fragmentación, failover y monitoreo con Prometheus + Grafana.

Las guías del equipo están en [`docs/guia/`](docs/guia/). Empieza por `00-PLAN-GENERAL.md`.

## Estructura

```
infra/          docker-compose por PC + configuración de cada gestor
datagen/        generadores de datos (50k+ por gestor)
api/            API FastAPI que orquesta el proceso de venta
simulator/      simulador de transacciones
docs/           guías y documento entregable
```

## Arranque rápido (cada PC)

```powershell
copy infra\.env.example infra\.env      # y edita las contraseñas e IPs
cd infra\pc2                            # (pc1, pc2 o pc3 según la máquina)
docker compose --env-file ..\.env up -d
```

## Ramas

`p1-mysql-monitoreo`, `p2-postgres-api`, `p3-mongo-simulador`. Se integra a `main` con Pull Request revisado por
otra persona. **Nunca suban `infra/.env` ni el keyfile de Mongo.**
