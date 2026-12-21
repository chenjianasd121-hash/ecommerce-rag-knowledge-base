from fastapi import APIRouter, Query, Request

from .auth import read_actor
from .documents import admin_actor, managed_scope

router = APIRouter(prefix="/admin")


@router.get("/audit")
def audit(request: Request, limit: int = Query(100, ge=1, le=200)):
    actor = admin_actor(read_actor(request))
    scope, values = managed_scope(actor)
    with request.app.state.pool.connection() as conn:
        return conn.execute(
            f"""
            SELECT e.id, e.actor, e.action, e.created_at, d.title,
                   previous.version AS from_version, target.version AS to_version
            FROM audit_events e JOIN documents d ON d.id = e.document_id
            LEFT JOIN document_versions previous ON previous.id = e.from_version
            LEFT JOIN document_versions target ON target.id = e.to_version
            WHERE {scope} ORDER BY e.created_at DESC, e.id DESC LIMIT %s
            """, (*values, limit),
        ).fetchall()


@router.get("/feedback-summary")
def feedback_summary(request: Request):
    actor = admin_actor(read_actor(request))
    values = ()
    if actor["role"] == "shop_admin":
        scope = "session.shop_id = %s"
        values = (actor["shop_id"],)
    else:
        scope = """
            EXISTS (SELECT 1 FROM citations c WHERE c.answer_id = a.id)
            AND NOT EXISTS (
                SELECT 1 FROM citations c JOIN chunks k ON k.id = c.chunk_id
                JOIN document_versions v ON v.id = k.version_id
                JOIN documents d ON d.id = v.document_id
                WHERE c.answer_id = a.id AND d.shop_id IS NOT NULL
            )
        """
    with request.app.state.pool.connection() as conn:
        return conn.execute(
            f"""
            SELECT a.mode, f.rating, f.reason, COUNT(*) AS count
            FROM answer_feedback f JOIN answers a ON a.id = f.answer_id
            JOIN conversations session ON session.id = a.conversation_id
            WHERE {scope}
            GROUP BY a.mode, f.rating, f.reason ORDER BY a.mode, f.rating, f.reason
            """, values,
        ).fetchall()
