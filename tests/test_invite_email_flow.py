"""Pruebas del contrato entre invitaciones y el envío de correo (Brevo)."""

import uuid

import pytest
import requests

from app.utils import email_service


def _register_and_login(client):
    unique = uuid.uuid4().hex[:8]
    email = f"{unique}@test.com"
    client.post(
        "/register",
        json={"username": f"user_{unique}", "email": email, "password": "123456"},
    )
    login = client.post("/login", json={"email": email, "password": "123456"})
    assert login.status_code == 200
    body = login.json()
    return {"token": body["access_token"], "email": email}


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_invite_success_reports_email_sent(client, monkeypatch):
    owner = _register_and_login(client)
    team = client.post("/teams/", json={"name": "Team OK"}, headers=_auth(owner["token"]))
    team_id = team.json()["id"]

    monkeypatch.setattr("app.routes.team.send_team_invite_email", lambda **kw: True)

    res = client.post(
        f"/teams/{team_id}/invite",
        json={"email": "guest@example.com"},
        headers=_auth(owner["token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["email_sent"] is True
    assert body["email_error"] is None
    assert body["invitation_created"] is True
    assert body["message"] == "Invitation sent to guest@example.com"


def test_invite_email_failure_never_claims_email_sent(client, monkeypatch):
    owner = _register_and_login(client)
    team = client.post("/teams/", json={"name": "Team Fail"}, headers=_auth(owner["token"]))
    team_id = team.json()["id"]

    def fake_send(**kwargs):
        kwargs["result"]["error"] = "rejected"
        return False

    monkeypatch.setattr("app.routes.team.send_team_invite_email", fake_send)

    res = client.post(
        f"/teams/{team_id}/invite",
        json={"email": "guest@example.com"},
        headers=_auth(owner["token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["email_sent"] is False
    assert body["email_error"] == "rejected"
    assert body["invitation_created"] is True
    assert "sent to" not in body["message"].lower()
    assert "token" not in body

    # La invitación existe y sigue visible como pendiente para poder reintentar.
    invites = client.get(f"/teams/{team_id}/invites", headers=_auth(owner["token"]))
    assert invites.status_code == 200
    assert any(i["email"] == "guest@example.com" for i in invites.json())


@pytest.mark.parametrize("status_code,expected_error", [(401, "rejected"), (500, "rejected")])
def test_send_email_brevo_http_error(monkeypatch, status_code, expected_error):
    monkeypatch.setattr(email_service, "BREVO_API_KEY", "secret-test-key")
    monkeypatch.setattr(email_service, "BREVO_SENDER_EMAIL", "sender@example.com")

    class FakeResponse:
        def __init__(self, code):
            self.status_code = code

    monkeypatch.setattr(email_service.requests, "post", lambda *a, **kw: FakeResponse(status_code))

    result = {}
    sent = email_service.send_email("to@example.com", "Subject", "<p>hi</p>", result=result)
    assert sent is False
    assert result["error"] == expected_error
    assert "secret-test-key" not in str(result)


def test_send_email_brevo_network_error(monkeypatch):
    monkeypatch.setattr(email_service, "BREVO_API_KEY", "secret-test-key")
    monkeypatch.setattr(email_service, "BREVO_SENDER_EMAIL", "sender@example.com")

    def boom(*args, **kwargs):
        raise requests.exceptions.Timeout("timed out")

    monkeypatch.setattr(email_service.requests, "post", boom)

    result = {}
    assert email_service.send_email("to@example.com", "Subject", "<p>hi</p>", result=result) is False
    assert result["error"] == "network_error"
    assert "secret-test-key" not in str(result)


def test_send_email_missing_brevo_config(monkeypatch):
    monkeypatch.setattr(email_service, "BREVO_API_KEY", None)
    monkeypatch.setattr(email_service, "BREVO_SENDER_EMAIL", None)

    result = {}
    assert email_service.send_email("to@example.com", "Subject", "<p>hi</p>", result=result) is False
    assert result["error"] == "not_configured"
