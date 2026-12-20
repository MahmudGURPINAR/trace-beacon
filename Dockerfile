# syntax=docker/dockerfile:1

# Backend runtime target (FastAPI + uvicorn on port 8010)
FROM python:3.13-slim AS backend

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TRACE_BEACON_HOST=0.0.0.0 \
    TRACE_BEACON_PORT=8010 \
    TRACE_BEACON_DB_PATH=/app/data/trace_beacon.db \
    TRACE_BEACON_LAB_INGEST_BASE_URL=http://127.0.0.1:8010

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/app/ ./backend/app/
COPY sdks/python/ ./sdks/python/

RUN useradd --create-home --shell /bin/sh appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app/data

USER appuser

EXPOSE 8010

CMD ["python", "-m", "uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8010"]


# Frontend build target (Vite production bundle)
FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
COPY sdks/js/trace-beacon.js /build/sdks/js/trace-beacon.js

ARG VITE_API_BASE_URL=/
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}

RUN npm run build


# Frontend static and reverse-proxy target (Nginx on port 5174)
FROM nginx:1.27-alpine AS frontend

RUN rm -f /etc/nginx/conf.d/default.conf

COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=frontend-builder /build/frontend/dist /usr/share/nginx/html

EXPOSE 5174

CMD ["nginx", "-g", "daemon off;"]
