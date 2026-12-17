import uuid
from datetime import timedelta

from jose import jwt

from app.auth.token_hash import hash_token
from app.config import ALGORITHM, SECRET_KEY
from app.db.database import SessionLocal
from app.models.team_member import PasswordResetToken, TeamInvite
from app.utils.datetime_utils import utcnow
from token_capture import capture_invite_token, capture_reset_token


def _register_and_login(client, *, password="123456", email=None):
    unique = uuid.uuid4().hex[:8]
    payload = {
        "username": f"sec_{unique}",
        "email": email or f"sec_{unique}@test.com",
        "password": password,
    }
    assert client.post("/register", json=payload).status_code == 200
    response = client.post(
        "/login", json={"email": payload["email"], "password": password}
    )
    assert response.status_code == 200
    body = response.json()
    return {
        "id": body["user"]["id"],
        "email": payload["email"],
        "password": password,
        "token": body["access_token"],
    }


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _reset_row(user_id):
    db = SessionLocal()
    try:
        return db.query(PasswordResetToken).filter(
            PasswordResetToken.user_id == user_id
        ).order_by(PasswordResetToken.id.desc()).first()
    finally:
        db.close()


def _invite_row(team_id):
    db = SessionLocal()
    try:
        return db.query(TeamInvite).filter(
            TeamInvite.team_id == team_id
        ).order_by(TeamInvite.id.desc()).first()
    finally:
        db.close()


def _enable_rate_limits(monkeypatch, **limits):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "false")
    defaults = {
        "LOGIN_IP_LIMIT": 100,
        "LOGIN_ACCOUNT_LIMIT": 100,
        "RESET_IP_LIMIT": 100,
        "RESET_ACCOUNT_LIMIT": 100,
        "INVITE_IP_LIMIT": 100,
        "INVITE_OWNER_LIMIT": 100,
        "RATE_LIMIT_WINDOW_SECONDS": 300,
    }
    defaults.update(limits)
    for name, value in defaults.items():
        monkeypatch.setenv(name, str(value))


# ── tokens de recuperación ──────────────────────────────────────────────────


def test_reset_token_is_hashed_valid_then_single_use(client, monkeypatch):
    user = _register_and_login(client)
    captured = capture_reset_token(monkeypatch, email_sent=False)

    requested = client.post(
        "/reset-password/request", json={"email": user["email"]}
    )
    assert requested.status_code == 200
    assert "reset_token" not in requested.json()

    token = captured["token"]
    row = _reset_row(user["id"])
    assert row.token is None
    assert row.token_hash == hash_token(token)
    assert row.used == 0

    invalid = client.post(
        "/reset-password/confirm",
        json={"token": "not-the-token", "new_password": "newpass123"},
    )
    assert invalid.status_code == 400
    assert _reset_row(user["id"]).used == 0

    confirmed = client.post(
        "/reset-password/confirm",
        json={"token": token, "new_password": "newpass123"},
    )
    assert confirmed.status_code == 200

    reused = client.post(
        "/reset-password/confirm",
        json={"token": token, "new_password": "otherpass123"},
    )
    assert reused.status_code == 400

    assert client.post(
        "/login", json={"email": user["email"], "password": "newpass123"}
    ).status_code == 200


def test_expired_reset_token_is_invalidated(client, monkeypatch):
    user = _register_and_login(client)
    captured = capture_reset_token(monkeypatch, email_sent=False)
    client.post("/reset-password/request", json={"email": user["email"]})
    token = captured["token"]

    db = SessionLocal()
    try:
        row = db.query(PasswordResetToken).filter(
            PasswordResetToken.token_hash == hash_token(token)
        ).first()
        row.created_at = utcnow() - timedelta(minutes=999)
        db.commit()
    finally:
        db.close()

    response = client.post(
        "/reset-password/confirm",
        json={"token": token, "new_password": "newpass123"},
    )
    assert response.status_code == 400

    row = _reset_row(user["id"])
    assert row.used == 1
    assert row.token is None


def test_legacy_reset_token_is_accepted_and_backfilled(client):
    """Token pendiente creado antes de la migración: sigue funcionando una vez."""
    user = _register_and_login(client)
    legacy_token = "legacy-reset-token-1234567890"

    db = SessionLocal()
    try:
        db.add(PasswordResetToken(user_id=user["id"], token=legacy_token, used=0))
        db.commit()
    finally:
        db.close()

    confirmed = client.post(
        "/reset-password/confirm",
        json={"token": legacy_token, "new_password": "newpass123"},
    )
    assert confirmed.status_code == 200

    row = _reset_row(user["id"])
    assert row.used == 1
    assert row.token is None
    assert row.token_hash == hash_token(legacy_token)


# ── tokens de invitación ────────────────────────────────────────────────────


def test_invite_token_is_hashed_valid_and_single_use(client, monkeypatch):
    owner = _register_and_login(client)
    invited = _register_and_login(client)
    other = _register_and_login(client)

    team = client.post(
        "/teams/", json={"name": "Secure"}, headers=_auth(owner["token"])
    )
    team_id = team.json()["id"]
    captured = capture_invite_token(monkeypatch)
    client.post(
        f"/teams/{team_id}/invite",
        json={"email": invited["email"]},
        headers=_auth(owner["token"]),
    )

    token = captured["token"]
    row = _invite_row(team_id)
    assert row.token is None
    assert row.token_hash == hash_token(token)

    wrong = client.post(
        f"/teams/invites/accept?token={token}", headers=_auth(other["token"])
    )
    assert wrong.status_code == 403
    # Un intento con otro email no quema el enlace.
    assert _invite_row(team_id).accepted == 0

    accepted = client.post(
        f"/teams/invites/accept?token={token}", headers=_auth(invited["token"])
    )
    assert accepted.status_code == 200

    reused = client.post(
        f"/teams/invites/accept?token={token}", headers=_auth(invited["token"])
    )
    assert reused.status_code == 400

    invalid = client.post(
        "/teams/invites/accept?token=invalid-token", headers=_auth(invited["token"])
    )
    assert invalid.status_code == 400


def test_legacy_invite_token_is_accepted_and_backfilled(client):
    owner = _register_and_login(client)
    invited = _register_and_login(client)
    team = client.post(
        "/teams/", json={"name": "Legacy"}, headers=_auth(owner["token"])
    )
    team_id = team.json()["id"]
    legacy_token = "legacy-invite-token-1234567890"

    db = SessionLocal()
    try:
        db.add(TeamInvite(
            team_id=team_id, email=invited["email"], token=legacy_token, accepted=0
        ))
        db.commit()
    finally:
        db.close()

    accepted = client.post(
        f"/teams/invites/accept?token={legacy_token}",
        headers=_auth(invited["token"]),
    )
    assert accepted.status_code == 200

    row = _invite_row(team_id)
    assert row.accepted == 1
    assert row.token is None
    assert row.token_hash == hash_token(legacy_token)


# ── rate limiting ───────────────────────────────────────────────────────────


def test_login_rate_limit_ignores_spoofed_forwarded_ip(client, monkeypatch):
    _enable_rate_limits(monkeypatch, LOGIN_IP_LIMIT=2)

    unique = uuid.uuid4().hex[:8]
    email = f"rate_{unique}@test.com"
    assert client.post("/register", json={
        "username": f"rate_{unique}",
        "email": email,
        "password": "123456",
    }).status_code == 200

    payload = {"email": email, "password": "123456"}
    spoofed = {"X-Forwarded-For": uuid.uuid4().hex}

    assert client.post("/login", json=payload, headers=spoofed).status_code == 200
    assert client.post("/login", json=payload, headers=spoofed).status_code == 200
    limited = client.post("/login", json=payload, headers=spoofed)
    assert limited.status_code == 429
    assert "too many" in limited.json()["detail"].lower()


def test_login_rate_limit_by_account(client, monkeypatch):
    # El login del helper ya consume una solicitud de esta cuenta.
    _enable_rate_limits(monkeypatch, LOGIN_ACCOUNT_LIMIT=3)

    user = _register_and_login(client)
    other = _register_and_login(client)
    payload = {"email": user["email"], "password": user["password"]}

    assert client.post("/login", json=payload).status_code == 200
    assert client.post("/login", json=payload).status_code == 200
    assert client.post("/login", json=payload).status_code == 429
    # Otra cuenta no consume el contador de la primera.
    assert client.post("/login", json={
        "email": other["email"], "password": other["password"]
    }).status_code == 200


def test_password_reset_rate_limit(client, monkeypatch):
    _enable_rate_limits(monkeypatch, RESET_IP_LIMIT=2)
    user = _register_and_login(client)
    capture_reset_token(monkeypatch, email_sent=False)

    for _ in range(2):
        assert client.post(
            "/reset-password/request", json={"email": user["email"]}
        ).status_code == 200

    limited = client.post(
        "/reset-password/request", json={"email": user["email"]}
    )
    assert limited.status_code == 429


def test_invite_rate_limit(client, monkeypatch):
    _enable_rate_limits(monkeypatch, INVITE_IP_LIMIT=2)
    owner = _register_and_login(client)
    capture_invite_token(monkeypatch)

    team = client.post(
        "/teams/", json={"name": "Limited"}, headers=_auth(owner["token"])
    )
    team_id = team.json()["id"]

    for index in range(2):
        response = client.post(
            f"/teams/{team_id}/invite",
            json={"email": f"invited{index}@test.com"},
            headers=_auth(owner["token"]),
        )
        assert response.status_code == 200

    limited = client.post(
        f"/teams/{team_id}/invite",
        json={"email": "invited2@test.com"},
        headers=_auth(owner["token"]),
    )
    assert limited.status_code == 429


# ── revocación de JWT ───────────────────────────────────────────────────────


def test_change_password_revokes_only_that_user(client):
    user = _register_and_login(client)
    other = _register_and_login(client)

    changed = client.post(
        "/change-password",
        json={
            "current_password": user["password"],
            "new_password": "changed123",
        },
        headers=_auth(user["token"]),
    )
    assert changed.status_code == 200
    fresh_token = changed.json()["access_token"]

    assert client.get("/profile", headers=_auth(user["token"])).status_code == 401
    assert client.get("/profile", headers=_auth(fresh_token)).status_code == 200
    # La sesión de otro usuario no se toca.
    assert client.get("/profile", headers=_auth(other["token"])).status_code == 200
    assert client.post(
        "/login", json={"email": user["email"], "password": "changed123"}
    ).status_code == 200


def test_password_reset_revokes_previous_jwt(client, monkeypatch):
    user = _register_and_login(client)
    other = _register_and_login(client)
    captured = capture_reset_token(monkeypatch, email_sent=False)

    client.post("/reset-password/request", json={"email": user["email"]})
    confirmed = client.post(
        "/reset-password/confirm",
        json={"token": captured["token"], "new_password": "reset123"},
    )
    assert confirmed.status_code == 200

    assert client.get("/profile", headers=_auth(user["token"])).status_code == 401
    assert client.get("/profile", headers=_auth(other["token"])).status_code == 200
    assert client.post(
        "/login", json={"email": user["email"], "password": "reset123"}
    ).status_code == 200


def test_legacy_jwt_is_valid_until_password_change(client):
    user = _register_and_login(client)
    legacy_token = jwt.encode(
        {
            "sub": user["email"],
            "uid": user["id"],
            "exp": utcnow() + timedelta(minutes=60),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )

    assert client.get("/profile", headers=_auth(legacy_token)).status_code == 200

    changed = client.post(
        "/change-password",
        json={
            "current_password": user["password"],
            "new_password": "legacy123",
        },
        headers=_auth(legacy_token),
    )
    assert changed.status_code == 200
    assert client.get("/profile", headers=_auth(legacy_token)).status_code == 401
    assert client.get(
        "/profile", headers=_auth(changed.json()["access_token"])
    ).status_code == 200


def test_password_change_invalidates_pending_reset_links(client, monkeypatch):
    user = _register_and_login(client)
    captured = capture_reset_token(monkeypatch, email_sent=False)
    client.post("/reset-password/request", json={"email": user["email"]})
    token = captured["token"]

    changed = client.post(
        "/change-password",
        json={
            "current_password": user["password"],
            "new_password": "changed123",
        },
        headers=_auth(user["token"]),
    )
    assert changed.status_code == 200

    response = client.post(
        "/reset-password/confirm",
        json={"token": token, "new_password": "other123"},
    )
    assert response.status_code == 400
