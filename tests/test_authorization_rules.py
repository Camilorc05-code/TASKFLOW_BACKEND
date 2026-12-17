import uuid

from token_capture import capture_invite_token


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


def _create_team(client, owner_token, name="Team A"):
    res = client.post("/teams/", json={"name": name}, headers=_auth(owner_token))
    assert res.status_code == 201
    return res.json()


def _invite_and_accept(client, team_id, owner, member, monkeypatch):
    captured = capture_invite_token(monkeypatch)
    res = client.post(
        f"/teams/{team_id}/invite",
        json={"email": member["email"]},
        headers=_auth(owner["token"]),
    )
    assert res.status_code == 200
    accepted = client.post(
        f"/teams/invites/accept?token={captured['token']}",
        headers=_auth(member["token"]),
    )
    assert accepted.status_code == 200


def test_project_permissions_owner_vs_member(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    team = _create_team(client, owner["token"])
    team_id = team["id"]
    _invite_and_accept(client, team_id, owner, member, monkeypatch)

    # Owner can create project.
    created = client.post(
        f"/teams/{team_id}/projects",
        json={"name": "Proj", "description": "d"},
        headers=_auth(owner["token"]),
    )
    assert created.status_code == 201

    # Member can view projects.
    listed = client.get(f"/teams/{team_id}/projects", headers=_auth(member["token"]))
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    # Member cannot create project.
    forbidden = client.post(
        f"/teams/{team_id}/projects",
        json={"name": "Nope"},
        headers=_auth(member["token"]),
    )
    assert forbidden.status_code == 403


def test_backlog_and_sprints_permissions(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    outsider = _register_and_login(client)
    team = _create_team(client, owner["token"])
    team_id = team["id"]
    _invite_and_accept(client, team_id, owner, member, monkeypatch)

    # Owner creates sprint.
    sprint = client.post(
        "/backlog/sprints",
        json={"name": "Sprint 1", "team_id": team_id},
        headers=_auth(owner["token"]),
    )
    assert sprint.status_code == 201
    sprint_id = sprint.json()["id"]

    # Member can view sprints but cannot create/update/delete.
    assert client.get(f"/backlog/sprints?team_id={team_id}", headers=_auth(member["token"])).status_code == 200
    assert client.post(
        "/backlog/sprints", json={"name": "X", "team_id": team_id}, headers=_auth(member["token"])
    ).status_code == 403
    assert client.put(
        f"/backlog/sprints/{sprint_id}", json={"name": "X"}, headers=_auth(member["token"])
    ).status_code == 403
    assert client.delete(f"/backlog/sprints/{sprint_id}", headers=_auth(member["token"])).status_code == 403

    # Owner creates backlog item.
    item = client.post(
        "/backlog/items",
        json={"title": "Story", "team_id": team_id, "sprint_id": sprint_id},
        headers=_auth(owner["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]

    # Member can view backlog but cannot modify.
    assert client.get(f"/backlog/items?team_id={team_id}", headers=_auth(member["token"])).status_code == 200
    assert client.post(
        "/backlog/items", json={"title": "No", "team_id": team_id}, headers=_auth(member["token"])
    ).status_code == 403
    assert client.put(
        f"/backlog/items/{item_id}", json={"title": "No"}, headers=_auth(member["token"])
    ).status_code == 403
    assert client.patch(
        f"/backlog/items/{item_id}/move", json={"sprint_id": None}, headers=_auth(member["token"])
    ).status_code == 403
    assert client.delete(f"/backlog/items/{item_id}", headers=_auth(member["token"])).status_code == 403

    # Outsider cannot access team backlog resources: same 404 as missing IDs.
    assert client.get(f"/backlog/sprints?team_id={team_id}", headers=_auth(outsider["token"])).status_code == 404
    assert client.get(f"/backlog/items?team_id={team_id}", headers=_auth(outsider["token"])).status_code == 404
    assert client.get(f"/backlog/sprints/{sprint_id}", headers=_auth(outsider["token"])).status_code == 404
    assert client.get(f"/backlog/items/{item_id}", headers=_auth(outsider["token"])).status_code == 404


def test_task_permissions_member_own_vs_others(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    other_member = _register_and_login(client)
    outsider = _register_and_login(client)
    team = _create_team(client, owner["token"])
    team_id = team["id"]
    _invite_and_accept(client, team_id, owner, member, monkeypatch)
    _invite_and_accept(client, team_id, owner, other_member, monkeypatch)

    # Member can create task (assigned to self).
    created = client.post(
        "/tasks/",
        json={"title": "Mine", "team_id": team_id, "assigned_to": member["user"]["id"]},
        headers=_auth(member["token"]),
    )
    assert created.status_code == 201 or created.status_code == 200
    my_task_id = created.json()["id"]

    # Member cannot create task assigned to another user.
    forbidden_assign = client.post(
        "/tasks/",
        json={"title": "Not mine", "team_id": team_id, "assigned_to": other_member["user"]["id"]},
        headers=_auth(member["token"]),
    )
    assert forbidden_assign.status_code == 403

    # Owner creates task assigned to other member.
    owners_task = client.post(
        "/tasks/",
        json={"title": "Other's", "team_id": team_id, "assigned_to": other_member["user"]["id"]},
        headers=_auth(owner["token"]),
    )
    assert owners_task.status_code in (200, 201)
    other_task_id = owners_task.json()["id"]

    # Member can view team tasks.
    listed = client.get(f"/tasks/?team_id={team_id}", headers=_auth(member["token"]))
    assert listed.status_code == 200
    ids = {t["id"] for t in listed.json()}
    assert my_task_id in ids and other_task_id in ids

    # Member can edit own assigned task.
    ok = client.put(
        f"/tasks/{my_task_id}",
        json={"status": "in_progress", "title": "Mine updated"},
        headers=_auth(member["token"]),
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "in_progress"

    # Member cannot edit someone else's task.
    no = client.put(
        f"/tasks/{other_task_id}",
        json={"title": "hack"},
        headers=_auth(member["token"]),
    )
    assert no.status_code == 403

    # Member cannot reassign their own task / move team relation.
    no_reassign = client.put(
        f"/tasks/{my_task_id}",
        json={"assigned_to": other_member["user"]["id"]},
        headers=_auth(member["token"]),
    )
    assert no_reassign.status_code == 403
    no_move = client.put(
        f"/tasks/{my_task_id}",
        json={"team_id": None},
        headers=_auth(member["token"]),
    )
    assert no_move.status_code == 403

    # Member cannot delete someone else's task, but can delete own.
    assert client.delete(f"/tasks/{other_task_id}", headers=_auth(member["token"])).status_code == 403
    assert client.delete(f"/tasks/{my_task_id}", headers=_auth(member["token"])).status_code == 200

    # Owner can edit/delete any team task.
    assert client.put(
        f"/tasks/{other_task_id}", json={"status": "done"}, headers=_auth(owner["token"])
    ).status_code == 200
    assert client.delete(f"/tasks/{other_task_id}", headers=_auth(owner["token"])).status_code == 200

    # Outsider cannot access team task by ID (no leak).
    created2 = client.post(
        "/tasks/",
        json={"title": "Secret", "team_id": team_id},
        headers=_auth(owner["token"]),
    )
    secret_id = created2.json()["id"]
    assert client.get(f"/tasks/{secret_id}", headers=_auth(outsider["token"])).status_code == 404
    assert client.put(f"/tasks/{secret_id}", json={"title": "x"}, headers=_auth(outsider["token"])).status_code == 404
    assert client.delete(f"/tasks/{secret_id}", headers=_auth(outsider["token"])).status_code == 404


def test_task_relation_manipulation_is_blocked(client, monkeypatch):
    owner_a = _register_and_login(client)
    owner_b = _register_and_login(client)
    member_a = _register_and_login(client)
    outsider = _register_and_login(client)

    team_a = _create_team(client, owner_a["token"], "Team A")
    team_b = _create_team(client, owner_b["token"], "Team B")
    _invite_and_accept(client, team_a["id"], owner_a, member_a, monkeypatch)

    project_a = client.post(
        f"/teams/{team_a['id']}/projects",
        json={"name": "Project A"},
        headers=_auth(owner_a["token"]),
    )
    project_b = client.post(
        f"/teams/{team_b['id']}/projects",
        json={"name": "Project B"},
        headers=_auth(owner_b["token"]),
    )
    assert project_a.status_code == 201
    assert project_b.status_code == 201

    # Tarea sin asignar: ningún miembro puede editarla/borrarla.
    unassigned = client.post(
        "/tasks/",
        json={"title": "Unassigned", "team_id": team_a["id"]},
        headers=_auth(owner_a["token"]),
    )
    assert unassigned.status_code in (200, 201)
    unassigned_id = unassigned.json()["id"]
    assert client.put(
        f"/tasks/{unassigned_id}", json={"title": "hack"}, headers=_auth(member_a["token"])
    ).status_code == 403
    assert client.delete(f"/tasks/{unassigned_id}", headers=_auth(member_a["token"])).status_code == 403

    # Miembro: no puede inyectar relaciones aunque acompañen campos permitidos.
    own = client.post(
        "/tasks/",
        json={
            "title": "Mine",
            "team_id": team_a["id"],
            "assigned_to": member_a["user"]["id"],
        },
        headers=_auth(member_a["token"]),
    )
    assert own.status_code in (200, 201)
    own_id = own.json()["id"]
    hostile_payloads = [
        {"title": "x", "project_id": project_b.json()["id"]},
        {"title": "x", "assigned_to": outsider["user"]["id"]},
        {"title": "x", "team_id": team_b["id"]},
    ]
    for payload in hostile_payloads:
        assert client.put(
            f"/tasks/{own_id}", json=payload, headers=_auth(member_a["token"])
        ).status_code == 403

    # Miembro: no puede crear con proyecto/equipo/assignee de otro equipo.
    assert client.post(
        "/tasks/",
        json={"title": "Bad", "team_id": team_a["id"], "project_id": project_b.json()["id"]},
        headers=_auth(member_a["token"]),
    ).status_code == 404
    assert client.post(
        "/tasks/",
        json={"title": "Bad", "team_id": team_a["id"], "assigned_to": outsider["user"]["id"]},
        headers=_auth(member_a["token"]),
    ).status_code == 403
    assert client.post(
        "/tasks/", json={"title": "Bad", "team_id": team_b["id"]}, headers=_auth(member_a["token"])
    ).status_code == 404

    # Owner: no puede mover la tarea a un equipo que no administra ni colgar
    # relaciones de otro equipo.
    assert client.put(
        f"/tasks/{unassigned_id}", json={"team_id": team_b["id"]}, headers=_auth(owner_a["token"])
    ).status_code == 404
    assert client.put(
        f"/tasks/{unassigned_id}", json={"project_id": project_b.json()["id"]},
        headers=_auth(owner_a["token"]),
    ).status_code == 404
    assert client.put(
        f"/tasks/{unassigned_id}", json={"assigned_to": outsider["user"]["id"]},
        headers=_auth(owner_a["token"]),
    ).status_code == 400


def test_membership_revocation_removes_access_immediately(client, monkeypatch):
    owner = _register_and_login(client)
    member = _register_and_login(client)
    team = _create_team(client, owner["token"])
    team_id = team["id"]
    _invite_and_accept(client, team_id, owner, member, monkeypatch)

    task = client.post(
        "/tasks/",
        json={
            "title": "Assigned",
            "team_id": team_id,
            "assigned_to": member["user"]["id"],
        },
        headers=_auth(owner["token"]),
    )
    assert task.status_code in (200, 201)
    task_id = task.json()["id"]

    assert client.get(f"/tasks/{task_id}", headers=_auth(member["token"])).status_code == 200
    assert client.put(
        f"/tasks/{task_id}", json={"status": "in_progress"}, headers=_auth(member["token"])
    ).status_code == 200

    removed = client.delete(
        f"/teams/{team_id}/members/{member['user']['id']}", headers=_auth(owner["token"])
    )
    assert removed.status_code == 204

    # Sin membresía, se pierde acceso en el acto.
    assert client.get(f"/teams/{team_id}", headers=_auth(member["token"])).status_code == 404
    assert all(t["id"] != team_id for t in client.get("/teams/", headers=_auth(member["token"])).json())
    assert client.get(f"/tasks/?team_id={team_id}", headers=_auth(member["token"])).status_code == 404
    assert client.get(f"/tasks/{task_id}", headers=_auth(member["token"])).status_code == 404
    assert client.put(
        f"/tasks/{task_id}", json={"title": "x"}, headers=_auth(member["token"])
    ).status_code == 404
    assert client.delete(f"/tasks/{task_id}", headers=_auth(member["token"])).status_code == 404
    assert client.get(
        f"/backlog/sprints?team_id={team_id}", headers=_auth(member["token"])
    ).status_code == 404

    # La tarea sigue existiendo, pero queda sin asignado.
    still_there = client.get(f"/tasks/{task_id}", headers=_auth(owner["token"]))
    assert still_there.status_code == 200
    assert still_there.json()["assigned_to"] is None


def test_backlog_relation_manipulation_is_blocked(client, monkeypatch):
    owner_a = _register_and_login(client)
    owner_b = _register_and_login(client)
    member_a = _register_and_login(client)
    outsider = _register_and_login(client)

    team_a = _create_team(client, owner_a["token"], "Team A")
    team_b = _create_team(client, owner_b["token"], "Team B")
    _invite_and_accept(client, team_a["id"], owner_a, member_a, monkeypatch)

    sprint_a = client.post(
        "/backlog/sprints", json={"name": "SA", "team_id": team_a["id"]},
        headers=_auth(owner_a["token"]),
    )
    sprint_b = client.post(
        "/backlog/sprints", json={"name": "SB", "team_id": team_b["id"]},
        headers=_auth(owner_b["token"]),
    )
    assert sprint_a.status_code == 201
    assert sprint_b.status_code == 201

    item = client.post(
        "/backlog/items",
        json={
            "title": "IA",
            "team_id": team_a["id"],
            "sprint_id": sprint_a.json()["id"],
            "assignee_id": member_a["user"]["id"],
        },
        headers=_auth(owner_a["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]
    sprint_b_id = sprint_b.json()["id"]
    team_b_id = team_b["id"]

    assert client.put(
        f"/backlog/items/{item_id}", json={"sprint_id": sprint_b_id},
        headers=_auth(owner_a["token"]),
    ).status_code == 400
    assert client.patch(
        f"/backlog/items/{item_id}/move", json={"sprint_id": sprint_b_id},
        headers=_auth(owner_a["token"]),
    ).status_code == 400
    assert client.put(
        f"/backlog/items/{item_id}", json={"assignee_id": outsider["user"]["id"]},
        headers=_auth(owner_a["token"]),
    ).status_code == 400
    assert client.put(
        f"/backlog/items/{item_id}", json={"team_id": team_b_id},
        headers=_auth(owner_a["token"]),
    ).status_code == 404
    assert client.put(
        f"/backlog/sprints/{sprint_a.json()['id']}", json={"team_id": team_b_id},
        headers=_auth(owner_a["token"]),
    ).status_code == 404
    assert client.post(
        "/backlog/items",
        json={"title": "Bad", "team_id": team_a["id"], "sprint_id": sprint_b_id},
        headers=_auth(owner_a["token"]),
    ).status_code == 400
    assert client.post(
        "/backlog/items",
        json={"title": "Bad", "team_id": team_a["id"], "assignee_id": outsider["user"]["id"]},
        headers=_auth(owner_a["token"]),
    ).status_code == 400

    # Un ítem personal no puede colgarse de un sprint de equipo.
    assert client.post(
        "/backlog/items", json={"title": "Mine", "sprint_id": sprint_a.json()["id"]},
        headers=_auth(member_a["token"]),
    ).status_code == 400
