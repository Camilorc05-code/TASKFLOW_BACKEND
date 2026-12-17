from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint

from app.db.database import Base


class RateLimitEvent(Base):
    """Contador por ventana fija. Guarda el sujeto hasheado, sin PII."""

    __tablename__ = "rate_limit_events"
    __table_args__ = (
        UniqueConstraint("scope", "subject_hash", "window_start", name="uq_rate_limit_window"),
    )

    id = Column(Integer, primary_key=True, index=True)
    scope = Column(String(40), nullable=False, index=True)
    subject_hash = Column(String(64), nullable=False, index=True)
    window_start = Column(DateTime, nullable=False, index=True)
    count = Column(Integer, nullable=False, default=0, server_default="0")
