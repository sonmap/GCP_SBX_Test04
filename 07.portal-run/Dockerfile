# Sandbox portal (Cloud Run). Build from the repository root:
#   docker build -f 07.portal-run/Dockerfile -t <image> .
# The request schemas come from 03.sandbox_deploy so the API page matches the Provisioner.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PORTAL_SCHEMA_DIR=/app/schemas PORTAL_CONFIG=/etc/portal/config.json
WORKDIR /app
COPY 07.portal-run/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY 03.sandbox_deploy/03.1.request/sandbox-request.schema.json \
     03.sandbox_deploy/03.1.request/bulk-scale.schema.json \
     03.sandbox_deploy/03.1.request/image-build.schema.json \
     03.sandbox_deploy/03.1.request/task-operation.schema.json ./schemas/
COPY 03.sandbox_deploy/03.1.request/examples ./schemas/examples
COPY 07.portal-run/app.py 07.portal-run/auth.py 07.portal-run/db.py 07.portal-run/documents.py \
     07.portal-run/gcp.py 07.portal-run/provisioner.py 07.portal-run/scheduler.py 07.portal-run/api_spec.py \
     07.portal-run/wsgi.py 07.portal-run/config.example.json ./
COPY 07.portal-run/templates ./templates
RUN useradd --system --uid 10001 appuser
USER appuser
# One worker process, several threads: sessions are cookies and state is in the bucket,
# so Cloud Run can run more instances. --timeout 330 covers a slow POST /provision (300 s).
CMD exec gunicorn --bind :${PORT:-8080} --workers 1 --threads 8 --timeout 330 wsgi:app
