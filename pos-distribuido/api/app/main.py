"""API del POS distribuido (FastAPI).

Correr (desde la carpeta api/):
    uvicorn app.main:app --host 0.0.0.0 --port 8000
Documentación interactiva (Swagger):  http://<IP>:8000/docs

Un solo proceso (sin --workers) para que las métricas de Prometheus no se repartan entre procesos.
"""
import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from prometheus_client import make_asgi_app
from pydantic import BaseModel, Field

from app import cola_compensaciones, cola_reintentos, disponibilidad
from app.db import REPOS_FALSOS, mongo_repo, mysql_repo, pg_repo
from app.errores import BDNoDisponible
from app.metrics import DB_UP
from app.services.comun import ahora, evento, mongo_seguro
from app.services.venta_service import procesar_venta

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("pos.api")

INTERVALO_SALUD = 10  # s


def revisar_salud() -> dict:
    r = {"mysql": mysql_repo.ping(), "postgres": pg_repo.ping(), "mongo": mongo_repo.ping()}
    for db, ok in r.items():
        DB_UP.labels(db).set(1 if ok else 0)
    if r["mongo"]:
        disponibilidad.marcar_mongo_ok()   # Mongo volvió: cerramos el circuito sin esperar
    return r


def _vigilar_salud():
    """Mantiene al día el gauge pos_db_disponible aunque nadie llame /health."""
    while True:
        try:
            revisar_salud()
        except Exception:  # noqa: BLE001
            log.exception("Fallo revisando la salud")
        time.sleep(INTERVALO_SALUD)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ---- al arrancar ----
    if REPOS_FALSOS:
        log.warning("Usando repositorios FALSOS para: %s", ", ".join(REPOS_FALSOS))
    for repo in (mysql_repo, pg_repo, mongo_repo):
        if hasattr(repo, "abrir"):          # cada repo real puede tener su pool de conexiones
            repo.abrir()
    cola_reintentos.iniciar(mongo_repo)
    cola_compensaciones.iniciar(mysql_repo)
    threading.Thread(target=_vigilar_salud, daemon=True, name="salud").start()
    yield
    # ---- al apagar ----
    for repo in (mysql_repo, pg_repo, mongo_repo):
        if hasattr(repo, "cerrar"):
            repo.cerrar()


app = FastAPI(title="POS Distribuido", lifespan=lifespan)
app.mount("/metrics", make_asgi_app())


@app.exception_handler(BDNoDisponible)
async def bd_no_disponible(request: Request, exc: BDNoDisponible):
    """Cualquier endpoint que se tope con una BD caída responde 503 (no 500)."""
    return JSONResponse(status_code=503, content={"detail": str(exc), "db": exc.db})


@app.exception_handler(ValueError)
async def dato_invalido(request: Request, exc: ValueError):
    """Datos que no cuadran con la BD (empleado inexistente o de otra sucursal, venta que ya no está
    ABIERTA...) los rechazan los repos con ValueError. Es culpa de la petición, no del servidor → 400."""
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ---------------------------------------------------------------------------------------------
#  Modelos de entrada (Pydantic valida tipos y rangos y responde 422 si algo no cuadra)
# ---------------------------------------------------------------------------------------------
class Item(BaseModel):
    producto_id: int = Field(gt=0)
    cantidad: int = Field(gt=0, le=50)


class VentaReq(BaseModel):
    turno_id: int
    sucursal_id: int = Field(ge=1)
    cliente_id: int | None = None
    metodo_pago: str = Field("EFECTIVO", max_length=20)
    items: list[Item] = Field(min_length=1, max_length=30)


class TurnoReq(BaseModel):
    empleado_id: int
    sucursal_id: int = Field(ge=1)
    caja_num: int = Field(ge=1)


class ResenaReq(BaseModel):
    venta_id: int
    producto_id: int
    cliente_id: int | None = None
    calificacion: int = Field(ge=1, le=5)
    comentario: str = Field("", max_length=500)


# ---------------------------------------------------------------------------------------------
#  Endpoints (contrato guía 00 §6.3)
# ---------------------------------------------------------------------------------------------
@app.get("/health")
def health():
    return revisar_salud()


@app.get("/estado")
def estado():
    """Información extra para la demo: a qué servidor PostgreSQL está conectada la API, cola pendiente, etc."""
    return {
        "bases": revisar_salud(),
        "postgres_servidor": pg_repo.servidor_actual(),
        "mongo_circuito_abierto": not disponibilidad.mongo_disponible(),
        "cola_reintentos_pendientes": cola_reintentos.pendientes(),
        "compensaciones_pendientes": cola_compensaciones.pendientes(),
        "repos_falsos": REPOS_FALSOS,
    }


@app.get("/productos")
def productos(q: str):
    return mongo_repo.buscar_catalogo(q)


@app.post("/turnos")
def abrir_turno(t: TurnoReq):
    turno_id = mysql_repo.abrir_turno(t.empleado_id, t.sucursal_id, t.caja_num)
    evento("TURNO_ABIERTO", turno_id=turno_id, empleado_id=t.empleado_id, sucursal_id=t.sucursal_id)
    return {"turno_id": turno_id}


@app.post("/turnos/{turno_id}/cerrar")
def cerrar_turno(turno_id: int):
    if not mysql_repo.turno_abierto(turno_id):
        raise HTTPException(409, "El turno no existe o ya estaba cerrado")
    r = mysql_repo.cerrar_turno(turno_id)
    evento("TURNO_CERRADO", **r)
    return r


@app.post("/ventas")
def venta(req: VentaReq):
    # `def` (no `async def`): FastAPI lo corre en un hilo aparte, así las llamadas bloqueantes a las BD
    # no frenan a las demás peticiones.
    return procesar_venta(req)


@app.post("/resenas")
def resena(r: ResenaReq):
    mongo_seguro("guardar_resena", {**r.model_dump(), "fecha": ahora()})
    return {"ok": True}
