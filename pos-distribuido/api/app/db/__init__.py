"""Selector de repositorios: decide si se usa el repo REAL o el FALSO de cada base de datos.

El resto de la API siempre hace:
    from app.db import mysql_repo, pg_repo, mongo_repo
y no sabe (ni le importa) cuál le tocó, porque ambos respetan las mismas firmas (el contrato, guía 00 §6.2).

Reglas para cada BD:
  1. Si FAKE_<BD>=1 en el .env o en el entorno  → repo falso (app/db/fake/...).
  2. Si el archivo real todavía no existe (p. ej. Persona 1 no ha subido mysql_repo.py) → repo falso + aviso.
  3. Si no → repo real.
"""
import importlib
import logging
from types import ModuleType

from app.config import settings

log = logging.getLogger("pos.db")

# Para mostrarlo en GET /estado
REPOS_FALSOS: list[str] = []


def _cargar(nombre: str, forzar_falso: bool) -> ModuleType:
    if not forzar_falso:
        modulo_real = f"app.db.{nombre}_repo"
        try:
            return importlib.import_module(modulo_real)
        except ModuleNotFoundError as e:
            # Solo usamos el falso si lo que falta es el ARCHIVO del repo. Si falta otra cosa (p. ej. pymongo
            # no está instalado), es un error real y debe verse.
            if e.name != modulo_real:
                raise
            log.warning("%s.py todavía no existe: usando el repositorio FALSO de %s", nombre + "_repo", nombre)
    REPOS_FALSOS.append(nombre)
    return importlib.import_module(f"app.db.fake.{nombre}_repo")


mysql_repo = _cargar("mysql", settings.FAKE_MYSQL)
pg_repo = _cargar("pg", settings.FAKE_POSTGRES)
mongo_repo = _cargar("mongo", settings.FAKE_MONGO)
