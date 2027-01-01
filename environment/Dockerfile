# Harbor environment image for #16962 (EMR fault diagnosis & recovery).
# Reference only: Docker is NOT available on the authoring host, so this file was not built here;
# see task/docs/repro.md for the native PostgreSQL 16.10 path that was actually executed and measured.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-16 postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY task/initial/ /workspace/
RUN pip install --no-cache-dir -r requirements.txt

ENV PYTHONUTF8=1 \
    EMR_DB_HOST=127.0.0.1 \
    EMR_DB_PORT=5432 \
    EMR_DB_USER=postgres \
    EMR_DB_NAME=emr \
    EMR_SECRET_KEY=container-only-not-for-production

EXPOSE 8000

# Single-container demo entry: start the local PostgreSQL cluster (trust auth), create the emr DB,
# migrate, seed + inject the nine faults (incident state), then serve the API on :8000.
CMD ["sh", "-c", "service postgresql start || pg_ctlcluster 16 main start || true; \
    su postgres -c 'createdb emr' || true; \
    python manage.py migrate --noinput && \
    python scripts/seed.py && \
    python scripts/inject_faults.py && \
    python manage.py runserver 0.0.0.0:8000 --noreload"]
