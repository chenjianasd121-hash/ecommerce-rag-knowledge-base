import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth, documents, qa, reports
from .config import ROOT, Settings
from .db import open_database, seed_accounts
from .indexing import Indexer
from .providers import make_providers


@asynccontextmanager
async def lifespan(app):
    logging.getLogger("rag").setLevel(logging.INFO)
    handler = logging.StreamHandler()
    logging.getLogger("rag").addHandler(handler)
    try:
        settings = Settings.load()
        embeddings, model = make_providers(settings.mode)
        pool = open_database(settings.database_url)
        try:
            seed_accounts(pool, settings.demo_password)
            indexer = Indexer(pool, embeddings, settings.mock_index_fail_once_document)
            app.state.settings, app.state.pool = settings, pool
            app.state.embeddings, app.state.model, app.state.indexer = embeddings, model, indexer
            indexer.start()
            try:
                yield
            finally:
                indexer.stop()
        finally:
            pool.close()
    finally:
        logging.getLogger("rag").removeHandler(handler)


app = FastAPI(title="电商退换货知识库", lifespan=lifespan)


@app.middleware("http")
async def request_id(request: Request, call_next):
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, error: HTTPException):
    return JSONResponse(
        {"code": error.detail, "request_id": request.state.request_id}, status_code=error.status_code,
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, _error: RequestValidationError):
    return JSONResponse({"code": "invalid_request", "request_id": request.state.request_id}, status_code=422)


@app.get("/api/v1/health")
def health(request: Request):
    with request.app.state.pool.connection() as conn:
        vector = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
    return {"mode": request.app.state.settings.mode, "pgvector": vector["extversion"]}


for router in (auth.router, documents.router, qa.router, reports.router):
    app.include_router(router, prefix="/api/v1")

dist = ROOT / "frontend" / "dist"
app.mount("/assets", StaticFiles(directory=dist / "assets", check_dir=False), name="assets")


@app.get("/", include_in_schema=False)
def index():
    if not (dist / "index.html").exists():
        raise HTTPException(503, "frontend_build_required")
    return FileResponse(dist / "index.html")
