import json
import logging
from time import perf_counter
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from psycopg import Error as DatabaseError
from pydantic import BaseModel, Field

from .auth import read_actor, session_actor, write_actor
from .db import vector_literal
from .providers import ProviderError

router = APIRouter()
log = logging.getLogger("rag.ask")
NO_EVIDENCE = "当前可查资料没有足够依据回答这个问题。"
CONFLICT = "当前生效资料的规则存在冲突，请联系店铺核实。"
CHAT_ROLES = {"buyer", "merchant"}
VISIBLE = """
    (d.visibility = 'platform_public'
    OR (d.visibility = 'shop_public' AND d.shop_id = %(shop)s)
    OR (%(merchant)s AND (
        d.visibility = 'platform_merchant'
        OR (d.visibility = 'shop_internal' AND d.shop_id = %(shop)s)
    )))
"""


class ConversationInput(BaseModel):
    role: str
    shop_id: str = Field(min_length=1, max_length=40)


class QuestionInput(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


def scope(actor, shop):
    return {"shop": shop, "merchant": actor["role"] == "merchant"}


def owned_conversation(conn, actor, conversation_id):
    row = conn.execute(
        """SELECT id, shop_id FROM conversations
           WHERE id = %s AND user_id = %s AND role = %s""",
        (conversation_id, actor["user_id"], actor["role"]),
    ).fetchone()
    if not row or (actor["role"] == "merchant" and actor["shop_id"] != row["shop_id"]):
        raise HTTPException(404, "not_found")
    return row


@router.post("/conversations", status_code=201)
def create_conversation(data: ConversationInput, request: Request):
    actor = write_actor(request)
    if actor["role"] not in CHAT_ROLES or actor["role"] != data.role:
        raise HTTPException(403, "role_forbidden")
    if actor["role"] == "merchant" and actor["shop_id"] != data.shop_id:
        raise HTTPException(404, "not_found")
    conversation_id = uuid4()
    with request.app.state.pool.connection() as conn:
        if not conn.execute("SELECT 1 FROM shops WHERE id = %s", (data.shop_id,)).fetchone():
            raise HTTPException(404, "not_found")
        conn.execute("INSERT INTO conversations VALUES (%s, %s, %s, %s)",
                     (conversation_id, actor["user_id"], actor["role"], data.shop_id))
    return {"id": conversation_id, "shop_id": data.shop_id}


def retrieve(conn, actor, shop, embedding, profile, top_k):
    return conn.execute(
        f"""
        WITH allowed AS MATERIALIZED (
            SELECT c.id, c.section, c.body, c.embedding, d.shop_id, d.visibility
            FROM documents d
            JOIN document_versions v ON v.id = d.active_version_id
            JOIN chunks c ON c.version_id = v.id
            WHERE {VISIBLE} AND v.index_status = 'ready' AND v.embedding_profile = %(profile)s
        )
        SELECT id, section, body, shop_id, visibility
        FROM allowed
        ORDER BY embedding <=> %(query)s::vector, id
        LIMIT %(top_k)s
        """,
        {**scope(actor, shop), "query": vector_literal(embedding), "profile": profile, "top_k": top_k},
    ).fetchall()


def validate_decision(decision, candidates):
    if decision.status == "insufficient_evidence" and not decision.evidence:
        return NO_EVIDENCE, []
    if decision.status not in ("answered", "rule_conflict") or not 1 <= len(decision.evidence) <= 10:
        raise ProviderError("generation_unavailable")
    quotes = []
    chunk_ids = []
    for evidence in decision.evidence:
        if type(evidence.candidate) is not int or not 0 <= evidence.candidate < len(candidates):
            raise ProviderError("generation_unavailable")
        chunk = candidates[evidence.candidate]
        if not isinstance(evidence.quote, str) or not evidence.quote.strip() or evidence.quote not in chunk["body"]:
            raise ProviderError("generation_unavailable")
        quotes.append(evidence.quote)
        chunk_ids.append(chunk["id"])
    if decision.status == "rule_conflict" and len(set(chunk_ids)) < 2:
        raise ProviderError("generation_unavailable")
    prefix = CONFLICT + "\n" if decision.status == "rule_conflict" else ""
    return prefix + "\n".join(dict.fromkeys(quotes)), list(dict.fromkeys(chunk_ids))


def persist_answer(conn, actor, conversation, question, body, status, mode, chunk_ids):
    shop = conversation["shop_id"]
    refs = conn.execute(
        f"""
        SELECT c.id, d.title, v.version, c.section
        FROM chunks c JOIN document_versions v ON v.id = c.version_id
        JOIN documents d ON d.active_version_id = v.id
        WHERE c.id = ANY(%(ids)s::uuid[]) AND {VISIBLE}
        ORDER BY d.id, c.id FOR SHARE OF d
        """, {**scope(actor, shop), "ids": chunk_ids},
    ).fetchall() if chunk_ids else []
    by_chunk = {row["id"]: row for row in refs}
    if len(by_chunk) != len(chunk_ids):
        raise ProviderError("context_changed")
    answer_id = uuid4()
    conn.execute(
        """INSERT INTO answers (id, conversation_id, question, body, status, mode)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (answer_id, conversation["id"], question, body, status, mode),
    )
    citations = []
    for ordinal, chunk_id in enumerate(chunk_ids, 1):
        citation_id = uuid4()
        conn.execute("INSERT INTO citations VALUES (%s, %s, %s, %s)",
                     (citation_id, answer_id, chunk_id, ordinal))
        citations.append({**by_chunk[chunk_id], "id": citation_id})
    return answer_id, citations


def event(kind, **data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.post("/conversations/{conversation_id}/messages")
def ask(conversation_id: UUID, data: QuestionInput, request: Request):
    actor = write_actor(request)
    question = data.question.strip()
    if not question:
        raise HTTPException(422, "invalid_question")
    state = request.app.state
    mode = state.settings.mode
    with state.pool.connection() as conn:
        conversation = owned_conversation(conn, actor, conversation_id)
    request_id = request.state.request_id

    def stream():
        times = {"embedding_ms": None, "retrieval_ms": None, "generation_ms": None}
        tokens = {"embedding_tokens": None, "generation_tokens": None}
        outcome = "interrupted"
        yield event("stage", phase="retrieval", mode=mode, request_id=request_id)
        try:
            started = perf_counter()
            vectors, tokens["embedding_tokens"] = state.embeddings.embed([question])
            times["embedding_ms"] = round((perf_counter() - started) * 1000)
            started = perf_counter()
            with state.pool.connection() as conn:
                fresh_actor = session_actor(conn, request)
                owned_conversation(conn, fresh_actor, conversation_id)
                candidates = retrieve(conn, fresh_actor, conversation["shop_id"], vectors[0],
                                      state.embeddings.profile, state.settings.top_k)
            times["retrieval_ms"] = round((perf_counter() - started) * 1000)
            yield event("stage", phase="evidence", mode=mode, request_id=request_id)
            started = perf_counter()
            decision = state.model.decide(question, candidates)
            body, chunk_ids = validate_decision(decision, candidates)
            times["generation_ms"] = round((perf_counter() - started) * 1000)
            tokens["generation_tokens"] = decision.tokens
            with state.pool.connection() as conn:
                fresh_actor = session_actor(conn, request)
                fresh_conversation = owned_conversation(conn, fresh_actor, conversation_id)
                answer_id, citations = persist_answer(conn, fresh_actor, fresh_conversation,
                                                       question, body, decision.status, mode, chunk_ids)
            outcome = decision.status
            lines = body.splitlines(keepends=True)
            for line in lines:
                yield event("answer_delta", text=line)
            yield event("citations", items=citations) + event(
                "done", status=decision.status, answer_id=answer_id, mode=mode, request_id=request_id
            )
        except (ProviderError, HTTPException, DatabaseError) as error:
            if isinstance(error, ProviderError):
                outcome = error.code
            elif isinstance(error, HTTPException):
                outcome = "context_changed"
            else:
                outcome = "retrieval_unavailable"
            yield event("error", code=outcome, request_id=request_id, retryable=True, mode=mode)
        finally:
            log.info("rag_request %s", json.dumps(
                {"request_id": request_id, "mode": mode, "outcome": outcome, **times, **tokens}
            ))

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def citation_record(conn, actor, answer_id, cid, *, download=False):
    answer = conn.execute("SELECT conversation_id FROM answers WHERE id = %s", (answer_id,)).fetchone()
    if not answer:
        raise HTTPException(404, "not_found")
    conversation = owned_conversation(conn, actor, answer["conversation_id"])
    columns = "v.filename, v.source" if download else (
        "d.title, v.version, c.section, c.line_start, c.line_end, c.body AS original"
    )
    citation = conn.execute(
        f"""
        SELECT {columns}
        FROM citations q JOIN chunks c ON c.id = q.chunk_id
        JOIN document_versions v ON v.id = c.version_id
        JOIN documents d ON d.active_version_id = v.id
        WHERE q.answer_id = %(answer_id)s AND q.id = %(cid)s AND {VISIBLE}
        """, {**scope(actor, conversation["shop_id"]), "answer_id": answer_id, "cid": cid},
    ).fetchone()
    if not citation:
        raise HTTPException(404, "not_found")
    return citation


@router.get("/answers/{answer_id}/citations/{cid}")
def citation_preview(answer_id: UUID, cid: UUID, request: Request):
    actor = read_actor(request)
    with request.app.state.pool.connection() as conn:
        return citation_record(conn, actor, answer_id, cid)


@router.get("/answers/{answer_id}/citations/{cid}/download")
def citation_download(answer_id: UUID, cid: UUID, request: Request):
    actor = read_actor(request)
    with request.app.state.pool.connection() as conn:
        row = citation_record(conn, actor, answer_id, cid, download=True)
    filename = quote(row["filename"], safe="")
    return Response(row["source"], media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})
