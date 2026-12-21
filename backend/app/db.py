import json

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pwdlib import PasswordHash

from .config import ROOT

passwords = PasswordHash.recommended()


def open_database(url):
    pool = ConnectionPool(
        url, min_size=1, max_size=8, open=False,
        kwargs={"row_factory": dict_row}, timeout=8,
    )
    try:
        pool.open(wait=True, timeout=15)
        migrate(pool)
    except Exception:
        pool.close()
        raise
    return pool


def migrate(pool):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(78021824)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        for migration in sorted((ROOT / "backend" / "migrations").glob("*.sql")):
            if not conn.execute("SELECT 1 FROM schema_migrations WHERE name = %s",
                                (migration.name,)).fetchone():
                conn.execute(migration.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations VALUES (%s)", (migration.name,))


def seed_accounts(pool, demo_password):
    if not demo_password:
        return
    catalog = json.loads((ROOT / "fixtures" / "catalog.json").read_text(encoding="utf-8"))
    with pool.connection() as conn:
        for shop in catalog["shops"]:
            conn.execute("INSERT INTO shops VALUES (%s, %s) ON CONFLICT DO NOTHING",
                         (shop["id"], shop["name"]))
        for account in catalog["accounts"]:
            if not conn.execute("SELECT 1 FROM users WHERE id = %s",
                                (account["id"],)).fetchone():
                conn.execute("INSERT INTO users VALUES (%s, %s) ON CONFLICT DO NOTHING",
                             (account["id"], passwords.hash(demo_password)))
            conn.execute(
                "INSERT INTO memberships (user_id, role, shop_id) VALUES (%s, %s, %s)"
                " ON CONFLICT DO NOTHING", (account["id"], account["role"], account["shop"]),
            )


def vector_literal(values):
    return "[" + ",".join(map(str, values)) + "]"


def record_audit(conn, actor, document_id, action, previous=None, target=None):
    conn.execute(
        """INSERT INTO audit_events (actor, document_id, action, from_version, to_version)
           VALUES (%s, %s, %s, %s, %s)""", (actor, document_id, action, previous, target),
    )
