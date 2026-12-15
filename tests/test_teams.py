import uuid

from app.db.database import SessionLocal
from app.models.team_member import TeamInvite


def _register_and_login(client, *, username=None, email=None, password="123456"):
    unique = uuid.uuid4().hex[:8]
    payload = {
        "username": username or f"user_{unique}",
        "email": (email or f"{unique}@test.com").lower(),
        "password": password,
    }
    assert client.post("/register", json=payload).status_code == 200
    login = client.post("/login", json={"email": payload["email"], "password": payload["password"]})
    assert login.status_code == 200
    body = login.json()
    return {"user": body["user"], "token": body["access_token"], "email": payload["email"]}


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_team_access_and_projects(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    outsider = _register_and_login(client)

    monkeypatch.setattr("app.routes.team.send_team_invite_email", lambda **kwargs: True)

    team = client.post("/teams/", json={"name": "Alpha", "description": "d"}, headers=_auth(owner["token"]))
    assert team.status_code == 201
    team_id = team.json()["id"]

    # Owner can list/get.
    assert client.get("/teams/", headers=_auth(owner["token"])).status_code == 200
    assert client.get(f"/teams/{team_id}", headers=_auth(owner["token"])).status_code == 200

    # Outsider cannot access.
    assert client.get(f"/teams/{team_id}", headers=_auth(outsider["token"])).status_code == 403
    assert client.get(f"/teams/{team_id}/projects", headers=_auth(outsider["token"])).status_code == 403

    # Invite member and accept.
    invite_res = client.post(
        f"/teams/{team_id}/invite",
        json={"email": member["email"]},
        headers=_auth(owner["token"]),
    )
    assert invite_res.status_code == 200
    assert "invite_token" not in invite_res.json()

    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.team_id == team_id, TeamInvite.accepted == 0).first()
        token = inv.token
    finally:
        db.close()

    accept = client.post(f"/teams/invites/accept?token={token}", headers=_auth(member["token"]))
    assert accept.status_code == 200

    # Member can access team/projects but cannot create invite.
    assert client.get(f"/teams/{team_id}", headers=_auth(member["token"])).status_code == 200
    project = client.post(
        f"/teams/{team_id}/projects",
        json={"name": "Project 1"},
        headers=_auth(member["token"]),
    )
    assert project.status_code == 201
    projects = client.get(f"/teams/{team_id}/projects", headers=_auth(member["token"]))
    assert projects.status_code == 200
    assert len(projects.json()) == 1

    forbidden_invite = client.post(
        f"/teams/{team_id}/invite",
        json={"email": outsider["email"]},
        headers=_auth(member["token"]),
    )
    assert forbidden_invite.status_code == 403


def test_invite_without_created_at_is_invalid(client, monkeypatch):
    owner = _register_and_login(client)
    invited = _register_and_login(client)

    monkeypatch.setattr("app.routes.team.send_team_invite_email", lambda **kwargs: True)
    team = client.post("/teams/", json={"name": "NoDate"}, headers=_auth(owner["token"]))
    team_id = team.json()["id"]
    res = client.post(f"/teams/{team_id}/invite", json={"email": invited["email"]}, headers=_auth(owner["token"]))
    assert res.status_code == 200

    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.team_id == team_id, TeamInvite.accepted == 0).first()
        inv.created_at = None
        token = inv.token
        db.commit()
        invite_id = inv.id
    finally:
        db.close()

    resp = client.post(f"/teams/invites/accept?token={token}", headers=_auth(invited["token"]))
    assert resp.status_code == 400
    assert "invalid" in resp.json()["detail"].lower()

    # Token must be invalidated (not reusable / not pending).
    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.id == invite_id).first()
        assert inv.accepted == 2
    finally:
        db.close()
