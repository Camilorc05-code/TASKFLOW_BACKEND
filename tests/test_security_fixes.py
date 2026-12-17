"""Regresiones de los hallazgos corregidos en la auditoría final."""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request

from app.auth.rate_limit import client_ip
from app.db.database import SessionLocal
from app.models.team_member import PasswordResetToken, TeamInvite, TeamMember

from token_capture import capture_invite_token, capture_reset_token


def _register_and_login(client, *, email=None):
    unique = uuid.uuid4().hex[:8]
    payload = {
        "username": f"fix_{unique}",
        "email": (email or f"{unique}@test.com").lower(),
        "password": "123456",
    }
    assert client.post("/register", json=payload).status_code == 200
    response = client.post(
        "/login", json={"email": payload["email"], "password": payload["password"]}
    )
    assert response.status_code == 200
    body = response.json()
    return {
        "id": body["user"]["id"],
        "email": payload["email"],
        "token": body["access_token"],
    }


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _create_team(client, owner_token, name="Team"):
    response = client.post("/teams/", json={"name": name}, headers=_auth(owner_token))
    assert response.status_code == 201
    return response.json()


def _invite_and_accept(client, team_id, owner, member, monkeypatch):
    captured = capture_invite_token(monkeypatch)
    response = client.post(
        f"/teams/{team_id}/invite",
        json={"email": member["email"]},
        headers=_auth(owner["token"]),
    )
    assert response.status_code == 200
    accepted = client.post(
        f"/teams/invites/accept?token={captured['token']}",
        headers=_auth(member["token"]),
    )
    assert accepted.status_code == 200


# ── S-1: consumo atómico de tokens ─────────────────────────────────────────


def test_concurrent_reset_confirm_consumes_token_once(client, monkeypatch):
    user = _register_and_login(client)
    captured = capture_reset_token(monkeypatch, email_sent=False)
    assert client.post(
        "/reset-password/request", json={"email": user["email"]}
    ).status_code == 200
    token = captured["token"]

    def confirm(index):
        return client.post(
            "/reset-password/confirm",
            json={"token": token, "new_password": f"newpass{index}123"},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(confirm, range(2)))

    assert sorted(codes) == [200, 400]

    db = SessionLocal()
    try:
        reset_rows = db.query(PasswordResetToken).filter(
            PasswordResetToken.user_id == user["id"]
        ).all()
        assert len(reset_rows) == 1
        assert reset_rows[0].used == 1
        assert reset_rows[0].token is None
    finally:
        db.close()


def test_concurrent_invite_accept_creates_one_membership(client, monkeypatch):
    owner = _register_and_login(client)
    invited = _register_and_login(client)
    team = _create_team(client, owner["token"])
    team_id = team["id"]

    captured = capture_invite_token(monkeypatch)
    assert client.post(
        f"/teams/{team_id}/invite",
        json={"email": invited["email"]},
        headers=_auth(owner["token"]),
    ).status_code == 200
    token = captured["token"]

    def accept(_):
        return client.post(
            f"/teams/invites/accept?token={token}",
            headers=_auth(invited["token"]),
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(accept, range(2)))

    assert sorted(codes) == [200, 400]

    db = SessionLocal()
    try:
        memberships = db.query(TeamMember).filter(
            TeamMember.team_id == team_id,
            TeamMember.user_id == invited["id"],
        ).count()
        assert memberships == 1
        invite = db.query(TeamInvite).filter(TeamInvite.team_id == team_id).first()
        assert invite.accepted == 1
        assert invite.token is None
    finally:
        db.close()


def test_duplicate_membership_is_rejected_by_database(client):
    owner = _register_and_login(client)
    team = _create_team(client, owner["token"])

    db = SessionLocal()
    try:
        db.add(TeamMember(team_id=team["id"], user_id=owner["id"], role="member"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db.close()


# ── A-1 / R-2: política 404 vs 403 ─────────────────────────────────────────


def test_outsider_sees_404_member_sees_403(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    outsider = _register_and_login(client)
    team = _create_team(client, owner["token"])
    team_id = team["id"]
    _invite_and_accept(client, team_id, owner, member, monkeypatch)

    sprint = client.post(
        "/backlog/sprints",
        json={"name": "S", "team_id": team_id},
        headers=_auth(owner["token"]),
    )
    assert sprint.status_code == 201
    sprint_id = sprint.json()["id"]

    item = client.post(
        "/backlog/items",
        json={"title": "I", "team_id": team_id, "sprint_id": sprint_id},
        headers=_auth(owner["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]

    task = client.post(
        "/tasks/",
        json={"title": "T", "team_id": team_id},
        headers=_auth(owner["token"]),
    )
    assert task.status_code in (200, 201)
    task_id = task.json()["id"]

    # Externo: mismo resultado que un ID inexistente.
    for path in (
        f"/teams/{team_id}",
        f"/teams/{team_id}/projects",
        f"/backlog/sprints/{sprint_id}",
        f"/backlog/items/{item_id}",
        f"/tasks/{task_id}",
    ):
        assert client.get(path, headers=_auth(outsider["token"])).status_code == 404, path
    assert client.get(
        f"/tasks/?team_id={team_id}", headers=_auth(outsider["token"])
    ).status_code == 404
    assert client.post(
        "/tasks/", json={"title": "X", "team_id": team_id}, headers=_auth(outsider["token"])
    ).status_code == 404

    # Miembro: el recurso existe y se ve; la operación reservada al owner da 403.
    assert client.get(f"/teams/{team_id}", headers=_auth(member["token"])).status_code == 200
    assert client.get(f"/backlog/sprints/{sprint_id}", headers=_auth(member["token"])).status_code == 200
    assert client.post(
        f"/teams/{team_id}/projects", json={"name": "P"}, headers=_auth(member["token"])
    ).status_code == 403
    assert client.put(
        f"/backlog/sprints/{sprint_id}", json={"name": "X"}, headers=_auth(member["token"])
    ).status_code == 403
    assert client.put(
        f"/backlog/items/{item_id}", json={"title": "X"}, headers=_auth(member["token"])
    ).status_code == 403


def test_remove_member_does_not_leak_existence(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    outsider = _register_and_login(client)
    team = _create_team(client, owner["token"])
    team_id = team["id"]
    _invite_and_accept(client, team_id, owner, member, monkeypatch)

    # Miembro no puede expulsar a otro: 404, igual que equipo inexistente.
    assert client.delete(
        f"/teams/{team_id}/members/{owner['id']}", headers=_auth(member["token"])
    ).status_code == 404
    # Externo intentando "salir" de un equipo ajeno: 404.
    assert client.delete(
        f"/teams/{team_id}/members/{outsider['id']}", headers=_auth(outsider["token"])
    ).status_code == 404
    # Equipo inexistente: 404.
    assert client.delete(
        f"/teams/999999/members/{outsider['id']}", headers=_auth(outsider["token"])
    ).status_code == 404
    # Owner sí puede remover al miembro.
    assert client.delete(
        f"/teams/{team_id}/members/{member['id']}", headers=_auth(owner["token"])
    ).status_code == 204


# ── A-2: integridad al mover sprints ───────────────────────────────────────


def test_sprint_move_rejected_when_assignee_is_not_in_target_team(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    team_a = _create_team(client, owner["token"], "A")
    team_b = _create_team(client, owner["token"], "B")
    _invite_and_accept(client, team_a["id"], owner, member, monkeypatch)

    sprint = client.post(
        "/backlog/sprints",
        json={"name": "SA", "team_id": team_a["id"]},
        headers=_auth(owner["token"]),
    )
    sprint_id = sprint.json()["id"]
    item = client.post(
        "/backlog/items",
        json={
            "title": "IA",
            "team_id": team_a["id"],
            "sprint_id": sprint_id,
            "assignee_id": member["id"],
        },
        headers=_auth(owner["token"]),
    )
    assert item.status_code == 201

    rejected = client.put(
        f"/backlog/sprints/{sprint_id}",
        json={"team_id": team_b["id"]},
        headers=_auth(owner["token"]),
    )
    assert rejected.status_code == 400

    db = SessionLocal()
    try:
        from app.models.backlog import Sprint

        current = db.query(Sprint).filter(Sprint.id == sprint_id).first()
        assert current.team_id == team_a["id"]
    finally:
        db.close()

    # Una vez que el responsable también pertenece al destino, el movimiento es válido.
    _invite_and_accept(client, team_b["id"], owner, member, monkeypatch)
    accepted = client.put(
        f"/backlog/sprints/{sprint_id}",
        json={"team_id": team_b["id"]},
        headers=_auth(owner["token"]),
    )
    assert accepted.status_code == 200
    assert accepted.json()["team_id"] == team_b["id"]

    db = SessionLocal()
    try:
        from app.models.backlog import BacklogItem

        moved_item = db.query(BacklogItem).filter(BacklogItem.id == item.json()["id"]).first()
        assert moved_item.team_id == team_b["id"]
        assert moved_item.sprint_id == sprint_id
        assert moved_item.assignee_id == member["id"]
    finally:
        db.close()


# ── R-1: proxies ────────────────────────────────────────────────────────────


def _request_with_forwarded(value, socket_ip="203.0.113.9"):
    headers = [(b"x-forwarded-for", value.encode())] if value is not None else []
    return Request({"type": "http", "headers": headers, "client": (socket_ip, 1234)})


def test_forwarded_for_ignored_by_default():
    request = _request_with_forwarded("198.51.100.10")
    assert client_ip(request) == "203.0.113.9"


def test_forwarded_for_requires_explicit_proxy_count(monkeypatch):
    request = _request_with_forwarded("198.51.100.10")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("TRUST_PROXY_COUNT", "0")
    assert client_ip(request) == "203.0.113.9"


def test_forwarded_for_uses_configured_proxy_depth(monkeypatch):
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("TRUST_PROXY_COUNT", "1")
    request = _request_with_forwarded("198.51.100.10, 203.0.113.9")
    assert client_ip(request) == "203.0.113.9"

    monkeypatch.setenv("TRUST_PROXY_COUNT", "2")
    request = _request_with_forwarded("198.51.100.10, 203.0.113.9")
    assert client_ip(request) == "198.51.100.10"


def test_invalid_forwarded_ip_falls_back_to_socket(monkeypatch):
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("TRUST_PROXY_COUNT", "1")
    request = _request_with_forwarded("not-an-ip")
    assert client_ip(request) == "203.0.113.9"
