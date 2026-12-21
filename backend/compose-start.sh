#!/bin/sh
set -eu
if [ "${RAG_SEED_DEMO:-true}" = "true" ]; then
    python -m backend.app.seed_demo
fi
exec python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
