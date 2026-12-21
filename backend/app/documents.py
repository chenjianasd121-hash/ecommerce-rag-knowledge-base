import logging
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from threading import Event, Thread
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from .auth import read_actor, write_actor
from .db import vector_literal
from .providers import ProviderError

router = APIRouter(prefix="/admin")
log = logging.getLogger("rag.index")
MAX_UPLOAD = 1024 * 1024
MAX_CHUNK = 1100
MAX_CHUNKS = 400
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$|^【(.+)】$")
ADMIN_ROLES = {"shop_admin", "platform_admin"}


def admin_actor(actor):
    if actor["role"] not in ADMIN_ROLES:
        raise HTTPException(403, "role_forbidden")
    return actor


def managed_scope(actor):
    if actor["role"] == "shop_admin":
        return "d.shop_id = %s", (actor["shop_id"],)
    return "d.shop_id IS NULL", ()


@router.get("/documents")
def list_documents(request: Request):
    actor = admin_actor(read_actor(request))
    scope, values = managed_scope(actor)
    with request.app.state.pool.connection() as conn:
        return conn.execute(
            f"""
            SELECT d.id AS document_id, d.title, d.visibility, d.shop_id, d.active_version_id,
                   v.id AS version_id, v.version, v.index_status, v.index_error,
                   (SELECT COUNT(*) FROM chunks c WHERE c.version_id = v.id) AS chunk_count
            FROM documents d JOIN document_versions v ON v.document_id = d.id
            WHERE {scope}
            ORDER BY v.created_at DESC, v.id
            """, values,
        ).fetchall()


@router.post("/documents", status_code=202)
def upload(
    request: Request,
    file: UploadFile = File(),
    title: str = Form(min_length=1, max_length=100),
    visibility: str = Form(),
    shop_id: str | None = Form(None),
):
    actor = admin_actor(write_actor(request))
    role = actor["role"]
    if role == "shop_admin":
        if visibility not in {"shop_public", "shop_internal"} or shop_id != actor["shop_id"]:
            raise HTTPException(403, "scope_forbidden")
    elif visibility not in {"platform_public", "platform_merchant"} or shop_id:
        raise HTTPException(403, "scope_forbidden")
    filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
    clean_title = title.strip()
    if not clean_title or len(filename) > 240 or PurePosixPath(filename).suffix.lower() not in {".md", ".txt"}:
        raise HTTPException(422, "invalid_document")
    source = file.file.read(MAX_UPLOAD + 1)
    if len(source) > MAX_UPLOAD:
        raise HTTPException(413, "file_too_large")
    try:
        text = source.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(422, "invalid_text_encoding") from exc
    if not text.strip() or "\x00" in text:
        raise HTTPException(422, "invalid_document")
    document_id, version_id = uuid4(), uuid4()
    with request.app.state.pool.connection() as conn:
        conn.execute(
            "INSERT INTO documents (id, title, visibility, shop_id) VALUES (%s, %s, %s, %s)",
            (document_id, clean_title, visibility, shop_id),
        )
        conn.execute(
            """INSERT INTO document_versions (id, document_id, version, filename, source, index_status)
               VALUES (%s, %s, 1, %s, %s, 'queued')""",
            (version_id, document_id, filename, source),
        )
    request.app.state.indexer.wake()
    return {"document_id": document_id, "version_id": version_id, "index_status": "queued"}


@router.get("/versions/{version_id}")
def version_status(version_id: UUID, request: Request):
    actor = admin_actor(read_actor(request))
    scope, values = managed_scope(actor)
    with request.app.state.pool.connection() as conn:
        row = conn.execute(
            f"""
            SELECT v.id AS version_id, v.version, v.index_status, v.index_error, d.active_version_id,
                   (SELECT COUNT(*) FROM chunks c WHERE c.version_id = v.id) AS chunk_count
            FROM document_versions v JOIN documents d ON d.id = v.document_id
            WHERE v.id = %s AND {scope}
            """, (version_id, *values),
        ).fetchone()
    if not row:
        raise HTTPException(404, "not_found")
    return row


@router.post("/versions/{version_id}/publish")
def publish(version_id: UUID, request: Request):
    actor = admin_actor(write_actor(request))
    scope, values = managed_scope(actor)
    profile = request.app.state.embeddings.profile
    with request.app.state.pool.connection() as conn:
        row = conn.execute(
            f"""
            SELECT d.id, d.active_version_id, v.index_status, v.embedding_profile
            FROM document_versions v JOIN documents d ON d.id = v.document_id
            WHERE v.id = %s AND {scope} FOR UPDATE OF d
            """, (version_id, *values),
        ).fetchone()
        if not row:
            raise HTTPException(404, "not_found")
        if row["index_status"] != "ready" or row["embedding_profile"] != profile:
            raise HTTPException(409, "version_not_ready")
        if row["active_version_id"] != version_id:
            conn.execute("UPDATE documents SET active_version_id = %s WHERE id = %s",
                         (version_id, row["id"]))
            conn.execute(
                """INSERT INTO audit_events (actor, document_id, action, from_version, to_version)
                   VALUES (%s, %s, 'publish', %s, %s)""",
                (actor["user_id"], row["id"], row["active_version_id"], version_id),
            )
    return {"active_version_id": version_id}


@dataclass(frozen=True)
class Segment:
    section: str
    start: int
    end: int
    body: str


def split_text(text):
    heading = "正文"
    lines = []
    size = 0
    start = 0
    end = 0
    segments = []

    def flush():
        nonlocal lines, size
        body = "\n".join(lines).strip()
        if body:
            segments.append(Segment(heading, start, end, body))
        lines, size = [], 0

    for number, line in enumerate(text.splitlines(), start=1):
        match = HEADING.fullmatch(line.strip())
        if match:
            flush()
            heading = (match.group(1) or match.group(2)).strip()[:180]
            continue
        if not line.strip() and not lines:
            continue
        for offset in range(0, max(1, len(line)), MAX_CHUNK):
            piece = line[offset:offset + MAX_CHUNK]
            if lines and size + len(piece) + 1 > MAX_CHUNK:
                flush()
            if not lines:
                start = number
            lines.append(piece)
            size += len(piece) + 1
            if piece.strip():
                end = number
    flush()
    return segments


class Indexer:
    def __init__(self, pool, embeddings):
        self.pool = pool
        self.embeddings = embeddings
        self.signal = Event()
        self.stopped = Event()
        self.thread = Thread(target=self.run, name="rag-index", daemon=True)

    def start(self):
        self.thread.start()

    def wake(self):
        self.signal.set()

    def stop(self):
        self.stopped.set()
        self.wake()
        self.thread.join(timeout=5)

    def run(self):
        while not self.stopped.is_set():
            try:
                self.signal.clear()
                job = self.claim()
                if job:
                    self.process(job)
                    continue
            except Exception:
                log.error("index_worker_error")
            self.signal.wait(1)

    def claim(self):
        with self.pool.connection() as conn:
            return conn.execute(
                """
                UPDATE document_versions
                SET index_status = 'running', claim_id = %s, lease_until = now() + interval '15 minutes'
                WHERE id = (
                    SELECT id FROM document_versions
                    WHERE index_status = 'queued'
                        OR (index_status = 'running' AND lease_until < now())
                    ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                RETURNING id, source, claim_id
                """, (uuid4(),),
            ).fetchone()

    def process(self, job):
        try:
            segments = split_text(job["source"].decode("utf-8-sig"))
            if not 1 <= len(segments) <= MAX_CHUNKS:
                raise ProviderError("invalid_segment_count")
            vectors = []
            for number in range(0, len(segments), 8):
                batch = segments[number:number + 8]
                batch_vectors, _ = self.embeddings.embed([
                    f"{segment.section}\n{segment.body}" for segment in batch
                ])
                vectors.extend(batch_vectors)
            with self.pool.connection() as conn:
                updated = conn.execute(
                    """UPDATE document_versions SET index_status = 'ready', index_error = NULL,
                       embedding_profile = %s, claim_id = NULL, lease_until = NULL
                       WHERE id = %s AND claim_id = %s RETURNING id""",
                    (self.embeddings.profile, job["id"], job["claim_id"]),
                ).fetchone()
                if not updated:
                    return
                conn.execute("DELETE FROM chunks WHERE version_id = %s", (job["id"],))
                with conn.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO chunks VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector)""",
                        [
                            (uuid4(), job["id"], ordinal, segment.section, segment.start,
                             segment.end, segment.body, vector_literal(vector))
                            for ordinal, (segment, vector) in enumerate(zip(segments, vectors), 1)
                        ],
                    )
        except ProviderError as error:
            self.mark_failed(job, error.code)
        except Exception:
            self.mark_failed(job, "index_failed")

    def mark_failed(self, job, error_code):
        log.warning("index_failed version=%s reason=%s", job["id"], error_code)
        with self.pool.connection() as conn:
            conn.execute(
                """UPDATE document_versions SET index_status = 'failed', index_error = %s,
                   claim_id = NULL, lease_until = NULL WHERE id = %s AND claim_id = %s""",
                (error_code, job["id"], job["claim_id"]),
            )
