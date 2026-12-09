FROM python:3.11

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Aplica las migraciones pendientes antes de arrancar la API.
# Si la base de datos tarda en aceptar conexiones, reintenta unas veces.
CMD ["sh", "-c", "for i in 1 2 3 4 5; do alembic upgrade head && break || echo 'Alembic retry...' && sleep 5; done; uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
