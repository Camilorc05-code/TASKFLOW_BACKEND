from app.routes.auth import reset_token_exposure_enabled

PRODUCTION_ORIGIN = "https://taskflow-frontend-taupe.vercel.app"
UNRELATED_ORIGIN = "https://otra-app.vercel.app"


def test_root(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"message": "TaskFlow API running"}


def test_health_reports_database_and_schema(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "schema": "ok"}


def test_security_headers_are_present(client):
    response = client.get("/")

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in response.headers["Permissions-Policy"]


def test_cors_allows_the_known_frontend(client):
    response = client.options(
        "/login",
        headers={
            "Origin": PRODUCTION_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == PRODUCTION_ORIGIN


def test_cors_rejects_an_unrelated_vercel_app(client):
    response = client.options(
        "/login",
        headers={
            "Origin": UNRELATED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 400
    assert "Access-Control-Allow-Origin" not in response.headers


def test_reset_token_flag_is_forced_off_in_production(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("RESET_TOKEN_IN_RESPONSE", "true")

    assert reset_token_exposure_enabled() is False


def test_reset_token_flag_can_be_enabled_only_in_development(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("RESET_TOKEN_IN_RESPONSE", "true")

    assert reset_token_exposure_enabled() is True
