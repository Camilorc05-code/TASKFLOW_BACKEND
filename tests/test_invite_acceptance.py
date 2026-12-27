"""Flujo completo: invitación -> registro/aceptación sin cuenta previa."""

import uuid

from sqlalchemy.exc import IntegrityError

from app.auth.hash import verify_password
from app.auth.token_hash import claim_single_use_token
from app.db.database import SessionLocal
from app.models.team_member import TeamInvite, TeamMember
from app.models.user import User
from app.utils.datetime_utils import utcnow
from token_capture import capture_invite_token


def _register_and_login(client, *, email=None, password="123456"):
    unique = uuid.uuid4().hex[:8]
    payload = {
        "username": f"user_{unique}",
        "email": (email or f"{unique}@test.com").lower(),
        "password": password,
    }
    r = client.post("/register", json=payload)
    assert r.status_code == 200
    login = client.post("/login", json={"email": payload["email"], "password": password})
    assert login.status_code == 200
    body = login.json()
    return {
        "user": body["user"],
        "token": body["access_token"],
        "email": payload["email"],
        "password": password,
        "username": payload["username"],
    }


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _setup_invite(client, monkeypatch, *, invited_email=None, team_name="Design Team"):
    owner = _register_and_login(client)
    team = client.post("/teams/", json={"name": team_name}, headers=_auth(owner["token"]))
    assert team.status_code == 201
    team_id = team.json()["id"]
    email = invited_email or f"guest-{uuid.uuid4().hex[:8]}@example.com"
    captured = capture_invite_token(monkeypatch)
    res = client.post(
        f"/teams/{team_id}/invite",
        json={"email": email},
        headers=_auth(owner["token"]),
    )
    assert res.status_code == 200
    return {
        "owner": owner,
        "team_id": team_id,
        "token": captured["token"],
        "email": email,
        "team_name": team_name,
    }


def _db_user(email):
    db = SessionLocal()
    try:
        return db.query(User).filter(User.email == email.lower()).first()
    finally:
        db.close()


def _db_invite(invite_id=None):
    db = SessionLocal()
    try:
        q = db.query(TeamInvite)
        return q.filter(TeamInvite.id == invite_id).first() if invite_id else q.first()
    finally:
        db.close()


def _members(team_id, user_id):
    db = SessionLocal()
    try:
        return db.query(TeamMember).filter(
            TeamMember.team_id == team_id,
            TeamMember.user_id == user_id,
        ).all()
    finally:
        db.close()


def test_new_user_registers_and_accepts_invite_in_one_step(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)
    assert _db_user(ctx["email"]) is None

    preview = client.get("/teams/invites/preview", params={"token": ctx["token"]})
    assert preview.status_code == 200
    assert preview.json() == {
        "email": ctx["email"],
        "team_name": ctx["team_name"],
        "status": "needs_registration",
    }

    res = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"],
        "username": "newmember",
        "password": "securepass123",
    })
    assert res.status_code == 200
    body = res.json()
    assert body["team_id"] == ctx["team_id"]
    assert body["team_name"] == ctx["team_name"]
    assert body["user"]["email"] == ctx["email"]
    assert body["user"]["username"] == "newmember"
    assert body["access_token"]

    user = _db_user(ctx["email"])
    assert user is not None
    assert verify_password("securepass123", user.password)
    assert len(_members(ctx["team_id"], user.id)) == 1
    assert _db_invite().accepted == 1

    # La sesión devuelta funciona y el login posterior también.
    profile = client.get("/profile", headers=_auth(body["access_token"]))
    assert profile.status_code == 200
    assert profile.json()["user"]["email"] == ctx["email"]
    assert client.post("/login", json={"email": ctx["email"], "password": "securepass123"}).status_code == 200


def test_existing_user_logs_in_and_accepts_invite(client, monkeypatch):
    invited = _register_and_login(client)
    ctx = _setup_invite(client, monkeypatch, invited_email=invited["email"])

    preview = client.get("/teams/invites/preview", params={"token": ctx["token"]})
    assert preview.status_code == 200
    assert preview.json()["status"] == "needs_login"

    # El registro no puede usarse para una cuenta ya existente y no quema el token.
    blocked = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "another_name", "password": "123456",
    })
    assert blocked.status_code == 409
    assert "sign in" in blocked.json()["detail"].lower()
    assert _db_invite().accepted == 0

    login = client.post("/login", json={"email": invited["email"], "password": invited["password"]})
    assert login.status_code == 200
    accept = client.post(
        "/teams/invites/accept",
        params={"token": ctx["token"]},
        headers=_auth(login.json()["access_token"]),
    )
    assert accept.status_code == 200
    assert len(_members(ctx["team_id"], invited["user"]["id"])) == 1


def test_different_email_session_gets_clear_403(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)
    other = _register_and_login(client)

    res = client.post(
        "/teams/invites/accept",
        params={"token": ctx["token"]},
        headers=_auth(other["token"]),
    )
    assert res.status_code == 403
    assert "different email address" in res.json()["detail"].lower()
    assert _db_invite().accepted == 0
    assert _db_user(ctx["email"]) is None


def test_registration_email_cannot_be_changed_by_client(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)
    attacker_email = "attacker@example.com"

    res = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"],
        "username": "newmember",
        "password": "securepass123",
        "email": attacker_email,
    })
    assert res.status_code == 200
    assert res.json()["user"]["email"] == ctx["email"]
    assert _db_user(ctx["email"]) is not None
    assert _db_user(attacker_email) is None
    assert client.post("/login", json={"email": attacker_email, "password": "securepass123"}).status_code == 401


def test_invalid_token_rejected(client, monkeypatch):
    _setup_invite(client, monkeypatch)
    bad = "invalid-token-not-in-database-1234567890"
    assert client.get("/teams/invites/preview", params={"token": bad}).status_code == 400
    assert client.post("/teams/invites/accept-registration", json={
        "token": bad, "username": "newmember", "password": "securepass123",
    }).status_code == 400


def test_expired_token_rejected(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)
    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.id == _db_invite().id).first()
        inv.created_at = utcnow() - __import__("datetime").timedelta(hours=73)
        db.commit()
    finally:
        db.close()

    preview = client.get("/teams/invites/preview", params={"token": ctx["token"]})
    assert preview.status_code == 400
    assert "expired" in preview.json()["detail"].lower()

    res = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "newmember", "password": "securepass123",
    })
    assert res.status_code == 400
    assert "expired" in res.json()["detail"].lower()
    assert _db_user(ctx["email"]) is None


def test_revoked_invite_rejected(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)
    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.id == _db_invite().id).first()
        inv.accepted = 2
        db.commit()
    finally:
        db.close()

    preview = client.get("/teams/invites/preview", params={"token": ctx["token"]})
    assert preview.status_code == 400
    assert "revoked" in preview.json()["detail"].lower()

    res = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "newmember", "password": "securepass123",
    })
    assert res.status_code == 400
    assert "revoked" in res.json()["detail"].lower()
    assert _db_user(ctx["email"]) is None


def test_used_invite_does_not_create_second_membership(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)
    first = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "newmember", "password": "securepass123",
    })
    assert first.status_code == 200
    user_id = first.json()["user"]["id"]

    again = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "othername", "password": "securepass123",
    })
    assert again.status_code == 400
    assert "already been used" in again.json()["detail"].lower()
    assert len(_members(ctx["team_id"], user_id)) == 1
    assert client.post("/teams/invites/accept", params={"token": ctx["token"]},
                       headers=_auth(first.json()["access_token"])).status_code == 400


def test_failed_registration_leaves_no_partial_user_and_keeps_token_usable(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)
    taken = _register_and_login(client)

    conflict = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": taken["username"], "password": "securepass123",
    })
    assert conflict.status_code == 409
    assert "username" in conflict.json()["detail"].lower()
    assert _db_user(ctx["email"]) is None
    assert _db_invite().accepted == 0

    ok = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "valid_name", "password": "securepass123",
    })
    assert ok.status_code == 200
    assert ok.json()["user"]["email"] == ctx["email"]


def test_acceptance_joins_only_the_invited_team(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch, team_name="Alpha Team")
    other_team = client.post(
        "/teams/",
        json={"name": "Beta Team"},
        headers=_auth(ctx["owner"]["token"]),
    )
    assert other_team.status_code == 201
    other_team_id = other_team.json()["id"]

    res = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "newmember", "password": "securepass123",
    })
    assert res.status_code == 200
    user_id = res.json()["user"]["id"]
    assert res.json()["team_id"] == ctx["team_id"]
    assert res.json()["team_name"] == "Alpha Team"
    assert len(_members(ctx["team_id"], user_id)) == 1
    assert len(_members(other_team_id, user_id)) == 0


def test_transaction_rollback_on_membership_error_and_concurrent_claim(client, monkeypatch):
    ctx = _setup_invite(client, monkeypatch)

    # 1) Error durante la creación de la membresía: se revierte usuario y token.
    from sqlalchemy.orm import Session as OrmSession

    real_add = OrmSession.add

    def failing_add(self, instance, *args, **kwargs):
        if isinstance(instance, TeamMember):
            raise IntegrityError("INSERT", {}, Exception("simulated"))
        return real_add(self, instance, *args, **kwargs)

    monkeypatch.setattr(OrmSession, "add", failing_add)
    failed = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "newmember", "password": "securepass123",
    })
    assert failed.status_code == 400
    assert _db_user(ctx["email"]) is None
    assert _db_invite().accepted == 0

    monkeypatch.undo()

    # 2) Otra petición reclamó el token primero (carrera): se rechaza sin crear usuario.
    db = SessionLocal()
    try:
        assert claim_single_use_token(db, TeamInvite, ctx["token"], "accepted") is not None
        db.commit()
    finally:
        db.close()

    race = client.post("/teams/invites/accept-registration", json={
        "token": ctx["token"], "username": "newmember", "password": "securepass123",
    })
    assert race.status_code == 400
    assert _db_user(ctx["email"]) is None
