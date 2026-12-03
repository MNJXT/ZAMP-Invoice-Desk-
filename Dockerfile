FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy only what the app needs at runtime (keeps .venv and local data out of the image).
COPY app ./app
COPY static ./static
COPY samples ./samples

# Don't run the web server as root; data/ holds the SQLite file when DATABASE_URL is unset.
RUN useradd --create-home appuser && mkdir -p data && chown appuser data
USER appuser

# Render sets $PORT; 8000 when run locally with `docker run -p 8000:8000`.
# One process on purpose: runs execute in background threads of this process.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
