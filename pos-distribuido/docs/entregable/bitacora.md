# Bitácora de problemas del equipo (responsable: Persona 3)

> Llénenla **mientras** trabajan, no al final. Una fila por problema. Cualquiera puede agregar filas;
> Persona 3 la mantiene ordenada y la integra al documento final.

| # | Fecha | Quién | Componente | Problema / síntoma | Causa | Solución | Tiempo perdido |
|---|---|---|---|---|---|---|---|
| 1 | 02-dic | P3 | Python (Windows) | `python` abría la Microsoft Store | No estaba instalado; solo el alias de la Store | `winget install Python.Python.3.12` con PrependPath=1 | 10 min |
| 2 | 02-dic | P3 | WSL / Docker | `wsl` → `Class not registered (REGDB_E_CLASSNOTREG)` | Instalación de WSL incompleta | `winget install Microsoft.WSL` como administrador; reiniciar | 15 min |
| 3 | 04-dic | P3 | Scripts PowerShell | Acentos salían como `Ã³` | PowerShell 5.1 lee .ps1 sin BOM como ANSI | Guardar los .ps1 en UTF-8 **con BOM** | 5 min |
| 4 | 04-dic | P3 | mongosh | `sh.status()` no mostraba nada al correr con `--file` | En modo script los valores no se imprimen solos | `printjson(sh.status())` | 5 min |
| 5 | 04-dic | P3 | PowerShell + docker | `mongosh --eval "..."` daba `SyntaxError` | PowerShell 5.1 quita las comillas internas al pasar argumentos a programas | Copiar un `.js` al contenedor (`docker cp`) y usar `--file` | 10 min |
| 6 | 04-dic | P2 | API (`main.py`) | `POST /turnos` con un empleado de otra sucursal respondía **500** | `mysql_repo` lanza `ValueError` y no había manejador | `@app.exception_handler(ValueError)` → 400; prueba `test_turno_con_empleado_invalido_responde_400` | 10 min |
| 7 | 04-dic | P2 | Scripts Python (Windows) | `UnicodeEncodeError: 'charmap' codec can't encode character '→'` al redirigir la salida de `probar_pg_real.py` | Con la salida redirigida, Python en Windows usa cp1252 | `$env:PYTHONIOENCODING="utf-8"` antes de ejecutar | 5 min |
| 8 | 04-dic | P2 | API (`app.db`) | `pymongo.errors.ConfigurationError: A password is required` al correr un script solo de PostgreSQL | Importar `app.db` carga los 3 repos reales; `mongo_repo` crea el cliente al importarse y exige `MONGO_APP_PASSWORD` | Para probar solo PG: `FAKE_MONGO=1` y `FAKE_MYSQL=1`; en las PCs reales el `.env` trae la contraseña | 5 min |
| 9 | 07-dic | P1 | Red / WSL (PC1) | `rs.initiate` en PC1 → `No host described in new configuration ... maps to this node`; tampoco conectaban el mongos ni los exporters de PC1 | WSL con `networkingMode=mirrored`: nada en la propia PC llega a su IP de LAN (desde otras PCs sí) | Agregar `[experimental] hostAddressLoopback=true` a `%USERPROFILE%\.wslconfig`, `wsl --shutdown` y reiniciar Docker Desktop | 20 min |
| 10 | 07-dic | Todos | Red | Router de la casa con latencia de 57–2,263 ms y cortes simultáneos a PC2 y PC3; `shardA` con PC2 *not reachable* | WiFi saturado (2.4 GHz, señal 59 %) | Cambio a hotspot de celular; como las IP quedan guardadas en los replica sets y las réplicas, se hizo `down -v` en las 3 PCs y se repitió S1–S13 | 40 min |
| 11 | 07-dic | P2 / P1 | Saga (API + MySQL) | Venta **15332** quedó `ABIERTA` en MySQL (con detalle, sin pago) aunque PostgreSQL ya la había revertido; la API de PC2 dio 3 respuestas 503 entre 21:05:29 y 21:05:47 | Corte de WiFi de PC2 con el hotspot de 21:05:00 a 21:05:50 (Prometheus no alcanzaba su `windows_exporter`; MySQL y Mongo de PC1 siguieron arriba y la CPU de PC1 en 5–22 %). La compensación `cancelar_venta` falló y nadie la reintentaba | Se canceló a mano con `cancelar_venta` (motivo `COMPENSACION_MANUAL: MySQL inalcanzable 21:05`). **PR #6**: la cancelación fallida se encola y se reintenta cada 5 s; métrica `pos_compensaciones_pendientes` en Grafana. Pendiente: lo mismo para `devolver_stock` en PostgreSQL | 30 min |
| 12 | | | | | | | |

## Problemas comunes de MongoDB (para reconocerlos rápido)

| Síntoma | Causa probable | Solución |
|---|---|---|
| `permissions on /etc/mongo-keyfile are too open` | El keyfile montado desde Windows no tiene permisos 400 | El `command` del compose ya lo copia y hace `chmod 400`; revisar que se use ese bloque |
| `rs.initiate` → `No host described in new configuration ... maps to this node` | La IP en `rs.initiate` no es la de esta PC, o el puerto no está publicado | Correr en PC1, revisar `PC1_IP` en `infra/.env` y `ports:` del compose |
| Miembros en `STARTUP` / `(not reachable/healthy)` | Firewall de Windows o red de la escuela bloqueando | Regla `POS-Distribuido` (27017-27020) y probar `Test-NetConnection <ip> -Port 27018` |
| `Authentication failed` desde la API | Usuario creado en el shard en lugar de en mongos, o contraseña distinta en `.env` | Los usuarios de la app se crean en mongos (`03-mongos.js`); `.env` idéntico en las 3 PCs |
| `command insert requires authentication` al cargar datos | Se conectó sin usuario | `gen_mongo.py` usa `admin` de `infra/.env`; revisar `MONGO_ADMIN_PASSWORD` |
| `keyfile ... bad file` / `invalid char` | El keyfile se guardó con BOM o caracteres no base64 | Regenerar con `generar-keyfile.ps1` o `openssl rand -base64 756` |
| `sh.addShard` → `could not find host matching read preference` | El shard aún no tiene PRIMARY | Esperar o revisar `rs.status()` en el shard |
