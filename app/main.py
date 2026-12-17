import os
import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError, DBAPIError
from sqlalchemy.orm import Session

from app.db.dependencies import get_db
from app.models.user import User

from app.routes.auth import router as auth_router
from app.routes.team import router as team_router
from app.routes.task import router as task_router
from app.routes.backlog import router as backlog_router

from app.auth.dependencies import get_current_user


app = FastAPI(title="TaskFlow API")


default_origins = [
    "http://localhost:3000",
    "http://localhost:5173",
    "https://taskflow-frontend-taupe.vercel.app",
    "https://taskflow-camilorc-05.vercel.app",
]

# Orígenes adicionales (por ejemplo, previews de Vercel) se declaran uno por uno
# para no habilitar automáticamente cualquier app desplegada en *.vercel.app.
# ALLOWED_ORIGINS=https://midominio.com,https://preview.vercel.app
extra_origins = [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=default_origins + extra_origins,
    # La autenticación viaja en el header Authorization, no en cookies.
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    return response


app.include_router(auth_router)
app.include_router(team_router)
app.include_router(task_router)
app.include_router(backlog_router)


logger = logging.getLogger("taskflow")


@app.exception_handler(OperationalError)
@app.exception_handler(DBAPIError)
async def database_error_handler(request, exc):
    """Si PostgreSQL no responde, devolvemos 503 en vez de un 500 opaco."""
    logger.exception("Error de base de datos en %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=503,
        content={
            "detail": (
                "Base de datos no disponible. Revisá DATABASE_URL y que el "
                "proyecto de Supabase no esté pausado o eliminado."
            )
        },
    )


@app.get("/")
def root():
    return {"message": "TaskFlow API running"}


@app.get("/profile")
def profile(current_user: User = Depends(get_current_user)):
    return {
        "user": {
            "id": current_user.id,
            "username": current_user.username,
            "email": current_user.email,
        }
    }


REQUIRED_TABLES = (
    "users",
    "teams",
    "team_members",
    "team_invites",
    "team_projects",
    "tasks",
    "sprints",
    "backlog_items",
    "password_reset_tokens",
    "rate_limit_events",
)


def _database_status(db: Session):
    """Devuelve (ok, detalle). Distingue 'sin conexión' de 'sin migraciones'."""
    try:
        with db.get_bind().connect() as connection:
            connection.execute(text("SELECT 1"))
            table_names = set(inspect(connection).get_table_names())
    except Exception:
        return False, {"status": "error", "database": "unavailable"}

    missing = [table for table in REQUIRED_TABLES if table not in table_names]

    if missing:
        return False, {
            "status": "error",
            "database": "ok",
            "schema": "incomplete",
            "missing_tables": missing,
            "hint": "Ejecutá: alembic upgrade head",
        }

    return True, {"status": "ok", "database": "ok", "schema": "ok"}


@app.get("/health")
def health(db: Session = Depends(get_db)):
    """Comprueba app + base de datos + migraciones aplicadas."""
    ok, detail = _database_status(db)
    return JSONResponse(status_code=200 if ok else 503, content=detail)


@app.head("/health")
def health_head(db: Session = Depends(get_db)):
    ok, _ = _database_status(db)
    return JSONResponse(content=None, status_code=200 if ok else 503)
