import uuid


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


def test_task_crud_and_visibility(client):
    owner = _register_and_login(client)
    other = _register_and_login(client)

    created = client.post(
        "/tasks/",
        json={"title": "My task", "description": "d", "status": "todo", "priority": "high"},
        headers=_auth(owner["token"]),
    )
    assert created.status_code == 200
    task_id = created.json()["id"]

    listed = client.get("/tasks/", headers=_auth(owner["token"]))
    assert listed.status_code == 200
    assert any(t["id"] == task_id for t in listed.json())

    # Other user must not see owner's personal task.
    other_list = client.get("/tasks/", headers=_auth(other["token"]))
    assert other_list.status_code == 200
    assert all(t["id"] != task_id for t in other_list.json())

    fetched = client.get(f"/tasks/{task_id}", headers=_auth(owner["token"]))
    assert fetched.status_code == 200
    assert fetched.json()["title"] == "My task"

    updated = client.put(
        f"/tasks/{task_id}",
        json={"status": "in_progress", "title": "Updated"},
        headers=_auth(owner["token"]),
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "in_progress"
    assert updated.json()["title"] == "Updated"

    # Other user cannot update/delete.
    forbidden = client.put(
        f"/tasks/{task_id}", json={"status": "done"}, headers=_auth(other["token"])
    )
    assert forbidden.status_code == 404

    deleted = client.delete(f"/tasks/{task_id}", headers=_auth(owner["token"]))
    assert deleted.status_code == 200

    missing = client.get(f"/tasks/{task_id}", headers=_auth(owner["token"]))
    assert missing.status_code == 404


def test_task_team_project_and_assignee_permissions(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    outsider = _register_and_login(client)

    monkeypatch.setattr("app.routes.team.send_team_invite_email", lambda **kwargs: True)

    team = client.post("/teams/", json={"name": "Team T"}, headers=_auth(owner["token"]))
    assert team.status_code == 201
    team_id = team.json()["id"]

    # Invite and accept member.
    invite = client.post(
        f"/teams/{team_id}/invite",
        json={"email": member["email"]},
        headers=_auth(owner["token"]),
    )
    assert invite.status_code == 200
    # fetch token from DB via accept flow is not possible (secure). Instead create a new invite and read DB.
    from app.db.database import SessionLocal
    from app.models.team_member import TeamInvite
    db = SessionLocal()
    try:
        inv = db.query(TeamInvite).filter(TeamInvite.team_id == team_id, TeamInvite.accepted == 0).first()
        token = inv.token
    finally:
        db.close()
    accepted = client.post(f"/teams/invites/accept?token={token}", headers=_auth(member["token"]))
    assert accepted.status_code == 200

    # Project in team.
    project = client.post(
        f"/teams/{team_id}/projects",
        json={"name": "P1"},
        headers=_auth(owner["token"]),
    )
    assert project.status_code == 201
    project_id = project.json()["id"]

    # Owner can create team task assigned to member.
    created = client.post(
        "/tasks/",
        json={
            "title": "Team task",
            "team_id": team_id,
            "project_id": project_id,
            "assigned_to": member["user"]["id"],
        },
        headers=_auth(owner["token"]),
    )
    assert created.status_code == 200
    task_id = created.json()["id"]

    # Member (team member) can see team task.
    member_visible = client.get("/tasks/", headers=_auth(member["token"]))
    assert any(t["id"] == task_id for t in member_visible.json())

    # Outsider cannot create task in team they don't belong to.
    forbidden_create = client.post(
        "/tasks/",
        json={"title": "bad", "team_id": team_id},
        headers=_auth(outsider["token"]),
    )
    assert forbidden_create.status_code == 403

    # Cannot assign to non-member.
    bad_assignee = client.put(
        f"/tasks/{task_id}",
        json={"assigned_to": outsider["user"]["id"]},
        headers=_auth(owner["token"]),
    )
    assert bad_assignee.status_code == 400
