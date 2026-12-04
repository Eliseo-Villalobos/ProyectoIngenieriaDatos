"""Repositorios FALSOS en memoria: permiten programar y probar toda la API sin ninguna base de datos.

Respetan las firmas del contrato (guía 00 §6.2). Cada uno tiene una variable CAIDO: si se pone en True,
todas sus funciones lanzan BDNoDisponible, igual que el repo real cuando su BD no responde.
Las pruebas de api/tests/ la usan para simular fallas.
"""


def precio_fake(producto_id: int) -> float:
    """Precio determinista para que el fake de Mongo y el de PostgreSQL coincidan."""
    return round(15 + (producto_id * 37) % 400 + 0.5, 2)
