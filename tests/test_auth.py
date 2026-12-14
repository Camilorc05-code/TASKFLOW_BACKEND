import uuid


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
