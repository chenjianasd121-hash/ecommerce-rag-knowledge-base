from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .db import passwords

router = APIRouter()
COOKIE = "rag_session"
SESSION_SECONDS = 8 * 60 * 60

SESSION_ACTOR = """
    SELECT m.user_id, m.role, m.shop_id, s.csrf_token
    FROM sessions s
    JOIN memberships m ON m.id = s.membership_id
    JOIN users u ON u.id = m.user_id
    WHERE s.token_hash = %s AND s.expires_at > now() AND u.enabled
"""


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


def token_hash(token):
    return sha256(token.encode()).hexdigest()


def session_actor(conn, request):
    token = request.cookies.get(COOKIE, "")
    actor = conn.execute(SESSION_ACTOR, (token_hash(token),)).fetchone() if token else None
    if not actor:
        raise HTTPException(401, "login_required")
    return actor


def read_actor(request):
    with request.app.state.pool.connection() as conn:
        return session_actor(conn, request)


def write_actor(request):
    actor = read_actor(request)
    supplied = request.headers.get("x-csrf-token", "")
    if not compare_digest(supplied.encode(), actor["csrf_token"].encode()):
        raise HTTPException(403, "csrf_invalid")
    return actor


def describe(request, actor):
    return {**actor, "mode": request.app.state.settings.mode}


@router.post("/auth/login")
def login(data: Credentials, request: Request, response: Response):
    with request.app.state.pool.connection() as conn:
        user = conn.execute(
            """
            SELECT u.id, u.password_hash, m.id AS membership_id, m.role, m.shop_id
            FROM users u JOIN memberships m ON m.user_id = u.id
            WHERE u.id = %s AND u.enabled
            ORDER BY m.id LIMIT 1
            """, (data.username.strip(),),
        ).fetchone()
        if not user or not passwords.verify(data.password, user["password_hash"]):
            raise HTTPException(401, "invalid_credentials")
        old_token = request.cookies.get(COOKIE)
        if old_token:
            conn.execute("DELETE FROM sessions WHERE token_hash = %s", (token_hash(old_token),))
        conn.execute("DELETE FROM sessions WHERE expires_at <= now()")
        token, csrf = token_urlsafe(32), token_urlsafe(32)
        conn.execute(
            """INSERT INTO sessions (token_hash, membership_id, csrf_token, expires_at)
               VALUES (%s, %s, %s, now() + make_interval(secs => %s))""",
            (token_hash(token), user["membership_id"], csrf, SESSION_SECONDS),
        )
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        samesite="lax", secure=request.app.state.settings.secure_cookie)
    return describe(request, {"user_id": user["id"], "role": user["role"],
                              "shop_id": user["shop_id"], "csrf_token": csrf})


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    write_actor(request)
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = %s",
                     (token_hash(request.cookies[COOKIE]),))
    response.delete_cookie(COOKIE)
    return {"logged_out": True}


@router.get("/me")
def me(request: Request):
    return describe(request, read_actor(request))


@router.get("/shops")
def shops(request: Request):
    actor = read_actor(request)
    with request.app.state.pool.connection() as conn:
        if actor["role"] in {"merchant", "shop_admin"}:
            return conn.execute("SELECT id, name FROM shops WHERE id = %s",
                                (actor["shop_id"],)).fetchall()
        if actor["role"] == "buyer":
            return conn.execute("SELECT id, name FROM shops ORDER BY id").fetchall()
    return []
