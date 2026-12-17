import uuid
from datetime import timedelta

from app.utils.datetime_utils import utcnow


def _register(client, *, username=None, email=None, password="123456"):
    unique = uuid.uuid4().hex[:8]
    payload = {
        "username": username or f"user_{unique}",
        "email": email or f"{unique}@test.com",
        "password": password,
    }
    r = client.post("/register", json=payload)
    return r, payload


def test_register(client):
    r, _ = _register(client)
    assert r.status_code == 200


def test_login(client):
    r, payload = _register(client)
    assert r.status_code == 200

    response = client.post(
        "/login",
        json={"email": payload["email"], "password": payload["password"]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert "access_token" in body
    assert body["user"]["email"] == payload["email"]


def test_login_normalizes_email_case(client):
    _, payload = _register(client, email="CaseUser@Test.com")

    response = client.post(
        "/login",
        json={"email": " caseuser@test.com ", "password": payload["password"]},
    )

    assert response.status_code == 200


def test_reset_password_request_does_not_leak_token_by_default(client, monkeypatch):
    _, payload = _register(client)

    # Even if email sending fails, default behavior must not expose token.
    monkeypatch.setattr("app.routes.auth.send_password_reset_email", lambda **kwargs: False)

    response = client.post("/reset-password/request", json={"email": payload["email"]})

    assert response.status_code == 200
    body = response.json()
    assert "reset_token" not in body
    assert "message" in body


def test_reset_password_request_unknown_email_is_generic(client):
    response = client.post("/reset-password/request", json={"email": "missing@example.com"})
    assert response.status_code == 200
    assert "reset_token" not in response.json()


def test_reset_password_confirm_expired_token_invalidated(client, monkeypatch):
    _, payload = _register(client)
    monkeypatch.setattr("app.routes.auth.send_password_reset_email", lambda **kwargs: False)

    # create token directly in DB to control created_at
    from app.db.database import SessionLocal
    from app.models.team_member import PasswordResetToken
    from app.models.user import User

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == payload["email"]).first()
        token = PasswordResetToken(user_id=user.id, token="expired-token-1234567890", used=0)
        db.add(token)
        db.commit()
        token_id = token.id
    finally:
        db.close()

    # Forzar expiración (sin depender del clock interno del modelo).
    db = SessionLocal()
    try:
        t = db.query(PasswordResetToken).filter(PasswordResetToken.id == token_id).first()
        t.created_at = utcnow() - timedelta(minutes=999)
        db.commit()
    finally:
        db.close()

    res = client.post(
        "/reset-password/confirm",
        json={"token": "expired-token-1234567890", "new_password": "newpass123"},
    )
    assert res.status_code == 400
    assert "invalid" in res.json()["detail"].lower()

    db = SessionLocal()
    try:
        t = db.query(PasswordResetToken).filter(PasswordResetToken.id == token_id).first()
        assert t.used == 1
        assert t.token is None
    finally:
        db.close()


def test_reset_password_confirm_without_created_at_is_invalid(client):
    _, payload = _register(client)
    from app.db.database import SessionLocal
    from app.models.team_member import PasswordResetToken
    from app.models.user import User

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == payload["email"]).first()
        token = PasswordResetToken(user_id=user.id, token="nodate-token-1234567890", used=0)
        db.add(token)
        db.commit()
        token_id = token.id
    finally:
        db.close()

    # Simula token malformado/sin fecha (legacy/corrupción): debe rechazarse.
    db = SessionLocal()
    try:
        t = db.query(PasswordResetToken).filter(PasswordResetToken.id == token_id).first()
        t.created_at = None
        db.commit()
    finally:
        db.close()

    res = client.post(
        "/reset-password/confirm",
        json={"token": "nodate-token-1234567890", "new_password": "newpass123"},
    )
    assert res.status_code == 400
    assert "invalid" in res.json()["detail"].lower()

    db = SessionLocal()
    try:
        t = db.query(PasswordResetToken).filter(PasswordResetToken.id == token_id).first()
        assert t.used == 1
        assert t.token is None
    finally:
        db.close()
