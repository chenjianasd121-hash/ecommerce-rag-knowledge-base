import json
from pathlib import Path
from time import monotonic, sleep

from .config import ROOT, Settings
from .db import open_database, seed_accounts
from .documents import activate_version, create_document
from .indexing import Indexer
from .providers import make_providers

FIXTURES = ROOT / "fixtures"


def source_for(document):
    version = next(entry for entry in document["versions"]
                   if entry["version"] == document["initial_active"])
    path = FIXTURES / Path(version["path"])
    return path.name, path.read_bytes()


def normalize_source(source):
    return source.decode("utf-8-sig").replace("\r\n", "\n").strip()


def seed_document(conn, document, actor):
    key = document["id"]
    known = conn.execute("SELECT id FROM documents WHERE fixture_key = %s", (key,)).fetchone()
    if known:
        return known["id"]
    filename, source = source_for(document)
    # Adopt the identical stage-two upload if present, keeping its history and references.
    same_title = conn.execute(
        """SELECT d.id, v.source FROM documents d JOIN document_versions v ON v.document_id = d.id
           WHERE d.fixture_key IS NULL AND d.title = %s AND d.visibility = %s
             AND d.shop_id IS NOT DISTINCT FROM %s AND v.version = 1 ORDER BY d.id""",
        (document["title"], document["visibility"], document["shop"]),
    ).fetchall()
    for existing in same_title:
        if normalize_source(existing["source"]) == normalize_source(source):
            conn.execute("UPDATE documents SET fixture_key = %s WHERE id = %s", (key, existing["id"]))
            return existing["id"]
    document_id, _ = create_document(
        conn, actor["user_id"], document["title"], document["visibility"], document["shop"],
        filename, source, fixture_key=key,
    )
    return document_id


def publish_baseline(pool, document_id, actor, profile):
    deadline = monotonic() + 45
    while monotonic() < deadline:
        with pool.connection() as conn:
            document = conn.execute(
                "SELECT active_version_id FROM documents WHERE id = %s FOR UPDATE", (document_id,)
            ).fetchone()
            already_managed = conn.execute(
                """SELECT 1 FROM audit_events WHERE document_id = %s
                   AND action IN ('publish', 'rollback', 'unpublish') LIMIT 1""", (document_id,),
            ).fetchone()
            if document["active_version_id"] or already_managed:
                return "existing"
            version = conn.execute(
                "SELECT id, index_status FROM document_versions WHERE document_id = %s AND version = 1",
                (document_id,),
            ).fetchone()
            if version["index_status"] == "failed":
                raise RuntimeError("Demo baseline index failed; inspect its version in the admin workspace")
            if version["index_status"] == "ready":
                activate_version(conn, actor, version["id"], profile)
                return "published"
        sleep(0.4)
    raise TimeoutError("Demo baseline index is still pending")


def seed_fixture_documents(pool, indexer):
    catalog = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))
    for document in catalog["documents"]:
        if document["initial_active"] is None:
            continue
        shop = document["shop"]
        actor = {"user_id": f"shop-admin.{shop}" if shop else "platform-admin.demo",
                 "role": "shop_admin" if shop else "platform_admin", "shop_id": shop}
        with pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(78021825)")
            doc_id = seed_document(conn, document, actor)
        indexer.wake()
        result = publish_baseline(pool, doc_id, actor, indexer.embeddings.profile)
        yield document["id"], doc_id, result


def main():
    settings = Settings.load()
    if not settings.demo_password:
        raise ValueError("Set DEMO_ACCOUNT_PASSWORD to provision the local demo accounts")
    embeddings, _ = make_providers(settings.mode)
    pool = open_database(settings.database_url)
    try:
        seed_accounts(pool, settings.demo_password)
        indexer = Indexer(pool, embeddings)
        indexer.start()
        try:
            for key, doc_id, result in seed_fixture_documents(pool, indexer):
                print(f"{key} {doc_id} {result}")
        finally:
            indexer.stop()
    finally:
        pool.close()


if __name__ == "__main__":
    main()
