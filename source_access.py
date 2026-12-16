"""Server-side allowlist for a separately provisioned, read-only ERP source identity."""
from datetime import date
import os
import re

KINDS = ("sales", "payable", "customer_balance", "supplier_balance")


def reserved(row):
    """Keep a named machine account out of staff routes if its permissions change."""
    reader = os.environ.get("ERP_AI_READER", "").strip()
    if not reader or not row or "name" not in row.keys() or row["name"] != reader:
        return False
    return all(reader != os.environ.get(key, "").strip() for key in ("ERP_AGENT_READER", "ERP_GROUP_EDITOR"))


def designated(row):
    """The caller additionally rejects demo mode. An absent feed never enables access."""
    return (reserved(row) and bool(os.environ.get("ERP_AGENT_FILE", "").strip())
            and {"role", "ad_scoped"} <= set(row.keys())
            and row["role"] == "viewer" and row["ad_scoped"] == 0)


def valid_day(value):
    try:
        return type(value) is str and len(value) == 10 and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def permits(method, path, query):
    """Only exact, normalized read routes and session lifecycle calls."""
    if type(query) is not dict or any(type(v) is not str for v in query.values()):
        return False
    if method == "POST":
        return path in ("/api/login", "/api/logout") and not query
    if method != "GET":
        return False
    if path in ("/api/session", "/api/ui-preview/data/ads"):
        return not query
    if path == "/api/trade/stock":
        return query == {"include_jackyun": "1"}
    if path != "/api/trade/orders" or query.get("source") != "jackyun":
        return False
    q, offset = query.get("q", ""), query.get("offset", "")
    if not (q.strip() and q.isprintable() and len(q) <= 100 and re.fullmatch(r"[0-9]{1,6}", offset)):
        return False
    common = {"source", "q", "offset"}
    if query.keys() == common | {"until"}:
        return int(offset) <= 100000 and valid_day(query["until"])
    return (query.keys() == common | {"view", "kind"} and query["view"] == "finance"
            and query["kind"] in KINDS and int(offset) <= 4000)
