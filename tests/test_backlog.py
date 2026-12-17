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


def test_sprint_crud_and_item_flow(client):
    owner = _register_and_login(client)
    other = _register_and_login(client)

    sprint = client.post(
        "/backlog/sprints",
        json={"name": "Sprint 1", "goal": "g", "status": "planning"},
        headers=_auth(owner["token"]),
    )
    assert sprint.status_code == 201
    sprint_id = sprint.json()["id"]

    listed = client.get("/backlog/sprints", headers=_auth(owner["token"]))
    assert listed.status_code == 200
    assert any(s["id"] == sprint_id for s in listed.json())

    got = client.get(f"/backlog/sprints/{sprint_id}", headers=_auth(owner["token"]))
    assert got.status_code == 200

    # Other user cannot access owner's sprint.
    assert client.get(f"/backlog/sprints/{sprint_id}", headers=_auth(other["token"])).status_code == 404

    updated = client.put(
        f"/backlog/sprints/{sprint_id}",
        json={"name": "Sprint 1b", "status": "active"},
        headers=_auth(owner["token"]),
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Sprint 1b"
    assert updated.json()["status"] == "active"

    # Create backlog item and move it to sprint.
    item = client.post(
        "/backlog/items",
        json={"title": "Story 1", "item_type": "story", "priority": "high"},
        headers=_auth(owner["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]

    moved = client.patch(
        f"/backlog/items/{item_id}/move",
        json={"sprint_id": sprint_id},
        headers=_auth(owner["token"]),
    )
    assert moved.status_code == 200
    assert moved.json()["sprint_id"] == sprint_id
    assert moved.json()["status"] == "todo"

    items = client.get(f"/backlog/items?sprint_id={sprint_id}", headers=_auth(owner["token"]))
    assert items.status_code == 200
    assert len(items.json()) == 1

    # Update item.
    upd_item = client.put(
        f"/backlog/items/{item_id}",
        json={"status": "in_progress", "story_points": 3},
        headers=_auth(owner["token"]),
    )
    assert upd_item.status_code == 200
    assert upd_item.json()["status"] == "in_progress"
    assert upd_item.json()["story_points"] == 3

    # Delete sprint: item should go back to backlog.
    delete = client.delete(f"/backlog/sprints/{sprint_id}", headers=_auth(owner["token"]))
    assert delete.status_code == 204

    item_after = client.get(f"/backlog/items/{item_id}", headers=_auth(owner["token"]))
    assert item_after.status_code == 200
    assert item_after.json()["sprint_id"] is None
    assert item_after.json()["status"] == "backlog"

    # Delete item.
    del_item = client.delete(f"/backlog/items/{item_id}", headers=_auth(owner["token"]))
    assert del_item.status_code == 204
    assert client.get(f"/backlog/items/{item_id}", headers=_auth(owner["token"])).status_code == 404


def test_backlog_team_access_validation(client):
    owner = _register_and_login(client)
    outsider = _register_and_login(client)

    team = client.post("/teams/", json={"name": "Team B"}, headers=_auth(owner["token"]))
    assert team.status_code == 201
    team_id = team.json()["id"]

    # Outsider cannot create sprint for a team they don't belong to.
    forbidden = client.post(
        "/backlog/sprints",
        json={"name": "S", "team_id": team_id},
        headers=_auth(outsider["token"]),
    )
    assert forbidden.status_code == 404

    # Owner can create sprint and item for own team.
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
