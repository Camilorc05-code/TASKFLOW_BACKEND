"""Captura tokens enviados por email sin depender del proveedor externo."""


def capture_invite_token(monkeypatch, *, email_sent=True):
    captured = {}

    def fake_send(**kwargs):
        captured["token"] = kwargs["invite_token"]
        return email_sent

    monkeypatch.setattr("app.routes.team.send_team_invite_email", fake_send)
    return captured


def capture_reset_token(monkeypatch, *, email_sent=True):
    captured = {}

    def fake_send(**kwargs):
        captured["token"] = kwargs["reset_token"]
        return email_sent

    monkeypatch.setattr("app.routes.auth.send_password_reset_email", fake_send)
    return captured
