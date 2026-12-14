import uuid
from datetime import datetime, timedelta

from app.models.team_member import TeamInvite
from app.db.database import SessionLocal


def _register_and_login(client, *, username=None, email=None, password="123456"):
    unique = uuid.uuid4().hex[:8]
    payload = {
        "username": username or f"user_{unique}",
        "email": (email or f"{unique}@test.com").lower(),
        "password": password,
    }
    r = client.post("/register", json=payload)
    assert r.status_code == 200
    login = client.post("/login", json={"email": payload["email"], "password": payload["password"]})
    assert login.status_code == 200
    body = login.json()
    return {
        "user": body["user"],
        "token": body["access_token"],
        "email": payload["email"],
        "password": payload["password"],
        "username": payload["username"],
    }


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_invite_response_does_not_expose_token(client, monkeypatch):
    owner = _register_and_login(client)
    invited = _register_and_login(client)

    team = client.post("/teams/", json={"name": "Team A"}, headers=_auth(owner["token"]))
    assert team.status_code == 201
    team_id = team.json()["id"]

    # Avoid real email sending
    monkeypatch.setattr("app.routes.team.send_team_invite_email", lambda **kwargs: True)

    res = client.post(
        f"/teams/{team_id}/invite",
        json={"email": invited["email"]},
        headers=_auth(owner["token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["email_sent"] is True
    assert "invite_token" not in body
    assert "token" not in body

    # Token exists in DB (internal), but was not leaked.
    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.team_id == team_id).first()
        assert inv is not None
        assert inv.email == invited["email"]
        assert inv.token
    finally:
        db.close()


def test_invite_accept_requires_invited_email_and_is_single_use(client, monkeypatch):
    owner = _register_and_login(client)
    invited = _register_and_login(client)
    other = _register_and_login(client)

    team = client.post("/teams/", json={"name": "Team B"}, headers=_auth(owner["token"]))
    team_id = team.json()["id"]

    monkeypatch.setattr("app.routes.team.send_team_invite_email", lambda **kwargs: True)
    res = client.post(
        f"/teams/{team_id}/invite",
        json={"email": invited["email"]},
        headers=_auth(owner["token"]),
    )
    assert res.status_code == 200

    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.team_id == team_id, TeamInvite.accepted == 0).first()
        token = inv.token
    finally:
        db.close()

    # Wrong user cannot accept.
    wrong = client.post(f"/teams/invites/accept?token={token}", headers=_auth(other["token"]))
    assert wrong.status_code == 403

    # Correct user accepts.
    ok = client.post(f"/teams/invites/accept?token={token}", headers=_auth(invited["token"]))
    assert ok.status_code == 200

    # Token cannot be reused.
    reuse = client.post(f"/teams/invites/accept?token={token}", headers=_auth(invited["token"]))
    assert reuse.status_code == 400


def test_expired_invite_cannot_be_accepted(client, monkeypatch):
    owner = _register_and_login(client)
    invited = _register_and_login(client)

    team = client.post("/teams/", json={"name": "Team C"}, headers=_auth(owner["token"]))
    team_id = team.json()["id"]

    monkeypatch.setattr("app.routes.team.send_team_invite_email", lambda **kwargs: True)
    client.post(
        f"/teams/{team_id}/invite",
        json={"email": invited["email"]},
        headers=_auth(owner["token"]),
    )

    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.team_id == team_id, TeamInvite.accepted == 0).first()
        inv.created_at = datetime.utcnow() - timedelta(hours=73)
        token = inv.token
        db.commit()
    finally:
        db.close()

    res = client.post(f"/teams/invites/accept?token={token}", headers=_auth(invited["token"]))
    assert res.status_code == 400
    assert "expired" in res.json()["detail"].lower()
