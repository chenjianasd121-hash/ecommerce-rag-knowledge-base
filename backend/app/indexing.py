from dataclasses import dataclass
from io import BytesIO
import logging
from pathlib import PurePosixPath
import re
from threading import Event, Thread
from uuid import uuid4

from pypdf import PdfReader

from .db import record_audit, vector_literal
from .providers import ProviderError

log = logging.getLogger("rag.index")
MAX_CHUNK = 1100
MAX_CHUNKS = 400
MAX_PDF_PAGES = 80
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$|^【(.+)】$")


@dataclass(frozen=True)
class Segment:
    section: str
    start: int
    end: int
    body: str
    page: int | None = None


def split_text(text, page=None):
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
            segments.append(Segment(heading, start, end, body, page))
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


def extract_segments(filename, source):
    if PurePosixPath(filename).suffix.lower() != ".pdf":
        return split_text(source.decode("utf-8-sig"))
    try:
        reader = PdfReader(BytesIO(source))
        if reader.is_encrypted:
            raise ProviderError("pdf_encrypted")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ProviderError("pdf_page_limit")
        segments = []
        for page_number, page in enumerate(reader.pages, 1):
            segments.extend(split_text(page.extract_text() or "", page_number))
            if len(segments) > MAX_CHUNKS:
                raise ProviderError("invalid_segment_count")
    except ProviderError:
        raise
    except Exception as error:
        raise ProviderError("pdf_parse_failed") from error
    if not segments:
        raise ProviderError("pdf_no_text")
    return segments


class Indexer:
    def __init__(self, pool, embeddings, fail_once_document=None):
        self.pool = pool
        self.embeddings = embeddings
        self.fail_once_document = fail_once_document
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
                SET index_status = 'running', claim_id = %s,
                    index_attempts = index_attempts + 1, lease_until = now() + interval '15 minutes'
                WHERE id = (
                    SELECT id FROM document_versions
                    WHERE index_status = 'queued'
                        OR (index_status = 'running' AND lease_until < now())
                    ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                RETURNING id, document_id, version, filename, source, claim_id,
                          index_attempts, index_requested_by
                """, (uuid4(),),
            ).fetchone()

    def process(self, job):
        try:
            if (
                self.fail_once_document is not None
                and job["document_id"] == self.fail_once_document
                and job["version"] == 2 and job["index_attempts"] == 1
            ):
                raise ProviderError("simulated_index_failure")
            segments = extract_segments(job["filename"], job["source"])
            if not 1 <= len(segments) <= MAX_CHUNKS:
                raise ProviderError("invalid_segment_count")
            vectors = []
            for number in range(0, len(segments), 8):
                batch = segments[number:number + 8]
                batch_vectors, _ = self.embeddings.embed([
                    f"{segment.section}\n{segment.body}" for segment in batch
                ])
                vectors.extend(batch_vectors)
            self.complete(job, segments, vectors)
        except ProviderError as error:
            self.mark_failed(job, error.code)
        except Exception:
            self.mark_failed(job, "index_failed")

    def complete(self, job, segments, vectors):
        with self.pool.connection() as conn:
            conn.execute("SELECT 1 FROM documents WHERE id = %s FOR UPDATE", (job["document_id"],))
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
                    """INSERT INTO chunks (id, version_id, ordinal, section, line_start, line_end,
                       body, embedding, source_page) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s)""",
                    [
                        (uuid4(), job["id"], ordinal, segment.section, segment.start,
                         segment.end, segment.body, vector_literal(vector), segment.page)
                        for ordinal, (segment, vector) in enumerate(zip(segments, vectors, strict=True), 1)
                    ],
                )
            if job["index_requested_by"]:
                record_audit(conn, job["index_requested_by"], job["document_id"], "index_ready",
                             target=job["id"])

    def mark_failed(self, job, error_code):
        log.warning("index_failed version=%s reason=%s", job["id"], error_code)
        with self.pool.connection() as conn:
            conn.execute("SELECT 1 FROM documents WHERE id = %s FOR UPDATE", (job["document_id"],))
            updated = conn.execute(
                """UPDATE document_versions SET index_status = 'failed', index_error = %s,
                   claim_id = NULL, lease_until = NULL WHERE id = %s AND claim_id = %s RETURNING id""",
                (error_code, job["id"], job["claim_id"]),
            ).fetchone()
            if updated and job["index_requested_by"]:
                record_audit(conn, job["index_requested_by"], job["document_id"], "index_failed",
                             target=job["id"])
