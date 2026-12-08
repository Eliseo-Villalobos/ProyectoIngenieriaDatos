"""Configuración de pytest: fuerza los repos FALSOS y una cola temporal ANTES de importar la API."""
import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp()
os.environ.update(FAKE_MYSQL="1", FAKE_POSTGRES="1", FAKE_MONGO="1",
                  COLA_ARCHIVO=os.path.join(_tmp, "cola.jsonl"))

from fastapi.testclient import TestClient  # noqa: E402

from app import cola_compensaciones, cola_reintentos, disponibilidad, main  # noqa: E402
from app.db import mongo_repo, mysql_repo, pg_repo  # noqa: E402

# Los hilos de fondo no deben interferir con las pruebas: las pruebas procesan la cola a mano.
cola_reintentos.INTERVALO = 3600
cola_compensaciones.INTERVALO = 3600
main.INTERVALO_SALUD = 3600


@pytest.fixture(scope="session")
def client():
    # raise_server_exceptions=False: un error 500 llega como respuesta (como lo vería el simulador)
    with TestClient(main.app, raise_server_exceptions=False) as c:   # el `with` ejecuta el lifespan
        yield c


@pytest.fixture(autouse=True)
def limpiar():
    """Cada prueba empieza con BDs falsas vacías, todas arriba y la cola vacía."""
    for repo in (mysql_repo, pg_repo, mongo_repo):
        repo.reiniciar()
        repo.CAIDO = False
    mysql_repo.FALLAR_PAGO = False
    disponibilidad.marcar_mongo_ok()
    for archivo in (cola_reintentos.ARCHIVO, cola_reintentos.ARCHIVO_ERRORES,
                    cola_compensaciones.ARCHIVO, cola_compensaciones.ARCHIVO_ERRORES):
        if os.path.exists(archivo):
            os.remove(archivo)
    yield
