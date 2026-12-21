from pathlib import PurePosixPath
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from .auth import read_actor, write_actor
from .db import record_audit

router = APIRouter(prefix="/admin")
MAX_UPLOAD = 1024 * 1024
ADMIN_ROLES = {"shop_admin", "platform_admin"}
DOCUMENT_LIST = """
    SELECT d.id AS document_id, d.title, d.visibility, d.shop_id, d.active_version_id,
           v.id AS version_id, v.version, v.index_status, v.index_error,
           v.index_attempts, v.created_at,
           EXISTS (SELECT 1 FROM audit_events e WHERE e.document_id = d.id AND e.to_version = v.id
                   AND e.action IN ('publish', 'rollback')) AS was_published,
           (SELECT COUNT(*) FROM chunks c WHERE c.version_id = v.id) AS chunk_count
    FROM documents d JOIN document_versions v ON v.document_id = d.id
"""


def admin_actor(actor):
    if actor["role"] not in ADMIN_ROLES:
        raise HTTPException(403, "role_forbidden")
    return actor


def managed_scope(actor):
    if actor["role"] == "shop_admin":
        return "d.shop_id = %s", (actor["shop_id"],)
    return "d.shop_id IS NULL", ()


def get_managed_document(conn, actor, document_id, lock=False):
    scope, values = managed_scope(actor)
    locking = "FOR UPDATE OF d" if lock else ""
    row = conn.execute(
        f"SELECT d.* FROM documents d WHERE d.id = %s AND {scope} {locking}",
        (document_id, *values),
    ).fetchone()
    if not row:
        raise HTTPException(404, "not_found")
    return row


def get_managed_version(conn, actor, version_id, lock=False):
    scope, values = managed_scope(actor)
    if lock and not conn.execute(
        f"""SELECT d.id FROM documents d JOIN document_versions v ON v.document_id = d.id
            WHERE v.id = %s AND {scope} FOR UPDATE OF d""", (version_id, *values),
    ).fetchone():
        raise HTTPException(404, "not_found")
    row = conn.execute(
        f"""
        SELECT d.id AS document_id, d.title, d.visibility, d.active_version_id,
               current_version.version AS active_version, v.id AS version_id, v.version,
               v.filename, v.index_status, v.index_error, v.index_attempts, v.embedding_profile
        FROM document_versions v JOIN documents d ON d.id = v.document_id
        LEFT JOIN document_versions current_version ON current_version.id = d.active_version_id
        WHERE v.id = %s AND {scope}
        """, (version_id, *values),
    ).fetchone()
    if not row:
        raise HTTPException(404, "not_found")
    return row


def read_upload(file):
    filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
    suffix = PurePosixPath(filename).suffix.lower()
    if not filename or len(filename) > 240 or suffix not in {".md", ".txt", ".pdf"}:
        raise HTTPException(422, "invalid_document")
    source = file.file.read(MAX_UPLOAD + 1)
    if len(source) > MAX_UPLOAD:
        raise HTTPException(413, "file_too_large")
    if suffix == ".pdf":
        if not source.startswith(b"%PDF-"):
            raise HTTPException(422, "invalid_pdf")
    else:
        try:
            text = source.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise HTTPException(422, "invalid_text_encoding") from error
        if not text.strip() or "\x00" in text:
            raise HTTPException(422, "invalid_document")
    return filename, source


def attach_version(conn, actor_id, document_id, version, filename, source):
    version_id = uuid4()
    conn.execute(
        """INSERT INTO document_versions
           (id, document_id, version, filename, source, index_status, index_requested_by)
           VALUES (%s, %s, %s, %s, %s, 'queued', %s)""",
        (version_id, document_id, version, filename, source, actor_id),
    )
    record_audit(conn, actor_id, document_id, "upload", target=version_id)
    return version_id


def create_document(conn, actor_id, title, visibility, shop_id, filename, source, fixture_key=None):
    document_id = uuid4()
    conn.execute(
        """INSERT INTO documents (id, title, visibility, shop_id, fixture_key)
           VALUES (%s, %s, %s, %s, %s)""",
        (document_id, title, visibility, shop_id, fixture_key),
    )
    version_id = attach_version(conn, actor_id, document_id, 1, filename, source)
    return document_id, version_id


@router.get("/documents")
def list_documents(request: Request):
    actor = admin_actor(read_actor(request))
    scope, values = managed_scope(actor)
    with request.app.state.pool.connection() as conn:
        return conn.execute(
            f"{DOCUMENT_LIST} WHERE {scope} ORDER BY d.title, d.id, v.version DESC", values,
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
    if actor["role"] == "shop_admin":
        if visibility not in {"shop_public", "shop_internal"} or shop_id != actor["shop_id"]:
            raise HTTPException(403, "scope_forbidden")
    elif visibility not in {"platform_public", "platform_merchant"} or shop_id:
        raise HTTPException(403, "scope_forbidden")
    clean_title = title.strip()
    if not clean_title:
        raise HTTPException(422, "invalid_document")
    filename, source = read_upload(file)
    with request.app.state.pool.connection() as conn:
        document_id, version_id = create_document(
            conn, actor["user_id"], clean_title, visibility, shop_id, filename, source,
        )
    request.app.state.indexer.wake()
    return {"document_id": document_id, "version_id": version_id, "index_status": "queued"}


@router.get("/documents/{document_id}/versions")
def list_versions(document_id: UUID, request: Request):
    actor = admin_actor(read_actor(request))
    with request.app.state.pool.connection() as conn:
        get_managed_document(conn, actor, document_id)
        return conn.execute(
            f"{DOCUMENT_LIST} WHERE d.id = %s ORDER BY v.version DESC", (document_id,),
        ).fetchall()


@router.post("/documents/{document_id}/versions", status_code=202)
def upload_version(document_id: UUID, request: Request, file: UploadFile = File()):
    actor = admin_actor(write_actor(request))
    with request.app.state.pool.connection() as conn:
        get_managed_document(conn, actor, document_id, lock=True)
        filename, source = read_upload(file)
        version = conn.execute(
            "SELECT MAX(version) + 1 AS next FROM document_versions WHERE document_id = %s",
            (document_id,),
        ).fetchone()["next"]
        version_id = attach_version(conn, actor["user_id"], document_id, version, filename, source)
    request.app.state.indexer.wake()
    return {"version_id": version_id, "version": version, "index_status": "queued"}


@router.get("/versions/{version_id}")
def version_status(version_id: UUID, request: Request):
    actor = admin_actor(read_actor(request))
    with request.app.state.pool.connection() as conn:
        get_managed_version(conn, actor, version_id)
        return conn.execute(f"{DOCUMENT_LIST} WHERE v.id = %s", (version_id,)).fetchone()


@router.get("/versions/{version_id}/preview")
def preview_version(version_id: UUID, request: Request):
    actor = admin_actor(read_actor(request))
    with request.app.state.pool.connection() as conn:
        row = get_managed_version(conn, actor, version_id)
        chunks = conn.execute(
            """SELECT section, line_start, line_end, source_page, body
               FROM chunks WHERE version_id = %s ORDER BY ordinal""", (version_id,),
        ).fetchall()
        source_text = None
        if not chunks and not row["filename"].lower().endswith(".pdf"):
            source = conn.execute("SELECT source FROM document_versions WHERE id = %s",
                                  (version_id,)).fetchone()["source"]
            source_text = source.decode("utf-8-sig")
    return {"title": row["title"], "version": row["version"], "index_status": row["index_status"],
            "chunks": chunks, "source_text": source_text}


def source_download(filename, source):
    media_type = "application/pdf" if filename.lower().endswith(".pdf") else "application/octet-stream"
    encoded = quote(filename, safe="")
    return Response(source, media_type=media_type,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"})


@router.get("/versions/{version_id}/download")
def download_version(version_id: UUID, request: Request):
    actor = admin_actor(read_actor(request))
    with request.app.state.pool.connection() as conn:
        row = get_managed_version(conn, actor, version_id)
        source = conn.execute("SELECT source FROM document_versions WHERE id = %s",
                              (version_id,)).fetchone()["source"]
    return source_download(row["filename"], source)


@router.post("/versions/{version_id}/retry", status_code=202)
def retry_version(version_id: UUID, request: Request):
    actor = admin_actor(write_actor(request))
    with request.app.state.pool.connection() as conn:
        row = get_managed_version(conn, actor, version_id, lock=True)
        if row["index_status"] != "failed":
            raise HTTPException(409, "version_not_failed")
        conn.execute(
            """UPDATE document_versions SET index_status = 'queued', index_error = NULL,
               index_requested_by = %s WHERE id = %s""", (actor["user_id"], version_id),
        )
        record_audit(conn, actor["user_id"], row["document_id"], "retry", target=version_id)
    request.app.state.indexer.wake()
    return {"index_status": "queued"}


def activate_version(conn, actor, version_id, profile):
    row = get_managed_version(conn, actor, version_id, lock=True)
    if row["index_status"] != "ready" or row["embedding_profile"] != profile:
        raise HTTPException(409, "version_not_ready")
    if row["active_version_id"] != version_id:
        conn.execute("UPDATE documents SET active_version_id = %s WHERE id = %s",
                     (version_id, row["document_id"]))
        action = "rollback" if row["active_version"] and row["version"] < row["active_version"] else "publish"
        record_audit(conn, actor["user_id"], row["document_id"], action,
                     previous=row["active_version_id"], target=version_id)


@router.post("/versions/{version_id}/publish")
def publish(version_id: UUID, request: Request):
    actor = admin_actor(write_actor(request))
    with request.app.state.pool.connection() as conn:
        activate_version(conn, actor, version_id, request.app.state.embeddings.profile)
    return {"active_version_id": version_id}


@router.post("/versions/{version_id}/unpublish")
def unpublish(version_id: UUID, request: Request):
    actor = admin_actor(write_actor(request))
    with request.app.state.pool.connection() as conn:
        row = get_managed_version(conn, actor, version_id, lock=True)
        if row["active_version_id"] != version_id:
            raise HTTPException(409, "version_not_active")
        conn.execute("UPDATE documents SET active_version_id = NULL WHERE id = %s", (row["document_id"],))
        record_audit(conn, actor["user_id"], row["document_id"], "unpublish", previous=version_id)
    return {"active_version_id": None}
