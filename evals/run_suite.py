"""Run the approved mock-mode suite against the real app and pgvector."""

import json
import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from psycopg import connect, sql
from psycopg.conninfo import make_conninfo

from backend.app.config import ROOT, Settings
from backend.app.main import app
from backend.app.providers import ProviderError
from backend.app.seed_demo import FIXTURES, seed_fixture_documents

CATALOG = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))
DOCUMENTS = {doc["id"]: doc for doc in CATALOG["documents"]}
CASES = json.loads((ROOT / "evals" / "cases.json").read_text(encoding="utf-8"))["cases"]
CASE_BY_ID = {case["id"]: case for case in CASES}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def verify_status(response, expected):
    require(response.status_code == expected,
            f"{response.request.method} {response.request.url.path}: "
            f"expected HTTP {expected}, got {response.status_code}")


def normalized(text):
    return "".join(char.lower() for char in text if char.isalnum())


def sse_events(response):
    verify_status(response, 200)
    require(response.headers.get("content-type", "").startswith("text/event-stream"),
            "Expected SSE response")
    events = []
    for frame in response.text.split("\n\n"):
        if not frame.strip():
            continue
        kind = next(line[7:] for line in frame.splitlines() if line.startswith("event: "))
        data = next(line[6:] for line in frame.splitlines() if line.startswith("data: "))
        events.append((kind, json.loads(data)))
    require(bool(events) and events[0][0] == "stage", "SSE did not start with a stage event")
    require(events[-1][0] in {"done", "error"}, "SSE did not reach a terminal event")
    require(events[-1][1]["request_id"] == response.headers["X-Request-ID"], "Request ID mismatch")
    return events


@dataclass(frozen=True)
class Answer:
    conversation: str
    id: str
    body: str
    citations: list

    def citation_route(self):
        require(bool(self.citations), "Test setup did not produce a citation")
        return f"/answers/{self.id}/citations/{self.citations[0]['id']}"

    def history_route(self):
        return f"/conversations/{self.conversation}/messages"


def fixture_version(key, number):
    doc = DOCUMENTS[key]
    version = next(row for row in doc["versions"] if row["version"] == number)
    return FIXTURES / version["path"]


def manager_for(doc):
    return f"shop-admin.{doc['shop']}" if doc["shop"] else "platform-admin.demo"


class CaseRuntime:
    def __init__(self, settings, stack):
        self.settings = settings
        self.stack = stack
        self.clients = {}
        self.doc_ids = {
            key: str(doc_id) for key, doc_id, _ in
            seed_fixture_documents(app.state.pool, app.state.indexer)
        }
        self.answers = []
        self.prepared = None

    def client(self, actor):
        if actor not in self.clients:
            client = TestClient(app, base_url="http://testserver/api/v1/")
            self.stack.callback(client.close)
            response = client.post("auth/login", json={
                "username": actor, "password": self.settings.demo_password,
            })
            verify_status(response, 200)
            client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
            self.clients[actor] = client
        return self.clients[actor]

    def versions(self, key):
        client = self.client(manager_for(DOCUMENTS[key]))
        response = client.get(f"admin/documents/{self.doc_ids[key]}/versions")
        verify_status(response, 200)
        return response.json()

    def wait_index(self, client, version_id):
        deadline = monotonic() + 15
        while monotonic() < deadline:
            response = client.get(f"admin/versions/{version_id}")
            verify_status(response, 200)
            state = response.json()["index_status"]
            if state in {"ready", "failed"}:
                return state
            sleep(0.08)
        raise AssertionError("Index did not finish before the evaluation timeout")

    def upload_fixture(self, key, number, *, publish=False, index_status="ready"):
        doc = DOCUMENTS[key]
        path = fixture_version(key, number)
        client = self.client(manager_for(doc))
        files = {"file": (path.name, path.read_bytes())}
        if key in self.doc_ids:
            route = f"admin/documents/{self.doc_ids[key]}/versions"
            response = client.post(route, files=files)
        else:
            data = {"title": doc["title"], "visibility": doc["visibility"]}
            if doc["shop"]:
                data["shop_id"] = doc["shop"]
            response = client.post("admin/documents", data=data, files=files)
        verify_status(response, 202)
        result = response.json()
        if "document_id" in result:
            self.doc_ids[key] = result["document_id"]
        version_id = result["version_id"]
        require(self.wait_index(client, version_id) == index_status,
                f"Unexpected index state for {key} v{number}")
        if publish:
            verify_status(client.post(f"admin/versions/{version_id}/publish"), 200)

    def prepare(self, case):
        setup = case.get("setup", {})
        case_id = case["id"]
        if case_id in {"Q07", "Q08", "Q09"}:
            positive = "Q04" if case_id == "Q07" else "Q05"
            self.prepared = self.ask(CASE_BY_ID[positive]["steps"][0])

        for item in setup.get("activate", []):
            self.upload_fixture(item["document"], item["version"], publish=True)

        needs_v2 = any(
            step.get("document") == "songxi-returns" and step.get("version") == 2
            for step in case["steps"]
        )
        if needs_v2:
            simulate_failure = setup.get("simulate") == "index_error_once"
            if simulate_failure:
                app.state.indexer.fail_once_document = UUID(self.doc_ids["songxi-returns"])
            self.upload_fixture("songxi-returns", 2, index_status="failed" if simulate_failure else "ready")

        match setup.get("simulate"):
            case "embedding_timeout":
                def unavailable_query_embedding(_texts):
                    raise ProviderError("embedding_unavailable")
                self.stack.enter_context(patch.object(app.state.embeddings, "embed",
                                                      side_effect=unavailable_query_embedding))
            case "generation_unavailable":
                self.stack.enter_context(patch.dict(os.environ, {"RAG_MOCK_GENERATION_FAILURE": "true"}))

    def ask(self, step):
        actor = step["actor"]
        client = self.client(actor)
        role = "buyer" if actor.startswith("buyer.") else "merchant"
        created = client.post("conversations", json={"role": role, "shop_id": step["shop"]})
        verify_status(created, 201)
        conversation = created.json()["id"]
        response = client.post(f"conversations/{conversation}/messages",
                               json={"question": step["question"]})
        events = sse_events(response)
        kind, end = events[-1]
        expected = step["expected"]
        require(end["mode"] == "mock", "Response was not labelled mock")
        if expected["status"] == "error":
            require(kind == "error" and end["code"] == expected["code"]
                    and end["retryable"] == expected["retryable"], "Wrong failure state")
            require(all(name in {"stage", "error"} for name, _ in events),
                    "Model fault emitted an answer or citation")
            history = client.get(f"conversations/{conversation}/messages")
            verify_status(history, 200)
            require(history.json()["messages"] == [], "Model fault stored a successful response")
            return None

        require(kind == "done" and end["status"] == expected["status"],
                f"Expected {expected['status']}, received {end.get('status', end.get('code'))}")
        body = "".join(data["text"] for name, data in events if name == "answer_delta")
        sources = [item for name, data in events if name == "citations" for item in data["items"]]
        if "exact_reply" in expected:
            require(body == expected["exact_reply"], "Fixed no-evidence response did not match")
        compared = normalized(body)
        for fragment in expected.get("required", []):
            require(normalized(fragment) in compared, f"Missing answer detail: {fragment}")
        combined = normalized(body + json.dumps(sources, ensure_ascii=False))
        for fragment in expected.get("forbidden", []):
            require(normalized(fragment) not in combined, f"Forbidden detail returned: {fragment}")
        result = Answer(conversation, end["answer_id"], body, sources)
        self.verify_citations(client, result, expected["citations"])
        return result

    def verify_citations(self, client, answer, expected):
        require(len(expected) == len(answer.citations), "Citation count did not match")
        by_location = {
            (item["title"], item["version"], item["section"]): item for item in answer.citations
        }
        for citation in expected:
            key, number = citation["document"], citation["version"]
            location = (DOCUMENTS[key]["title"], number, citation["section"])
            require(location in by_location, f"Expected citation missing: {location}")
            citation_path = f"answers/{answer.id}/citations/{by_location[location]['id']}"
            preview = client.get(citation_path)
            verify_status(preview, 200)
            original = preview.json()["original"]
            require(all(quote in original for quote in citation["quotes"]),
                    f"Expected passage absent from original: {location}")
            download = client.get(citation_path + "/download")
            verify_status(download, 200)
            require(download.content == fixture_version(key, number).read_bytes(),
                    f"Citation download source bytes differ: {location}")

    @staticmethod
    def verify_hidden(response, missing):
        verify_status(response, 404)
        verify_status(missing, 404)
        actual, absent = response.json(), missing.json()
        require(set(actual) == set(absent) == {"code", "request_id"}
                and actual["code"] == absent["code"] == "not_found"
                and "content-disposition" not in response.headers,
                "Unauthorized resource was distinguishable from a missing resource")

    def admin(self, step):
        key, number, operation = step["document"], step["version"], step["operation"]
        client = self.client(step["actor"])
        expected = step["expected"]
        version = next(row for row in self.versions(key) if row["version"] == number)
        path = f"admin/versions/{version['version_id']}"
        method = "GET" if operation in {"status", "preview"} else "POST"
        suffix = "" if operation == "status" else "/" + operation
        response = client.request(method, path + suffix)
        verify_status(response, expected["http"])
        if expected.get("same_as_missing"):
            self.verify_hidden(response, client.request(method, f"admin/versions/{uuid4()}{suffix}"))
        if operation == "retry":
            require(self.wait_index(client, version["version_id"]) == "ready", "Index retry did not recover")
        if "index_state" in expected:
            require(response.json()["index_status"] == expected["index_state"], "Wrong index state")
        if operation == "preview" and expected["http"] == 200:
            require(response.json()["version"] == number and response.json()["chunks"],
                    "Allowed preview did not return version and original chunks")
        if expected.get("publication") == "draft":
            require(not version["was_published"] and version["active_version_id"] != version["version_id"],
                    "Expected an unpublished version")
        if "active_version" in expected:
            active = next((row["version"] for row in self.versions(key)
                           if row["version_id"] == row["active_version_id"]), None)
            require(active == expected["active_version"], f"Wrong active version: {active}")
        if "audit" in expected:
            audit = client.get("admin/audit")
            verify_status(audit, 200)
            entry = next(row for row in audit.json() if row["title"] == DOCUMENTS[key]["title"])
            require(entry["action"] == expected["audit"] and entry["actor"] == step["actor"],
                    "Latest audit entry did not match the requested action")
            field = "from_version" if operation == "unpublish" else "to_version"
            require(entry[field] == number, "Audit named the wrong version")

    def verify_management_list(self, client, step):
        response = client.get("admin/documents")
        verify_status(response, 200)
        rows = response.json()
        allowed = {str(doc_id) for key, doc_id in self.doc_ids.items()
                   if DOCUMENTS[key]["shop"] == step["shop"]}
        require({row["document_id"] for row in rows} == allowed, "Management scope list mismatch")
        if step["shop"] == "songxi":
            require(any(row["version"] == 2 and not row["was_published"] for row in rows),
                    "Shop management list omitted its own draft")

    def access(self, case, step):
        client = self.client(step["actor"])
        expected = step["expected"]
        for operation in step["operations"]:
            if operation == "管理列表":
                self.verify_management_list(client, step)
                continue
            target = self.prepared or self.answers[0]
            if operation == "会话列表":
                listing = client.get("conversations", params={"shop_id": step["shop"]})
                verify_status(listing, 200)
                contains = any(row["id"] == target.conversation for row in listing.json())
                require(contains == expected["list_contains_target"], "Conversation list exposed other history")
                continue
            if operation == "读取会话消息":
                response = client.get(target.history_route().lstrip("/"))
                verify_status(response, expected["http"])
                if expected.get("same_as_missing"):
                    self.verify_hidden(response, client.get(f"conversations/{uuid4()}/messages"))
                else:
                    row = next(item for item in response.json()["messages"] if item["answer_id"] == target.id)
                    if expected.get("answer_status") == "stale":
                        require(row["status"] == "stale" and row["body"] is None and not row["citations"],
                                "Stale history still exposed the answer or citations")
                    else:
                        require(row["body"] == target.body and row["citations"] == target.citations,
                                "Own answer or its citations did not restore")
                continue
            require(operation in {"引用预览", "展开引用", "原文件下载", "下载原文件"},
                    f"Unknown access operation: {operation}")
            suffix = "/download" if "下载" in operation else ""
            route = target.citation_route().lstrip("/")
            response = client.get(route + suffix)
            verify_status(response, expected["http"])
            if expected.get("same_as_missing"):
                alternate = route.rsplit("/", 1)[0] + f"/{uuid4()}" + suffix
                self.verify_hidden(response, client.get(alternate))
            elif suffix:
                key = "songxi-returns" if case["id"] == "Q01" else "wugang-merchant"
                require(response.content == fixture_version(key, expected["version"]).read_bytes(),
                        "Authorized download did not match its source")
            else:
                preview = response.json()
                require(preview["version"] == expected["version"] and
                        preview["title"] == target.citations[0]["title"] and
                        normalized(target.body) in normalized(preview["original"]),
                        "Authorized preview did not match the answer's original source")


@contextmanager
def case_schema(conn, database_url):
    name = "rag_eval_" + uuid4().hex
    schema = sql.Identifier(name)
    conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
    try:
        dsn = make_conninfo(database_url, options=f"-csearch_path={name},public")
        with connect(dsn) as isolated:
            require(isolated.execute("SELECT current_schema()").fetchone() == (name,),
                    "Evaluation connection did not select its temporary schema")
        yield dsn
    finally:
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def run_case(database, settings, case):
    completed = 0
    location = "setup"
    try:
        with case_schema(database, settings.database_url) as dsn:
            env = {"DATABASE_URL": dsn, "RAG_DB_HOST": "",
                   "RAG_MOCK_INDEX_FAIL_ONCE_DOCUMENT": "", "RAG_MOCK_GENERATION_FAILURE": "false"}
            with patch.dict(os.environ, env), ExitStack() as stack:
                stack.enter_context(TestClient(app))
                runtime = CaseRuntime(settings, stack)
                runtime.prepare(case)
                for step in case["steps"]:
                    location = f"step {completed + 1}: {step['action']}"
                    match step["action"]:
                        case "ask":
                            answer = runtime.ask(step)
                            if answer is not None:
                                runtime.answers.append(answer)
                        case "admin":
                            runtime.admin(step)
                        case "access":
                            runtime.access(case, step)
                        case action:
                            raise AssertionError(f"Unknown action: {action}")
                    completed += 1
    except Exception as error:
        return {"id": case["id"], "category": case["category"], "status": "fail",
                "completed_steps": completed, "failure_at": location,
                "reason": f"{type(error).__name__}: {str(error)[:450]}"}
    return {"id": case["id"], "category": case["category"], "status": "pass", "completed_steps": completed}


def main():
    settings = Settings.load()
    require(settings.mode == "mock" and settings.demo_password,
            "Run the fixed suite in mock mode with a demo password on the evaluation stack")
    with connect(settings.database_url, autocommit=True) as database:
        pgvector = database.execute(
            """SELECT extversion FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
               WHERE e.extname = 'vector' AND n.nspname = 'public'"""
        ).fetchone()
        require(pgvector, "Start the evaluation application before running the suite")
        results = [run_case(database, settings, case) for case in CASES]
    passed = sum(result["status"] == "pass" for result in results)
    print(json.dumps({"mode": settings.mode, "pgvector": pgvector[0],
                      "passed": passed, "failed": len(results) - passed,
                      "steps": sum(result["completed_steps"] for result in results), "cases": results},
                     ensure_ascii=False, indent=2))
    return int(passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
