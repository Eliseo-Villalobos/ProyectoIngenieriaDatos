"""Excepciones compartidas por los tres repositorios (parte del contrato, guía 00 §6.2)."""


class BDNoDisponible(Exception):
    """Se lanza cuando una base de datos no responde. La API la convierte en HTTP 503.

    db: "mysql" | "postgres" | "mongo"
    """

    def __init__(self, db: str):
        super().__init__(f"{db} no disponible")
        self.db = db
