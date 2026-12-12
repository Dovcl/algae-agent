FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY vendor/ui/frontend/package.json vendor/ui/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY vendor/ui/frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LANG=C.UTF-8 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=5 \
    PATH=/opt/app-venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && python -m venv /opt/app-venv && python -m venv /opt/agent-venv
COPY certificates/ /opt/algae-ca/
COPY runtime/install_ca.py /opt/install_ca.py
RUN python /opt/install_ca.py --source /opt/algae-ca --destination /usr/local/share/ca-certificates/algae-agent \
    && update-ca-certificates
# Retain TLS verification and Debian's public roots while adding approved CAs.
# Explicit PIP_CERT also supports pip versions predating system trust defaults.
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
COPY vendor/ui/backend/requirements.txt /tmp/requirements-app.txt
COPY requirements-agent.txt /tmp/requirements-agent.txt
# Keep dependency stages separate: a failed download or resolver error must
# identify its package group, and a retry must retain completed build layers.
RUN /opt/app-venv/bin/python -m pip install --no-cache-dir -r /tmp/requirements-app.txt
RUN /opt/agent-venv/bin/python -m pip install --no-cache-dir torch==2.5.1 --index-url https://download.pytorch.org/whl/cpu
RUN /opt/agent-venv/bin/python -m pip install --no-cache-dir -r /tmp/requirements-agent.txt
RUN /opt/app-venv/bin/python -m pip check && /opt/agent-venv/bin/python -m pip check
COPY vendor/ui/backend/app /opt/ui/backend/app
COPY vendor/agent /opt/agent
COPY --from=frontend /build/dist /opt/ui/frontend/dist
COPY runtime /opt/deploy
COPY docs/사용자_매뉴얼.md /opt/docs/사용자_매뉴얼.md
COPY config /opt/deploy-config
RUN mkdir -p /opt/resources /var/log/algae-agent
ENV PYTHONPATH=/opt/ui/backend:/opt/deploy \
    ENGINE=c4 C4_MODEL_DIR=/opt/agent/MODEL_C4_V4 C4_PYTHON=/opt/agent-venv/bin/python \
    FRONTEND_DIST=/opt/ui/frontend/dist ALGAE_RESOURCE_ROOT=/opt/resources \
    ALGAE_DEPLOY_CONFIG=/opt/deploy-config AGENT_LOG_DIR=/var/log/algae-agent
WORKDIR /opt/deploy
EXPOSE 8100
CMD ["python", "/opt/deploy/serve.py"]
