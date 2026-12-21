"""Validate phase-one fixtures and evaluation expectations without services."""

import json
import re
import sys
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
EXPECTED_COUNTS = {
    "grounded": 6,
    "access": 4,
    "grounding_guard": 5,
    "version": 3,
    "service": 2,
}
SHOP_VISIBILITY = {"shop_public", "shop_internal"}
PLATFORM_VISIBILITY = {"platform_public", "platform_merchant"}
HEADING = re.compile(r"^(?:#{1,6} (.+)|【(.+)】)$")
INSUFFICIENT_REPLY = "当前可查资料没有足够依据回答这个问题。"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def index_rows(rows, field, label):
    indexed = {row[field]: row for row in rows}
    require(len(indexed) == len(rows), f"{label}: duplicate {field}")
    return indexed


def load_sections(path):
    sections = {}
    current = None
    for line in path.read_text(encoding="utf-8").splitlines():
        heading = HEADING.fullmatch(line)
        if heading:
            current = heading.group(1) or heading.group(2)
            require(current not in sections, f"{path.name}: duplicate heading {current}")
            sections[current] = []
        elif current:
            sections[current].append(line)
    require(sections, f"{path.name}: no section headings")
    return {title: "\n".join(lines) for title, lines in sections.items()}


def load_catalog():
    catalog = read_json(FIXTURES / "catalog.json")
    shops = set(index_rows(catalog["shops"], "id", "shops"))
    accounts = index_rows(catalog["accounts"], "id", "accounts")
    for account in accounts.values():
        if account["role"] in {"merchant", "shop_admin"}:
            require(account["shop"] in shops, f"{account['id']}: unknown shop")
        else:
            require(
                account["role"] in {"buyer", "platform_admin"} and account["shop"] is None,
                f"{account['id']}: invalid role or shop",
            )

    documents = index_rows(catalog["documents"], "id", "documents")
    sources = {}
    for doc_id, doc in documents.items():
        visibility = doc["visibility"]
        if visibility in SHOP_VISIBILITY:
            require(doc["shop"] in shops, f"{doc_id}: missing valid shop")
        else:
            require(visibility in PLATFORM_VISIBILITY and doc["shop"] is None,
                    f"{doc_id}: invalid platform scope")
        versions = index_rows(doc["versions"], "version", doc_id)
        require(doc["initial_active"] is None or doc["initial_active"] in versions,
                f"{doc_id}: unknown initial version")
        for number, version in versions.items():
            path = (FIXTURES / version["path"]).resolve()
            require(path.is_relative_to(FIXTURES) and path.is_file(),
                    f"{doc_id} v{number}: fixture file unavailable")
            sources[(doc_id, number)] = load_sections(path)
    return shops, accounts, documents, sources


def can_cite(actor, selected_shop, doc):
    if doc["visibility"] == "platform_public":
        return True
    if doc["visibility"] == "platform_merchant":
        return actor["role"] == "merchant"
    return doc["shop"] == selected_shop and (
        doc["visibility"] == "shop_public" or actor["role"] == "merchant"
    )


def can_manage(actor, doc):
    return (
        actor["role"] == "platform_admin" and doc["visibility"] in PLATFORM_VISIBILITY
    ) or (
        actor["role"] == "shop_admin" and actor["shop"] == doc["shop"]
    )


def validate_question(step, actor, shops, documents, sources, active, label):
    require(actor["role"] in {"buyer", "merchant"} and step["shop"] in shops,
            f"{label}: invalid question context")
    require(actor["role"] != "merchant" or actor["shop"] == step["shop"],
            f"{label}: merchant selected another shop")
    require(bool(step["question"].strip()), f"{label}: empty question")
    expected = step["expected"]
    status = expected["status"]
    citations = expected["citations"]
    require(status in {"answered", "rule_conflict", "insufficient_evidence", "error"},
            f"{label}: invalid status")
    require(bool(citations) == (status in {"answered", "rule_conflict"}),
            f"{label}: citations inconsistent with answer state")
    if status == "insufficient_evidence":
        require(expected["exact_reply"] == INSUFFICIENT_REPLY,
                f"{label}: fixed reply mismatch")
    if status == "error":
        require(expected["code"] in {"generation_unavailable", "embedding_unavailable"},
                f"{label}: invalid model error")
    for citation in citations:
        doc_id = citation["document"]
        number = citation["version"]
        section = citation["section"]
        require(can_cite(actor, step["shop"], documents[doc_id]),
                f"{label}: citation out of scope: {doc_id}")
        require(active[doc_id] == number, f"{label}: citation points to inactive version")
        text = sources[(doc_id, number)].get(section)
        require(text is not None, f"{label}: section missing: {section}")
        require(citation["quotes"] and all(quote and quote in text for quote in citation["quotes"]),
                f"{label}: expected quote absent from {doc_id} v{number} / {section}")
    return len(citations)


def validate_admin(step, actor, documents, sources, active, label):
    doc_id = step["document"]
    number = step["version"]
    require((doc_id, number) in sources, f"{label}: unknown admin target")
    expected = step["expected"]
    allowed = can_manage(actor, documents[doc_id])
    require(allowed == (expected["http"] != 404), f"{label}: manager scope mismatch")
    if expected["http"] == 200:
        if step["operation"] == "publish":
            active[doc_id] = number
        if step["operation"] == "unpublish":
            require(active[doc_id] == number, f"{label}: unpublish target not active")
            active[doc_id] = None
    if "active_version" in expected:
        require(expected["active_version"] == active[doc_id],
                f"{label}: expected active version mismatch")


def main():
    shops, accounts, documents, sources = load_catalog()
    suite = read_json(ROOT / "evals" / "cases.json")
    require(suite["schema_version"] == 1, "Unsupported evaluation schema")
    cases = suite["cases"]
    require([case["id"] for case in cases] == [f"Q{i:02}" for i in range(1, 21)],
            "Expected ordered cases Q01 to Q20")
    counts = Counter(case["category"] for case in cases)
    require(counts == EXPECTED_COUNTS, "Evaluation categories have unexpected sizes")

    steps = 0
    citations = 0
    for case in cases:
        active = {doc_id: doc["initial_active"] for doc_id, doc in documents.items()}
        for target in case.get("setup", {}).get("activate", []):
            key = (target["document"], target["version"])
            require(key in sources, f"{case['id']}: missing scenario fixture")
            active[key[0]] = key[1]
        require(case["steps"], f"{case['id']}: missing steps")
        for number, step in enumerate(case["steps"], start=1):
            label = f"{case['id']} step {number}"
            actor = accounts[step["actor"]]
            action = step["action"]
            steps += 1
            if action == "ask":
                citations += validate_question(step, actor, shops, documents, sources, active, label)
            elif action == "admin":
                validate_admin(step, actor, documents, sources, active, label)
            else:
                require(action == "access" and bool(step["operations"]),
                        f"{label}: invalid access check")
    print(f"PASS: {len(shops)} shops, {len(accounts)} accounts, {len(sources)} fixture versions")
    print(f"PASS: {len(cases)} cases, {steps} steps, {citations} expected citations")
    print("Scope: static fixtures and expectations only; no API, database, browser or model calls.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
