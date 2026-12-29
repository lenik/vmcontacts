# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc freerdp3-x11 openssh-client \
    && pip install --no-cache-dir paramiko \
    && rm -rf /var/lib/apt/lists/*
COPY backend/server.py /app/backend/server.py
COPY backend/remote.py /app/backend/remote.py
COPY web/dist /app/web
ENV DATA_DIR=/app/data PORT=7798 HOST=0.0.0.0 WEB_DIR=/app/web PYTHONUNBUFFERED=1
EXPOSE 7798
VOLUME ["/app/data"]
CMD ["python3", "/app/backend/server.py"]
