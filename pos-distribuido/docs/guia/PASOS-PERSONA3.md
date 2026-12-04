# Persona 3 — MongoDB + Simulador + datos comunes

Todo lo de Persona 3, con la misma estructura de carpetas que el repositorio `pos-distribuido`
(guía 00 §5.3). Copia estas carpetas al repo en tu rama `p3-mongo-simulador`.

## Qué hay aquí

| Archivo | Para qué |
|---|---|
| `datagen/common.py` | Datos compartidos (semilla, IDs, ventas). **Súbelo a `main` YA**: los otros dos lo necesitan |
| `datagen/requirements.txt` | Dependencias de los generadores |
| `datagen/gen_mongo.py` | Carga 71,100 documentos en 6 colecciones (`--reset` para recargar) |
| `infra/mongo/generar-keyfile.ps1` | Crea el keyFile (una vez; se copia a las 3 PCs por USB) |
| `infra/mongo/01-cfg.js` | Inicia el replica set `cfgRS` |
| `infra/mongo/02-shard.js` | Inicia el replica set `shardA` (o `shardB`) + usuarios locales del shard |
| `infra/mongo/03-mongos.js` | Agrega shards, usuarios del clúster, sharding e índices |
| `infra/mongo/ejecutar.ps1` | Corre esos `.js` en el contenedor correcto con las contraseñas de `infra/.env` |
| `infra/pc1..pc3/docker-compose.yml` | **Solo la sección Mongo**; P1 y P2 agregan sus servicios en sus secciones |
| `infra/.env.example`, `.gitignore`, `.gitattributes` | Por si P2 aún no los sube al repo |
| `api/app/db/mongo_repo.py` | Repositorio de Mongo para la API (cumple el contrato §6.2) |
| `simulator/simular.py` | Simulador de cajeros concurrentes |
| `docs/entregable/seccion-mongodb.md` | Tu sección del documento |
| `docs/entregable/seccion-simulador.md` | Tu sección de simulador/rendimiento (falta llenar resultados) |
| `docs/entregable/bitacora.md` | Bitácora de problemas del equipo |

## ¿Windows o Kali?

**Windows.** Todo el plan está hecho para Windows + Docker Desktop: rutas `..\.env`, reglas del firewall de
Windows, `windows_exporter`, comandos en PowerShell. Los otros dos van a usar Windows, y tu PC es la **PC3**
de la red. Una VM de Kali agrega una capa de red (NAT/puente de VirtualBox o VMware) que complica que las
otras PCs lleguen a tus puertos 27018/27019, y Kali no aporta nada a este proyecto.

## Lo que tienes que instalar en tu Windows

1. **Docker Desktop** (backend WSL2) → `docker version` y `docker compose version`.
2. **Python 3.12** (marca "Add python.exe to PATH"). Hoy no lo tienes: `python` abre la Microsoft Store.
3. Git ya lo tienes.

## Prueba en tu PC sola (antes de tener la red)

`infra/local-prueba/` simula las 3 PCs con 3 contenedores y corre los mismos scripts 01/02/03 y `gen_mongo.py`:

```powershell
.\infra\local-prueba\prueba-local.ps1
```

Para apagarlo y borrarlo (libera ~1.5 GB de RAM):

```powershell
.\infra\local-prueba\prueba-local.ps1 -Borrar
```

Mongos de prueba en `localhost:27017` y `localhost:27117`; usuario `admin`, contraseña en
`infra\local-prueba\.env.local`. Sirve también para enseñarle MongoDB Compass a tus compañeros.

## Pasos (en orden)

### Día 1 — `common.py` a `main`

```powershell
git checkout main
git add datagen/common.py datagen/requirements.txt
git commit -m "common.py: datos compartidos"
git push
```

Prueba que da lo mismo en las 3 PCs: `python datagen\common.py` (deben ver los mismos totales).

### 1. keyFile (una PC) y copiarlo a las otras dos

```powershell
.\infra\mongo\generar-keyfile.ps1
```

Copia `infra\mongo\keyfile\mongo-keyfile` **idéntico** a la misma ruta en PC1 y PC2. Copia también
`infra\.env` (con las IP reales) a las 3 PCs.

### 2. Levantar cfg y shard en las 3 PCs (cada quien en la suya)

```powershell
cd infra\pc3        # pc1 / pc2 / pc3 según la PC
docker compose --env-file ..\.env up -d mongo-cfg mongo-shard-a
cd ..\..            # regresar a la raíz del proyecto
```

### 3. Iniciar replica sets (en PC1, desde la raíz del proyecto)

```powershell
.\infra\mongo\ejecutar.ps1 01-cfg.js
.\infra\mongo\ejecutar.ps1 02-shard.js
```

### 4. Routers (PC1 y PC2) y configuración del clúster (PC1)

```powershell
cd infra\pc1        # y en PC2: infra\pc2
docker compose --env-file ..\.env up -d mongos
cd ..\..
```

En PC1, desde la raíz:

```powershell
.\infra\mongo\ejecutar.ps1 03-mongos.js
```

### 5. (Opcional, recomendado) shardB

En las 3 PCs: `docker compose --env-file ..\.env --profile shardb up -d mongo-shard-b`. Luego en PC1:

```powershell
.\infra\mongo\ejecutar.ps1 02-shard.js -Shard B
.\infra\mongo\ejecutar.ps1 03-mongos.js -Shard B
```

### 6. Cargar los datos

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r datagen\requirements.txt
python datagen\gen_mongo.py
```

Debe terminar con `TOTAL: 71,100 documentos`. Con shardB: en mongos,
`db.getSiblingDB("pos_docs").tickets.getShardDistribution()`.

### 7. API y simulador

- Pásale `api/app/db/mongo_repo.py` a Persona 2 (o súbelo a tu rama). Usa `app.config.settings` y
  `app.errores.BDNoDisponible`, que escribe Persona 2.
- Cuando la API corra en PC2 y PC3:

```powershell
pip install -r simulator\requirements.txt
python simulator\simular.py --cajeros 5 --ventas 5 --salida docs\entregable\pruebas
```

Luego los escenarios cientos / miles / estrés (tabla en `docs/entregable/seccion-simulador.md`) y llena la
tabla de resultados con los `.txt` que se guardan.

## Checklist

- [ ] `common.py` en `main` el día 1
- [ ] `cfgRS` y `shardA` con 3 miembros (uno por PC), `rs.status()` sano
- [ ] 2 `mongos`, shard agregado, `tickets` y `eventos` shardeadas, `sh.status()` correcto
- [ ] keyFile + usuarios (`admin`, `pos_app`, `exporter`; y `shardAdmin`/`exporter` locales del shard)
- [ ] ≥50,000 documentos en 6 colecciones (71,100)
- [ ] `mongo_repo.py` integrado en la API
- [ ] Simulador en los 4 escenarios, resultados guardados
- [ ] Documento: sección MongoDB, sección Simulador (con resultados) y bitácora
