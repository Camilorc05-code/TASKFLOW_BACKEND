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
│   ├── jwt_handler.py
│   ├── permissions.py
│   ├── rate_limit.py
│   └── token_hash.py
├── db/
│   ├── database.py
│   └── dependencies.py
├── models/
│   ├── user.py
│   ├── team_member.py
│   ├── task.py
│   ├── backlog.py
│   └── security.py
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

# Para ejecutar las pruebas, instalar también las dependencias de desarrollo:
pip install -r requirements-dev.txt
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
# APP_ENV=development                   # usá "production" en despliegue
# ALLOWED_ORIGINS=https://midominio.com # orígenes CORS extra, uno por uno (sin comodines)
# RESET_TOKEN_EXPIRE_MINUTES=60        # expiración token reset (minutos)
# INVITE_TOKEN_EXPIRE_HOURS=72         # expiración invitación (horas)
# RESET_TOKEN_IN_RESPONSE=false        # SOLO desarrollo local; se ignora si APP_ENV=production
# RATE_LIMIT_ENABLED=true
# RATE_LIMIT_WINDOW_SECONDS=300        # ventana fija (segundos)
# LOGIN_IP_LIMIT=10 / LOGIN_ACCOUNT_LIMIT=5
# RESET_IP_LIMIT=5 / RESET_ACCOUNT_LIMIT=3
# INVITE_IP_LIMIT=10 / INVITE_OWNER_LIMIT=20
# TRUST_PROXY_HEADERS=false            # true SOLO detrás de proxy de confianza
# TRUST_PROXY_COUNT=0                  # N entradas a descartar desde la derecha de XFF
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

- La revisión `a1b2c3d4e5f6` agrega hashes de tokens, `token_version`,
  contadores de rate limit y la restricción única
  `uq_team_member_team_user(team_id, user_id)`. Si existen membresías
  duplicadas, la migración falla con un mensaje explícito: revisarlas antes,
  no se eliminan automáticamente.
- `downgrade()` de esa revisión **falla a propósito**: eliminaría hashes,
  versiones y contadores, dejando irrecuperables los tokens emitidos con el
  código nuevo. Para revertir, restaurar desde backup con un plan de
  invalidación de tokens.
- El downgrade de `2dfb270fa6fa` usa el nombre `fk_teams_owner`, válido en
  PostgreSQL.

### Despliegue coordinado (compatibilidad entre versiones)

El formato de token no se cambió, pero **no hay compatibilidad rolling**:

1. Los tokens nuevos se guardan solo como `token_hash`; una instancia antigua
   no puede consumirlos porque solo busca texto plano.
2. El código nuevo exige que la migración ya esté aplicada (columnas nuevas).

Procedimiento:

1. Backup de la base de datos.
2. Aplicar `alembic upgrade head` en un entorno desechable con datos legacy
   antes de producción.
3. Drenar/detener todas las instancias antiguas; desplegar la nueva versión
   de backend y frontend de forma atómica. No dejar pods mixtos.
4. Verificar `/health` y smoke test de login, reset, invitación y 429/401.
5. Monitorear errores de BD y respuestas `401`/`429`.

No afirmar compatibilidad rolling: no está implementada ni probada.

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
- El consumo es atómico (`UPDATE ... WHERE accepted = 0` + `rowcount`); dos
  aceptaciones concurrentes no crean membresías duplicadas. La restricción
  `uq_team_member_team_user` es la última línea de defensa.

### Recuperación de contraseña
- `POST /reset-password/request` responde de forma genérica (no revela si el email existe).
- El token se envía por email; **no se devuelve en la respuesta** por defecto.
- `RESET_TOKEN_IN_RESPONSE=true` es solo para desarrollo local: con `APP_ENV=production` se ignora aunque la variable quede activada.
- Los tokens expiran según `RESET_TOKEN_EXPIRE_MINUTES` (default: 60 min). Un token sin `created_at`, vencido o usado se rechaza y se invalida.
- Al confirmar el reset o cambiar contraseña, los tokens pendientes se invalidan.
- El confirm usa `UPDATE ... WHERE used = 0` con verificación de `rowcount`:
  un token solo puede canjearse una vez, incluso con solicitudes concurrentes.

### Tokens y sesiones

- Los tokens de invitación/reset se guardan como hash SHA-256 (`token_hash`); el texto plano
  solo se conserva en filas legacy y se elimina cuando se usan o expiran.
- La comparación usa `hmac.compare_digest`. Las filas creadas antes de la migración siguen
  funcionando: se buscan por hash y, si aún no lo tienen, por el token legacy en tiempo constante.
- La migración `a1b2c3d4e5f6` es aditiva: agrega `token_hash`, `users.token_version` y
  `rate_limit_events`, y hace backfill de tokens pendientes. No elimina el token original.
- Los JWT incluyen `ver`. Al cambiar o restablecer la contraseña se incrementa
  `token_version` solo del usuario afectado: sus tokens anteriores dejan de servir,
  pero las sesiones de otros usuarios no se cierran. Los JWT legacy sin `ver` siguen
  válidos únicamente mientras ese usuario no haya rotado su clave.
- `/change-password` devuelve un JWT nuevo para que el frontend conserve la sesión.

### Rate limiting

- Login, recuperación y creación de invitaciones usan contadores por ventana fija en la BD,
  así funcionan con varios workers/instancias y no necesitan paquetes nuevos.
- Los límites aplican por IP y por cuenta/owner/equipo según el endpoint. Las respuestas
  excedidas son `429` genéricas.
- La IP se toma del socket por defecto. `X-Forwarded-For` solo se acepta si
  `TRUST_PROXY_HEADERS=true` **y** `TRUST_PROXY_COUNT >= 1`. El valor de la
  cabecera se lee desde la derecha (con `TRUST_PROXY_COUNT=1`, la última
  entrada); si falta o no es una IP válida, se usa la IP del socket.
- EasyHost/Cloudflare u otros proxies: confirmar cuántas cabeceras añaden y
  fijar `TRUST_PROXY_COUNT` en consecuencia. Si la topología no está
  confirmada, dejar `TRUST_PROXY_HEADERS=false` (configuración conservadora).

### Códigos de respuesta y ocultamiento

- Recurso inexistente **o** usuario que no pertenece al equipo: `404`.
- Usuario que sí pertenece al equipo pero no tiene permiso: `403`.
- Esto aplica a equipos, proyectos, sprints, ítems y tareas, tanto por ID como
  cuando el equipo viene en el body/query. Un externo no puede distinguir un
  ID inexistente de uno ajeno.

### Integridad al mover sprints

- Al cambiar `team_id` de un sprint, sus ítems de backlog se mueven con él en
  la misma transacción (regla explícita).
- Se valida que el dueño del sprint y todos los responsables de los ítems
  pertenezcan al equipo destino. Si algún responsable quedaría fuera, la
  operación se rechaza con `400` y no se modifica nada.

---

# Testing

Las pruebas usan una base SQLite aislada (configurada en `tests/conftest.py`) y no requieren servicios externos reales.

```bash
pip install -r requirements-dev.txt
python3 -m compileall app tests alembic -q
PYTHONPATH=. python3 -m pytest -q
```

La suite incluye pruebas de consumo concurrente de tokens, invitaciones
duplicadas, política `404`/`403`, integridad al mover sprints, proxies y
migración aditiva en SQLite desechable. SQLite **no sustituye** una prueba en
PostgreSQL real: si no hay servidor disponible, debe repetirse en staging.

---

# Autor

Camilo Rodriguez

https://github.com/Camilorc05-code
