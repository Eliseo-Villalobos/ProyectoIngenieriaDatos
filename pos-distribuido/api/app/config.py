"""Configuración de la API: se lee de infra/.env (el mismo archivo que usa docker compose).

Las variables de entorno del sistema tienen prioridad sobre el .env. Ejemplo en PowerShell, para forzar
el repo falso de MySQL solo en esta terminal:
    $env:FAKE_MYSQL = "1"
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# api/app/config.py  →  parents[0]=app, [1]=api, [2]=raíz del repo
RAIZ = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # La ruta es absoluta, así que da igual desde qué carpeta se ejecute uvicorn.
    model_config = SettingsConfigDict(env_file=RAIZ / "infra" / ".env", env_file_encoding="utf-8",
                                      extra="ignore")

    PC1_IP: str = "127.0.0.1"
    PC2_IP: str = "127.0.0.1"
    PC3_IP: str = "127.0.0.1"

    MYSQL_APP_PASSWORD: str = ""
    PG_APP_PASSWORD: str = ""
    MONGO_APP_PASSWORD: str = ""

    # Hosts de PostgreSQL en orden de preferencia. Vacío = "PC2_IP,PC3_IP" (primario, luego standby).
    # Útil para probar solo en tu laptop:  PG_HOSTS=127.0.0.1
    PG_HOSTS: str = ""
    PG_PORTS: str = "5432"   # uno solo sirve para todos los hosts; o uno por host: "5432,5433"

    # Repos falsos (en memoria) para desarrollar sin depender de los demás.
    FAKE_MYSQL: bool = False
    FAKE_POSTGRES: bool = False
    FAKE_MONGO: bool = False

    # Archivo donde se guardan las operaciones de Mongo pendientes de reintento.
    COLA_ARCHIVO: Path = RAIZ / "api" / "cola_reintentos.jsonl"


settings = Settings()
