import hashlib
import hmac

from sqlalchemy import and_, or_, update


def hash_token(token: str) -> str:
    """SHA-256 de un token de alto entropy; hexadecimal de 64 caracteres."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hashes_match(token: str, token_hash: str | None) -> bool:
    if not token_hash:
        return False
    return hmac.compare_digest(hash_token(token), token_hash)


def legacy_token_matches(token: str, legacy_token: str | None) -> bool:
    """Comparación en tiempo constante para filas previas a la migración."""
    if not legacy_token:
        return False
    return hmac.compare_digest(token, legacy_token)


def stored_token_matches(token: str, token_hash: str | None, legacy_token: str | None) -> bool:
    if token_hash:
        return hashes_match(token, token_hash)
    return legacy_token_matches(token, legacy_token)


def token_lookup_filter(model, token: str):
    """
    Busca por hash y, solo mientras existan filas legacy sin hash, por el
    token original. Así se soporta un despliegue gradual con pods antiguos
    escribiendo tokens en texto plano.
    """
    digest = hash_token(token)
    return or_(
        model.token_hash == digest,
        and_(model.token_hash.is_(None), model.token == token),
    )


def claim_single_use_token(db, model, token: str, state_field: str):
    """
    Consume un token de un solo uso de forma condicional.

    Devuelve la fila reclamada o None si ya fue usada, no coincide o otra
    solicitud ganó la carrera. La condición `state == 0` en el UPDATE evita
    que dos transacciones concurrentes consuman el mismo token.
    """
    state_column = getattr(model, state_field)
    row = (
        db.query(model)
        .filter(token_lookup_filter(model, token), state_column == 0)
        .with_for_update()
        .first()
    )
    if row is None or not stored_token_matches(token, row.token_hash, row.token):
        return None

    digest = hash_token(token)
    result = db.execute(
        update(model)
        .where(model.id == row.id, state_column == 0)
        .values({state_field: 1, "token": None, "token_hash": digest})
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return None

    # El UPDATE es Core (no sincroniza la identidad): reflejamos el estado en
    # la instancia para que el commit posterior no reviva valores viejos.
    row.token = None
    row.token_hash = digest
    setattr(row, state_field, 1)
    return row
