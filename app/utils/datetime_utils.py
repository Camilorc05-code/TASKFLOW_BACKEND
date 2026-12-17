from datetime import datetime, timezone


def utcnow() -> datetime:
    """Hora UTC ingenua, compatible con las columnas DateTime de la base de datos."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
