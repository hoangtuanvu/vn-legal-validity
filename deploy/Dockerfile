# syntax=docker/dockerfile:1
# vn-legal-validity: the REST service (and MCP over HTTP, `vn-legal-validity mcp --http`). The image holds no data:
# mount a pack at /packs/current or point VN_LEGAL_VALIDITY_PACK elsewhere. Build from the repository root:
#   docker build -f deploy/Dockerfile -t vn-legal-validity:dev \
#     --build-arg VERSION=0.2.0 --build-arg REVISION=$(git rev-parse HEAD) --build-arg SOURCE=<repo URL> .
ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ${PYTHON_IMAGE} AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE NOTICE.md ./
COPY src ./src
RUN pip install --no-cache-dir --disable-pip-version-check "hatchling>=1.25" \
 && pip wheel --no-cache-dir --disable-pip-version-check --no-deps --no-build-isolation -w /dist .

FROM ${PYTHON_IMAGE}
ARG VERSION=dev
ARG REVISION=unknown
ARG SOURCE=""
LABEL org.opencontainers.image.title="vn-legal-validity" \
      org.opencontainers.image.description="Validity layer for Vietnamese legal AI: REST service and MCP over HTTP. Deterministic, no LLM. Holds no data: mount a pack." \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.licenses="Apache-2.0"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VN_LEGAL_VALIDITY_PACK=/packs/current \
    VN_LEGAL_VALIDITY_HEALTH_PORT=8080
COPY --from=build /dist/ /tmp/dist/
RUN pip install "$(ls /tmp/dist/vn_legal_validity-*.whl)[server,mcp]" \
 && rm -rf /tmp/dist \
 && python -m pip uninstall -y -q pip \
 && mkdir -p /packs \
 && chgrp -R 0 /packs \
 && chmod -R g=u /packs
# Any non-root UID works: OpenShift assigns one in group 0, and everything installed is world-readable.
USER 1001
EXPOSE 8080 8765
# Docker and Podman use this; Kubernetes uses the chart's probes (/livez, /readyz). For `mcp --http`, set
# VN_LEGAL_VALIDITY_HEALTH_PORT to its port.
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import os, sys, urllib.request; port = os.environ.get('VN_LEGAL_VALIDITY_HEALTH_PORT', '8080'); sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{port}/livez', timeout=2).status == 200 else 1)"]
CMD ["vn-legal-validity", "serve", "--host", "0.0.0.0", "--port", "8080"]
