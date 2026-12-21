FROM node:20-bookworm-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.10-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1
WORKDIR /app
COPY backend/requirements.lock.txt ./backend/
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r backend/requirements.lock.txt
COPY backend/ ./backend/
COPY fixtures/ ./fixtures/
COPY evals/ ./evals/
COPY --from=frontend /build/frontend/dist ./frontend/dist
USER 65532:65532
EXPOSE 8000
CMD ["sh", "backend/compose-start.sh"]
