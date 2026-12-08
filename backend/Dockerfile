# Production image. Dev uses Dockerfile.dev (hot reload).
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY alembic_control.ini .
COPY alembic_control ./alembic_control
COPY app ./app

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
# Migrations run as a separate release step (see cd.yml), not on container start.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
