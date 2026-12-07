# Para Eliseo (Persona 2): qué falta para conectar MySQL y el monitoreo

Pull Request: https://github.com/Eliseo-Villalobos/ProyectoIngenieriaDatos/pull/2 (rama `p1-mysql-monitoreo`)

## 1. Revisar y aprobar el Pull Request #2

Solo se **agregaron** líneas. No se borró nada tuyo ni de Persona 3. Tus archivos que cambian:

| Archivo | Qué se agregó |
|---|---|
| `infra/pc1/docker-compose.yml` | MySQL primario, Prometheus, Grafana y exporters (sección Persona 1). Lo de Mongo queda igual. |
| `infra/pc3/docker-compose.yml` | Servicio `mysql-replica` y su volumen `mysql_replica_data`. `pg-standby` queda igual. |
| `datagen/common.py` | Solo la función `leer_env()` al final (la usa `gen_mysql.py`). Constantes y datos sin cambios. |
| `.gitignore` | `infra/prueba-local/.env` e `infra/monitoring/prometheus.yml` |

Para ver los cambios: pestaña **Files changed** del PR. Si todo bien: **Merge pull request**.

## 2. Cambio en `api/app/main.py`: `ValueError` → 400

`mysql_repo.abrir_turno()` lanza `ValueError` si el empleado no existe o no es de esa sucursal, y
`registrar_pago_y_cerrar()` lo lanza si la venta no está ABIERTA. Hoy eso sale como **500**. Agrega un
manejador junto al de `BDNoDisponible`:

```python
@app.exception_handler(ValueError)
async def dato_invalido(request: Request, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})
```

`JSONResponse` y `Request` ya están importados en `main.py`. Si prefieres no atrapar todos los
`ValueError`, envuelve solo la llamada en el endpoint `abrir_turno` con
`try / except ValueError as e: raise HTTPException(400, str(e))`.

## 3. Pasar del MySQL falso al real

Cuando el MySQL de PC1 esté arriba (día de integración):

- En `infra\.env` de PC2 y PC3: `FAKE_MYSQL=0` y `MYSQL_APP_PASSWORD` igual al de las demás PCs.
- No hace falta tocar `config.py`. `mysql_repo.py` prueba `PC1_IP:3306` y luego `PC3_IP:3306`, y usa el
  nodo que no está en solo lectura. Si después de un failover el primario es PC3, la API cambia sola.
- Opcional, solo para ensayos en una PC: agregar a `config.py`
  ```python
  MYSQL_HOSTS: str = ""          # ej. "127.0.0.1:3316,127.0.0.1:3317"
  MYSQL_APP_USER: str = "pos_app"
  ```

## 4. Lo que Prometheus (PC1) necesita de PC2

| Qué | Puerto | Estado |
|---|---|---|
| API corriendo con `uvicorn app.main:app --host 0.0.0.0 --port 8000` | 8000 | Ya expone `/metrics` con los nombres que usa el tablero (`pos_ventas_total`, `pos_db_latencia_segundos`, `pos_cola_reintentos`) ✅ |
| PostgreSQL accesible para `postgres_exporter` (corre en PC1) | 5432 | El rol `exporter` ya lo crea `01-roles.sh` y `pg_hba.conf` lo permite ✅ |
| `windows_exporter` instalado (el `.msi` de prometheus-community/windows_exporter) | 9182 | Falta instalarlo |
| Firewall de Windows abierto a la subred del laboratorio | 5432, 8000, 9182 | Falta |

Lo mismo en PC3 si ahí también corre la API.

Comando para abrir el firewall en PowerShell como administrador (cambia la subred si es otra):

```powershell
New-NetFirewallRule -DisplayName "POS P2" -Direction Inbound -Protocol TCP -LocalPort 5432,8000,9182 -RemoteAddress 192.168.1.0/24 -Action Allow
```

`PG_EXPORTER_PASSWORD` en `infra\.env` debe ser **igual en las 3 PCs**, porque el exporter en PC1 la usa
para entrar a tu Postgres.

## 5. Comprobar que quedó bien

En `http://<PC1_IP>:9090/targets` deben salir **UP** estos targets:

- `postgres` de PC2 y PC3
- `api` de PC2 y PC3
- `hosts` de PC2

En Grafana, en el tablero **POS - Vista general**, deben moverse los paneles de API y PostgreSQL.
