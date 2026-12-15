# TaskFlow Backend API

REST API para la aplicación de gestión de tareas TaskFlow. FastAPI + PostgreSQL + SQLAlchemy.

---

# Tech Stack

* Python 3.11
* FastAPI
* PostgreSQL (Supabase)
* SQLAlchemy
* Alembic
* Docker
* JWT (python-jose)
* Passlib + bcrypt
* Pytest

---

# Project Structure

```bash
app/
├── auth/
│   ├── dependencies.py
│   ├── hash.py
│   └── jwt_handler.py
├── db/
│   ├── database.py
│   └── dependencies.py
├── models/
│   ├── user.py
│   ├── team_member.py
│   ├── task.py
│   └── backlog.py
├── routes/
│   ├── auth.py
│   ├── team.py
│   ├── task.py
│   └── backlog.py
├── schemas/
│   ├── user.py
│   ├── team.py
│   ├── task.py
│   └── backlog.py
├── main.py
tests/
alembic/
Dockerfile
docker-compose.yml
requirements.txt
.env.example
```

---

# Instalación

```bash
git clone https://github.com/Camilorc05-code/TASKFLOW_BACKEND
cd TASKFLOW_BACKEND
python -m venv venv
source venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
```

---

# Variables de entorno

Crear un archivo `.env` (ver `.env.example`). **No commitees secretos reales.**

```env
# Base de datos (obligatoria)
# Supabase: para migraciones usá el connection string directo o el
# Session pooler (puerto 5432). El transaction pooler (6543) puede fallar con DDL.
DATABASE_URL=postgresql://postgres.PROJECT_REF:PASSWORD@aws-0-us-west-2.pooler.supabase.com:5432/postgres

# Seguridad / JWT (obligatoria)
SECRET_KEY=genera_una_clave_larga_y_aleatoria
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=60

# Emails Brevo (necesarias para enviar invitaciones/reset por correo)
BREVO_API_KEY=your_brevo_api_key
BREVO_SENDER_EMAIL=your_email@example.com
BREVO_SENDER_NAME=TaskFlow

# URL pública del frontend (links de invitación/reset)
APP_URL=https://taskflow-frontend-taupe.vercel.app

# Opcional
# ALLOWED_ORIGINS=https://midominio.com
# RESET_TOKEN_EXPIRE_MINUTES=60        # expiración token reset (minutos)
# INVITE_TOKEN_EXPIRE_HOURS=72         # expiración invitación (horas)
# RESET_TOKEN_IN_RESPONSE=false        # SOLO desarrollo local
```

> Generar `SECRET_KEY`: `python -c "import secrets; print(secrets.token_hex(32))"`

---

# Ejecutar

```bash
uvicorn app.main:app --reload
```

http://127.0.0.1:8000/docs

---

# Docker

```bash
docker-compose up --build
```

- El backend espera a que PostgreSQL esté saludable (`depends_on` + `healthcheck`).
- Antes de iniciar Uvicorn se ejecutan `alembic upgrade head` con reintentos.
- Si las migraciones fallan tras los reintentos, el contenedor termina con error (no arranca la API con esquema inválido).
- Definí secretos/URLs en `.env` (ver `.env.example`). `docker-compose` no hardcodea credenciales reales.

---

# Migraciones

Al desplegar, las migraciones deben aplicarse antes de arrancar la API.
El `Dockerfile` ya ejecuta `alembic upgrade head` automáticamente.

```bash
alembic revision --autogenerate -m "mensaje"
alembic upgrade head
```

---

# Health check

```bash
curl http://127.0.0.1:8000/health
```

* `200 {"status":"ok","database":"ok"}` → API y base de datos funcionando.
* `503 {"status":"error","database":"unavailable"}` → la API está viva pero **no puede
  conectarse a PostgreSQL**. Revisá `DATABASE_URL`, que el proyecto de Supabase
  no esté pausado/eliminado, y que las migraciones se hayan aplicado.

Si `/register` o `/login` devuelven `500 Internal Server Error`, casi siempre es
la base de datos (URL inválida, proyecto pausado o tablas inexistentes), no el código.

---

# Endpoints

| Method | Endpoint | Descripción |
| ------ | -------- | ----------- |
| POST | /register | Registrar usuario |
| POST | /login | Login |
| POST | /change-password | Cambiar contraseña (autenticado) |
| POST | /reset-password/request | Solicitar recuperación de contraseña |
| POST | /reset-password/confirm | Confirmar recuperación con token |
| PUT | /users/me | Actualizar perfil |
| POST | /teams/ | Crear equipo |
| GET | /teams/ | Listar equipos del usuario |
| GET | /teams/{id} | Obtener equipo (miembro) |
| DELETE | /teams/{id} | Eliminar equipo (owner) |
| GET | /teams/{id}/members | Listar miembros |
| DELETE | /teams/{id}/members/{user_id} | Remover miembro/salir |
| POST | /teams/{id}/invite | Crear invitación (owner) |
| GET | /teams/{id}/invites | Listar invitaciones pendientes (owner) |
| DELETE | /teams/{id}/invites/{invite_id} | Cancelar invitación (owner) |
| POST | /teams/invites/accept?token=... | Aceptar invitación (usuario autenticado invitado) |
| POST | /teams/{id}/projects | Crear proyecto de equipo |
| GET | /teams/{id}/projects | Listar proyectos de equipo |
| POST | /tasks/ | Crear tarea |
| GET | /tasks/ | Listar tareas visibles |
| GET | /tasks/{id} | Obtener tarea |
| PUT | /tasks/{id} | Actualizar tarea |
| DELETE | /tasks/{id} | Eliminar tarea |
| POST | /backlog/sprints | Crear sprint |
| GET | /backlog/sprints | Listar sprints |
| PUT | /backlog/sprints/{id} | Actualizar sprint |
| DELETE | /backlog/sprints/{id} | Eliminar sprint |
| POST | /backlog/items | Crear item backlog |
| GET | /backlog/items | Listar items backlog |
| PUT | /backlog/items/{id} | Actualizar item |
| PATCH | /backlog/items/{id}/move | Mover item a sprint/backlog |
| DELETE | /backlog/items/{id} | Eliminar item |
| GET | /backlog/calendar | Eventos calendario |

## Flujos de seguridad

### Invitaciones de equipo
- Solo el **owner** del equipo puede crear/listar/cancelar invitaciones.
- Al crear una invitación se genera un token seguro y se envía el enlace por email (Brevo). **La API no devuelve el token en el JSON**.
- La invitación solo puede aceptarla el usuario autenticado cuyo email coincide con el invitado.
- Las invitaciones expiran según `INVITE_TOKEN_EXPIRE_HOURS` (default: 72h). Un token sin `created_at`, vencido, inválido o ya usado se rechaza y se invalida.
- Reenviar invitación al mismo email cancela las pendientes anteriores.

### Recuperación de contraseña
- `POST /reset-password/request` responde de forma genérica (no revela si el email existe).
- El token se envía por email; **no se devuelve en la respuesta** por defecto.
- `RESET_TOKEN_IN_RESPONSE=true` es solo para desarrollo local y no debe usarse en producción.
- Los tokens expiran según `RESET_TOKEN_EXPIRE_MINUTES` (default: 60 min). Un token sin `created_at`, vencido o usado se rechaza y se invalida.
- Al confirmar el reset o cambiar contraseña, los tokens pendientes se invalidan.

---

# Testing

Las pruebas usan una base SQLite aislada (configurada en `tests/conftest.py`) y no requieren servicios externos reales.

```bash
python3 -m compileall app tests -q
PYTHONPATH=. pytest -q
```

---

# Autor

Camilo Rodriguez

https://github.com/Camilorc05-code
