import hashlib
import hmac
import ipaddress
import os
from datetime import datetime, timedelta

from fastapi import HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import SECRET_KEY
from app.models.security import RateLimitEvent
from app.utils.datetime_utils import utcnow

_EPOCH = datetime(1970, 1, 1)


def _enabled() -> bool:
    return os.getenv("RATE_LIMIT_ENABLED", "true").strip().lower() not in {"false", "0", "no"}


def _limit(env_name: str, default: int) -> int:
    try:
        return int(os.getenv(env_name, str(default)))
    except ValueError:
        return default


def _window_seconds() -> int:
    return max(1, _limit("RATE_LIMIT_WINDOW_SECONDS", 300))


def _trusted_proxy_count() -> int:
    """Número de proxies propios que añaden valores a X-Forwarded-For."""
    try:
        return max(0, int(os.getenv("TRUST_PROXY_COUNT", "0")))
    except ValueError:
        return 0


def client_ip(request: Request) -> str:
    """
    Por defecto se usa la IP del socket: X-Forwarded-For es falsificable.

    Si TRUST_PROXY_HEADERS=true y TRUST_PROXY_COUNT=N (N >= 1), se toma la
    entrada N-ésima desde la derecha (N=1 → última; N=2 → penúltima), que es
    la añadida por el proxy más cercano al cliente. Si la cabecera no tiene
    suficientes valores o la IP no es válida, se usa la IP del socket.
    """
    trusted = os.getenv("TRUST_PROXY_HEADERS", "false").strip().lower() in {"true", "1", "yes"}
    proxy_count = _trusted_proxy_count()
    if trusted and proxy_count >= 1:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            parts = [value.strip() for value in forwarded.split(",") if value.strip()]
            if len(parts) >= proxy_count:
                candidate = parts[-proxy_count]
                try:
                    ipaddress.ip_address(candidate)
                    return candidate
                except ValueError:
                    pass
    return request.client.host if request.client else "unknown"


def login_checks(request: Request, email: str) -> list[tuple[str, str, int]]:
    return [
        ("login:ip", client_ip(request), _limit("LOGIN_IP_LIMIT", 10)),
        ("login:account", email.strip().lower(), _limit("LOGIN_ACCOUNT_LIMIT", 5)),
    ]


def reset_checks(request: Request, email: str) -> list[tuple[str, str, int]]:
    return [
        ("reset:ip", client_ip(request), _limit("RESET_IP_LIMIT", 5)),
        ("reset:account", email.strip().lower(), _limit("RESET_ACCOUNT_LIMIT", 3)),
    ]


def invite_checks(request: Request, owner_id: int) -> list[tuple[str, str, int]]:
    return [
        ("invite:ip", client_ip(request), _limit("INVITE_IP_LIMIT", 10)),
        ("invite:owner", str(owner_id), _limit("INVITE_OWNER_LIMIT", 20)),
    ]


def _window_start(now) -> datetime:
    seconds = _window_seconds()
    bucket = int((now - _EPOCH).total_seconds()) // seconds
    return _EPOCH + timedelta(seconds=bucket * seconds)


def _subject_hash(scope: str, subject: str) -> str:
    """HMAC con la clave de la app: no guardamos IP/email en claro."""
    value = f"{scope}:{subject}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), value, hashlib.sha256).hexdigest()


def check_rate_limits(db: Session, request: Request, checks: list[tuple[str, str, int]]) -> None:
    """Fixed-window counter en BD, válido para múltiples workers/instancias."""
    if not _enabled():
        return

    now = utcnow()
    start = _window_start(now)

    # Las ventanas viejas ya no se consultan; se limpian en la misma transacción.
    deleted = db.query(RateLimitEvent).filter(
        RateLimitEvent.window_start < start - timedelta(seconds=_window_seconds())
    ).delete(synchronize_session=False)
    if deleted:
        db.commit()

    for scope, subject, limit in checks:
        if limit <= 0:
            continue

        subject_hash = _subject_hash(scope, subject)
        filters = (
            RateLimitEvent.scope == scope,
            RateLimitEvent.subject_hash == subject_hash,
            RateLimitEvent.window_start == start,
        )

        updated = db.query(RateLimitEvent).filter(*filters).update(
            {RateLimitEvent.count: RateLimitEvent.count + 1},
            synchronize_session=False,
        )

        if not updated:
            db.add(RateLimitEvent(
                scope=scope,
                subject_hash=subject_hash,
                window_start=start,
                count=1,
            ))
            try:
                db.commit()
            except IntegrityError:
                # Otro worker creó la fila: contamos sobre esa fila.
                db.rollback()
                db.query(RateLimitEvent).filter(*filters).update(
                    {RateLimitEvent.count: RateLimitEvent.count + 1},
                    synchronize_session=False,
                )
                db.commit()
        else:
            db.commit()

        count = db.query(RateLimitEvent.count).filter(*filters).scalar() or 0
        if count > limit:
            raise HTTPException(429, "Too many requests. Please try again later.")
