"""Validación desechable de la migración de seguridad (SQLite, no PostgreSQL)."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
LEGACY_SCHEMA = (
    "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR, username VARCHAR, password VARCHAR)",
    "CREATE TABLE teams (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, "
    "description VARCHAR, owner_id INTEGER NOT NULL)",
    "CREATE TABLE team_members (id INTEGER PRIMARY KEY, team_id INTEGER NOT NULL, "
    "user_id INTEGER NOT NULL, role VARCHAR, joined_at DATETIME)",
    "CREATE TABLE team_invites (id INTEGER PRIMARY KEY, team_id INTEGER NOT NULL, "
    "email VARCHAR NOT NULL, token VARCHAR UNIQUE NOT NULL, created_at DATETIME, accepted INTEGER)",
    "CREATE TABLE password_reset_tokens (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, "
    "token VARCHAR UNIQUE NOT NULL, created_at DATETIME, used INTEGER)",
)


def _url(path: Path) -> str:
    return f"sqlite:///{path}"


def _alembic(path: Path, *args) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATABASE_URL"] = _url(path)
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _prepare_legacy_schema(path: Path, *, duplicate_member: bool = False) -> None:
    engine = create_engine(_url(path))
    with engine.begin() as connection:
        for statement in LEGACY_SCHEMA:
            connection.execute(text(statement))
        connection.execute(text(
            "INSERT INTO team_invites (team_id, email, token, created_at, accepted) "
            "VALUES (1, 'legacy@test.com', 'legacy-token-123', CURRENT_TIMESTAMP, 0)"
        ))
        connection.execute(text(
            "INSERT INTO password_reset_tokens (user_id, token, created_at, used) "
            "VALUES (1, 'legacy-reset-123', CURRENT_TIMESTAMP, 0)"
        ))
        connection.execute(text(
            "INSERT INTO team_members (team_id, user_id, role) VALUES (1, 1, 'owner')"
        ))
        if duplicate_member:
            connection.execute(text(
                "INSERT INTO team_members (team_id, user_id, role) VALUES (1, 1, 'member')"
            ))


def test_upgrade_backfills_tokens_and_adds_unique_membership(tmp_path):
    path = tmp_path / "legacy.sqlite"
    _prepare_legacy_schema(path)
    assert _alembic(path, "stamp", "8b1f2c3d4e5f").returncode == 0

    upgraded = _alembic(path, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    engine = create_engine(_url(path))
    with engine.connect() as connection:
        invite_hash = connection.execute(
            text("SELECT token_hash FROM team_invites")
        ).scalar()
        reset_hash = connection.execute(
            text("SELECT token_hash FROM password_reset_tokens")
        ).scalar()
        memberships_ddl = connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type='table' AND name='team_members'")
        ).scalar()

    assert invite_hash == hashlib.sha256(b"legacy-token-123").hexdigest()
    assert reset_hash == hashlib.sha256(b"legacy-reset-123").hexdigest()
    assert "uq_team_member_team_user" in memberships_ddl

    downgraded = _alembic(path, "downgrade", "-1")
    assert downgraded.returncode != 0
    assert "Downgrade de a1b2c3d4e5f6 no soportado" in downgraded.stderr


def test_upgrade_rejects_duplicate_memberships(tmp_path):
    path = tmp_path / "duplicates.sqlite"
    _prepare_legacy_schema(path, duplicate_member=True)
    assert _alembic(path, "stamp", "8b1f2c3d4e5f").returncode == 0

    failed = _alembic(path, "upgrade", "head")
    assert failed.returncode != 0
    assert "membresías duplicadas" in failed.stderr

    engine = create_engine(_url(path))
    with engine.connect() as connection:
        columns = [row[1] for row in connection.execute(text("PRAGMA table_info(team_invites)"))]
    assert "token_hash" not in columns
