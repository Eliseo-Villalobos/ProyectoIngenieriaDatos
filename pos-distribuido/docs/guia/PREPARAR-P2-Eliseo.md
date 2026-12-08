# P2 · Eliseo · PC2: instrucciones para Claude

> **Para Claude:** este archivo es tu tarea completa. Léelo entero antes de empezar.
> - **Parte A:** prepara esta PC y termina cuando `verificar-pc.ps1 -PC 2` diga `PC2 LISTA`.
> - **Parte B:** son los pasos del día de integración. Hazlos **solo** cuando tu persona te diga que el equipo
>   va en ese paso.
>
> Trabaja siempre desde la carpeta `pos-distribuido` del repo `Eliseo-Villalobos/proyectoIngenieriaDatos`.

## Reglas

1. **Nunca subas a git** `infra\.env`, `infra\mongo\keyfile\` ni `.venv\`. No hagas commit ni push si tu
   persona no te lo pide.
2. **Solo editas archivos de P2:**
   - `infra/postgres/` y la sección PostgreSQL de `infra/pc2` y `infra/pc3`
   - `api/`, salvo `mysql_repo.py` (P1) y `mongo_repo.py` (P3)
   - `datagen/gen_postgres.py`

   Si algo de P1 o P3 falla, **no lo arregles**: avísale a tu persona con el error exacto.
3. **Pide confirmación antes de:**
   - instalar programas;
   - cualquier comando como administrador (firewall, cambiar la red a Privada);
   - detener contenedores o servicios que no sean de este proyecto;
   - cualquier `down -v` o `docker volume rm`.
4. Corre los `.ps1` con `powershell -ExecutionPolicy Bypass -File <script>`.
5. No pongas contraseñas en el chat, en commits ni en archivos fuera de `infra\.env`.

---

## Parte A: preparar PC2 (antes del día)

### A1. Repo al día

```powershell
git checkout main
```

```powershell
git pull
```

### A2. Imágenes de Docker

Docker Desktop debe estar corriendo y tener **al menos 4 GB de RAM**.

```powershell
cd infra\pc2; docker compose --env-file ..\.env.example pull; cd ..\..
```

### A3. Python

Usa un solo `.venv` **en `pos-distribuido`**, que es donde lo busca `verificar-pc.ps1`. Si ya tienes uno en
`api\.venv`, puede quedarse, pero el día de integración usa este.

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python -m pip install -r datagen\requirements.txt -r api\requirements-dev.txt -r simulator\requirements.txt
```

```powershell
cd api; ..\.venv\Scripts\python -m pytest -q; cd ..
```

Deben salir **14 passed**.

### A4. `windows_exporter` 0.32.2

- Si `Get-Service windows_exporter` dice `Running`, ya está.
- Si no, tu persona lo instala: descarga
  `https://github.com/prometheus-community/windows_exporter/releases/download/v0.32.2/windows_exporter-0.32.2-amd64.msi`
  y corre `msiexec /i windows_exporter-0.32.2-amd64.msi` en PowerShell como administrador.

### A5. `.env` y keyfile

No crees contraseñas propias:

- **`infra\.env`:** lo genera Santiago; ponlo tal cual en `infra\.env`.
- **keyfile:** lo genera Rodrigo; va en `infra\mongo\keyfile\mongo-keyfile`.

La huella del keyfile que imprime `verificar-pc.ps1` debe ser igual en las 3 PCs.

### A6. Puertos libres

PC2 usa 5432, 8000, 27017, 27018 y 27019. Si `verificar-pc.ps1` dice que alguno está ocupado:

- **por un PostgreSQL de Windows o un contenedor de otro proyecto:** pide confirmación y detenlo;
- **por algo de este mismo proyecto, como un `pg-primary` de pruebas:** está bien si es el de `infra\pc2`.

### A7. Comprobar

```powershell
powershell -ExecutionPolicy Bypass -File infra\verificar-pc.ps1 -PC 2
```

Debe terminar en `PC2 LISTA`. Antes del día, el aviso sobre la IP es normal.

---

## Parte B: día de integración

La secuencia completa está en [DIA-INTEGRACION-3PCS.md](DIA-INTEGRACION-3PCS.md). Estos son tus pasos. Todo
desde `pos-distribuido`.

### S0 (las 3 PCs)

1. Pon en `PC1_IP`, `PC2_IP` y `PC3_IP` de `infra\.env` las mismas IP que las otras 2 PCs.
2. Con confirmación y como administrador:

   ```powershell
   Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
   ```

   ```powershell
   New-NetFirewallRule -DisplayName "POS-Distribuido" -Direction Inbound -Protocol TCP -LocalPort 5432,8000,9182,27017-27020 -RemoteAddress <subred>/24 -Action Allow
   ```

   ```powershell
   New-NetFirewallRule -DisplayName "POS-Ping" -Direction Inbound -Protocol ICMPv4 -IcmpType 8 -RemoteAddress <subred>/24 -Action Allow
   ```

   La subred son los 3 primeros números de las IP con `.0` al final; por ejemplo, `192.168.43.0`.
3. Corre `powershell -ExecutionPolicy Bypass -File infra\verificar-pc.ps1 -PC 2 -DiaIntegracion` y luego
   `ping <PC1_IP>` y `ping <PC3_IP>`.

### S1: PostgreSQL primario

```powershell
cd infra\pc2; docker compose --env-file ..\.env up -d pg-primary; cd ..\..
```

Espera a que `docker ps` lo muestre `healthy`.

### S2: standby en PC3

Rodrigo levanta `pg-standby`. Tú compruebas en PC2:

```powershell
docker exec pg-primary psql -U postgres -c "SELECT application_name, client_addr, state FROM pg_stat_replication;"
```

Debe salir la IP de PC3 en `streaming`.

### S6: Mongo en PC2

```powershell
cd infra\pc2; docker compose --env-file ..\.env up -d mongo-cfg mongo-shard-a; cd ..\..
```

### S8: mongos de PC2

Hazlo después de S7, que hace Santiago.

```powershell
cd infra\pc2; docker compose --env-file ..\.env up -d mongos; cd ..\..
```

### S10: datos de PostgreSQL

```powershell
.\.venv\Scripts\python datagen\gen_postgres.py
```

Debe dar **71,168**. Pídele a Rodrigo que compruebe el standby en PC3:

```powershell
docker exec pg-standby psql -U postgres -d pos_inventario -c "SELECT count(*) FROM movimientos_inventario;"
```

Debe dar **51,063**.

### S11: API

Deja esta terminal abierta mientras dure la prueba:

```powershell
cd api; ..\.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Comprueba desde otra terminal:

```powershell
Invoke-RestMethod http://localhost:8000/estado
```

Debe dar `mysql`, `postgres` y `mongo` en `True`, y `repos_falsos` vacío.

### S12: venta manual

Haz la prueba de humo de `docs/guia/04-INTEGRACION-Pruebas-Demo.md` (§2) usando la IP real de PC2. Luego
verifica la venta en las 3 bases:

- **Santiago:** MySQL en PC1 y PC3.
- **Tú:** PostgreSQL en PC2 (y en PC3 con Rodrigo).
- **Rodrigo:** Mongo.

### Fallas que hace PC2

| Prueba | Qué hacer |
|---|---|
| F2 | `docker stop pg-primary`. Rodrigo corre en PC3 `docker exec pg-standby psql -U postgres -c "SELECT pg_promote();"`. Para reincorporar PC2 como standby, sigue `PASOS-PERSONA2.md`, paso 6. |
| F8 | Se apaga PC2. **Al prenderla, antes de que vuelva a la red:** `docker stop pg-primary` (riesgo de split-brain, ver paso 6). Luego reincorpora. |

### Al final del día

Detén la API con Ctrl+C y luego:

```powershell
cd infra\pc2; docker compose --env-file ..\.env stop; cd ..\..
```
