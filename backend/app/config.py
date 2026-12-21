from dataclasses import dataclass
from os import getenv
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    database_url: str
    demo_password: str
    mode: str
    secure_cookie: bool
    top_k: int
    mock_index_fail_once_document: UUID | None = None

    @classmethod
    def load(cls):
        load_dotenv(ROOT / ".env")
        mode = getenv("RAG_MODE", "mock").strip()
        if mode not in {"mock", "real"}:
            raise ValueError("RAG_MODE must be mock or real")
        database_host = getenv("RAG_DB_HOST", "").strip()
        database_url = (make_conninfo(host=database_host, user="rag", dbname="rag",
                                      password=getenv("RAG_DB_PASSWORD", ""))
                        if database_host else getenv("DATABASE_URL", "").strip())
        if not database_url:
            raise ValueError("DATABASE_URL is required")
        demo_password = getenv("DEMO_ACCOUNT_PASSWORD", "")
        if demo_password and len(demo_password) < 10:
            raise ValueError("DEMO_ACCOUNT_PASSWORD must contain at least 10 characters")
        top_k = int(getenv("RAG_TOP_K", "8"))
        if not 1 <= top_k <= 30:
            raise ValueError("RAG_TOP_K must be between 1 and 30")
        fault_target = getenv("RAG_MOCK_INDEX_FAIL_ONCE_DOCUMENT", "").strip()
        return cls(database_url, demo_password, mode,
                   getenv("SESSION_COOKIE_SECURE", "").lower() == "true", top_k,
                   UUID(fault_target) if mode == "mock" and fault_target else None)
