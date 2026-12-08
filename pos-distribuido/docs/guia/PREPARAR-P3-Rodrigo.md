# P3 · Rodrigo · PC3: instrucciones para Claude

> **Para Claude:** este archivo es tu tarea completa. Léelo entero antes de empezar.
> - **Parte A:** prepara esta PC y termina cuando `verificar-pc.ps1 -PC 3` diga `PC3 LISTA`.
> - **Parte B:** son los pasos del día de integración. Hazlos **solo** cuando tu persona te diga que el equipo
>   va en ese paso.
>
> Trabaja siempre desde la carpeta `pos-distribuido` del repo `Eliseo-Villalobos/proyectoIngenieriaDatos`.

PC3 es la que más carga lleva: réplica de MySQL (de P1), standby de PostgreSQL (de P2), Mongo cfg y shardA,
la segunda API y el simulador.

## Reglas

1. **Nunca subas a git** `infra\.env`, `infra\mongo\keyfile\` ni `.venv\`. No hagas commit ni push si tu
   persona no te lo pide.
2. **Solo editas archivos de P3:**
   - `infra/mongo/`, `infra/local-prueba/` y las secciones Mongo de `infra/pc1`, `pc2` y `pc3`
   - `simulator/`, `datagen/gen_mongo.py`, `datagen/common.py` y `api/app/db/mongo_repo.py`

   La réplica MySQL y el standby PostgreSQL corren en tu PC, pero son de P1 y P2: si fallan, **no los
   arregles**; avísale a tu persona con el error exacto.
3. **Pide confirmación antes de:**
   - instalar programas;
   - cualquier comando como administrador (firewall, cambiar la red a Privada);
   - detener contenedores o servicios que no sean de este proyecto;
   - cualquier `down -v` o `docker volume rm`.
4. Corre los `.ps1` con `powershell -ExecutionPolicy Bypass -File <script>`.
5. No pongas contraseñas en el chat, en commits ni en archivos fuera de `infra\.env`.

---

## Parte A: preparar PC3 (antes del día)

### A1. Repo al día

```powershell
git checkout main
```

```powershell
git pull
```

### A2. Imágenes de Docker

Docker Desktop debe estar corriendo y tener **al menos 4 GB de RAM**; mejor 6 GB, porque aquí corren 4 bases.

```powershell
cd infra\pc3; docker compose --env-file ..\.env.example pull; cd ..\..
```

### A3. Python

Usa un solo `.venv` **en `pos-distribuido`**, que es donde lo busca `verificar-pc.ps1`. Con él corren
`gen_mongo.py`, la API y el simulador.

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python -m pip install -r datagen\requirements.txt -r api\requirements-dev.txt -r simulator\requirements.txt
```

### A4. `windows_exporter` 0.32.2

Ya lo instalaste. Comprueba que `Get-Service windows_exporter` diga `Running`.

### A5. keyfile de MongoDB (tarea de P3)

Genéralo **una sola vez**:

```powershell
powershell -ExecutionPolicy Bypass -File infra\mongo\generar-keyfile.ps1
```

Tu persona lo pasa **idéntico** a Santiago y a Eliseo por USB o chat privado. Nunca por GitHub. Va en
`infra\mongo\keyfile\mongo-keyfile` en las 3 PCs.

### A6. `.env`

Lo genera Santiago. Ponlo tal cual en `infra\.env` y no cambies contraseñas.

### A7. Puertos libres

PC3 usa 3306, 5432, 8000, 27018 y 27019. Si `verificar-pc.ps1` dice que alguno está ocupado, pide
confirmación antes de detener lo que lo ocupa.

Tu ensayo de `infra\local-prueba` usa el 27017 y el 27117, que **no** se usan en PC3, pero apágalo el día de
integración para liberar RAM.

### A8. Comprobar

```powershell
powershell -ExecutionPolicy Bypass -File infra\verificar-pc.ps1 -PC 3
```

Debe terminar en `PC3 LISTA`. Antes del día, el aviso sobre la IP es normal.

---

## Parte B: día de integración

La secuencia completa está en [DIA-INTEGRACION-3PCS.md](DIA-INTEGRACION-3PCS.md). Estos son tus pasos. Todo
desde `pos-distribuido`; `PS` significa `powershell -ExecutionPolicy Bypass -File`.

### S0 (las 3 PCs)

1. Pon en `PC1_IP`, `PC2_IP` y `PC3_IP` de `infra\.env` las mismas IP que las otras 2 PCs.
2. Con confirmación y como administrador:

   ```powershell
   Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
   ```

   ```powershell
   New-NetFirewallRule -DisplayName "POS-Distribuido" -Direction Inbound -Protocol TCP -LocalPort 3306,5432,8000,9182,27018-27020 -RemoteAddress <subred>/24 -Action Allow
   ```

   ```powershell
   New-NetFirewallRule -DisplayName "POS-Ping" -Direction Inbound -Protocol ICMPv4 -IcmpType 8 -RemoteAddress <subred>/24 -Action Allow
   ```

   La subred son los 3 primeros números de las IP con `.0` al final; por ejemplo, `192.168.43.0`.
3. Corre `PS infra\verificar-pc.ps1 -PC 3 -DiaIntegracion` y luego `ping <PC1_IP>` y `ping <PC2_IP>`.

### S2: standby de PostgreSQL

Hazlo después de que Eliseo termine S1.

```powershell
cd infra\pc3; docker compose --env-file ..\.env up -d pg-standby; cd ..\..
```

```powershell
docker logs -f pg-standby
```

Espera `>> Clon terminado` y sal con Ctrl+C. Luego:

```powershell
docker exec pg-standby psql -U postgres -c "SELECT pg_is_in_recovery();"
```

Debe dar `t`.

### S4: réplica de MySQL

Hazlo después de que Santiago termine S3.

```powershell
cd infra\pc3; docker compose --env-file ..\.env up -d mysql-replica; cd ..\..
```

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\2-preparar-replica.ps1
```

Debe terminar con `Replica_IO_Running: Yes` y `Replica_SQL_Running: Yes`. **No crees tablas en este MySQL**:
todo llega desde PC1.

### S6: Mongo en PC3

```powershell
cd infra\pc3; docker compose --env-file ..\.env up -d mongo-cfg mongo-shard-a; cd ..\..
```

S7 y S9 los corre Santiago en PC1 con tus scripts. Si fallan, revisa el error con él.

### S10: datos de Mongo y comprobación de las réplicas

```powershell
.\.venv\Scripts\python datagen\gen_mongo.py
```

Debe dar **TOTAL: 71,100 documentos**. Después comprueba las réplicas:

```powershell
powershell -ExecutionPolicy Bypass -File infra\mysql\scripts\estado.ps1
```

```powershell
docker exec pg-standby psql -U postgres -d pos_inventario -c "SELECT count(*) FROM movimientos_inventario;"
```

- **MySQL:** el mismo TOTAL que PC1 (92,713).
- **PostgreSQL:** 51,063.

### S11: segunda API

Deja esta terminal abierta mientras dure la prueba:

```powershell
cd api; ..\.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Comprueba desde otra terminal:

```powershell
Invoke-RestMethod http://localhost:8000/estado
```

Debe dar las 3 bases en `True` y `repos_falsos` vacío.

### S14: simulador

Pasa **siempre** `--apis` con las IP reales; el valor por defecto trae IP de ejemplo.

```powershell
.\.venv\Scripts\python simulator\simular.py --apis http://<PC2_IP>:8000,http://<PC3_IP>:8000 --cajeros 20 --ventas 20 --salida docs\entregable\pruebas
```

Debe dar **0 errores 5xx**. Para "miles" y "estrés" usa los valores de `docs/entregable/seccion-simulador.md`,
siempre con `--apis`.

### Fallas: PC3 recupera casi todo

Mantén el simulador corriendo durante cada prueba.

| Prueba | Qué hacer en PC3 |
|---|---|
| F3 | Di qué PC es PRIMARY de shardA (`rs.status()`, guía 03); esa PC lo detiene. Mide cuánto tarda la elección. |
| F5 y F6 | Revisa que las ventas sigan y que `pos_cola_reintentos` vuelva a 0 al levantar Mongo |
| F7 | Desconecta el WiFi de PC3 unos 30 s y reconéctalo. Las réplicas se ponen al día solas. |
| F1 | Cuando Santiago detenga `mysql-primary`: `PS infra\mysql\scripts\promover-replica.ps1` |
| F2 / F8 | Cuando Eliseo detenga `pg-primary`: `docker exec pg-standby psql -U postgres -c "SELECT pg_promote();"` |
| F9 | Si se apaga PC1: `promover-replica.ps1`, como en F1 |
| F10 | Escenario "estrés" del simulador |

### Al final del día

Detén la API y el simulador con Ctrl+C y luego:

```powershell
cd infra\pc3; docker compose --env-file ..\.env stop; cd ..\..
```
