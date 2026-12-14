FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Aplica migraciones antes de arrancar la API.
# Reintenta si la DB no está lista; si falla tras los reintentos, NO inicia Uvicorn.
CMD ["sh", "-c", "i=1; max=10; until alembic upgrade head; do if [ \"$i\" -ge \"$max\" ]; then echo \"Alembic migrations failed after $max attempts\"; exit 1; fi; echo \"Alembic retry $i/$max...\"; i=$((i+1)); sleep 5; done; exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
