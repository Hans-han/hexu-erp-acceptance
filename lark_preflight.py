"""Check ERP bot prerequisites without subscribing to events or sending messages."""
import json
import os
import subprocess
from urllib.error import URLError

from erp_cli import Client, ClientError
from feishu_bot import EVENT, allowlist, lark_env


class MissingConfig(ValueError):
    pass


def open_id_allowlist():
    value = os.getenv("ERP_FEISHU_ALLOWED_OPEN_IDS", "")
    if not value.strip():
        raise MissingConfig()
    return bool(allowlist(value))


def lark_json(args, stdin=""):
    result = subprocess.run(["lark-cli", *args], input=stdin, capture_output=True, text=True,
                            timeout=22, env={**lark_env(), "LARKSUITE_CLI_NO_UPDATE_NOTIFIER":"1",
                                             "LARKSUITE_CLI_NO_SKILLS_NOTIFIER":"1"})
    if result.returncode:
        raise ValueError("command failed")
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        raise ValueError("unexpected envelope")
    return value


def bot_online():
    # This endpoint identifies only the caller's bot. Never print its app/user identifiers.
    value = lark_json(["api", "GET", "/open-apis/bot/v3/info", "--as", "bot", "--json"])
    if value.get("ok") is not True or value.get("identity") != "bot":
        return False
    return value["data"]["activate_status"] == 2


def event_schema():
    value = lark_json(["event", "schema", EVENT, "--json"])
    fields = value["resolved_output_schema"]["properties"]
    return (value.get("key") == EVENT and "bot" in value["auth_types"]
            and EVENT in value["required_console_events"]
            and "im:message.p2p_msg:readonly" in value["scopes"]
            and {"type", "message_type", "chat_type", "sender_type", "message_id", "sender_id",
                 "create_time", "content"} <= fields.keys())


def consume_preview():
    value = lark_json(["event", "consume", EVENT, "--as", "bot", "--dry-run"])
    decision = value["data"]["decision"]
    return (value.get("ok") is True and value.get("dry_run") is True
            and decision.get("event_key") == EVENT and decision.get("identity") == "bot"
            and decision.get("status") == "ready")


def reply_preview():
    # Synthetic message ID and UUID. The command must always carry --dry-run.
    mid = "om_preflight"
    uid = "10b750a6-9834-49e1-ab2d-c64b09fddc5b"
    value = lark_json(["im", "+messages-reply", "--as", "bot", "--dry-run", "--json",
                       "--message-id", mid, "--text", "-", "--idempotency-key", uid], "ERP preflight")
    plan = value["data"]["api"][0]
    return (value.get("ok") is True and value.get("dry_run") is True and value.get("identity") == "bot"
            and plan.get("method") == "POST" and plan["url"].endswith("/" + mid + "/reply")
            and plan["body"].get("uuid") == uid and plan["body"].get("msg_type") == "text"
            and json.loads(plan["body"]["content"]) == {"text": "ERP preflight"})


def erp_viewer_read():
    user, password, url = (os.getenv(key) for key in ("ERP_FEISHU_ERP_USER", "ERP_FEISHU_ERP_PASSWORD", "ERP_URL"))
    if not all((user, password, url)):
        raise MissingConfig()
    client = Client(url)
    with client.session(user, password=password) as identity:
        if identity.get("role") != "viewer":
            return False
        result = client.request("/api/trade/orders", query={"order_no": "__erp_bot_preflight__", "limit": 1})
        return isinstance(result, dict) and isinstance(result.get("rows"), list) and "next_offset" in result


def readiness():
    checks = {}
    for key, check in (("bot_online_enabled", bot_online), ("event_schema", event_schema),
                       ("consume_dry_run", consume_preview), ("reply_idempotency_dry_run", reply_preview),
                       ("open_id_allowlist", open_id_allowlist),
                       ("erp_viewer_http_read", erp_viewer_read)):
        try:
            checks[key] = "pass" if check() else "fail"
        except MissingConfig:
            checks[key] = "missing_configuration"
        except FileNotFoundError:
            checks[key] = "executable_missing"
        except (subprocess.TimeoutExpired, TimeoutError):
            checks[key] = "timeout"
        except (ClientError, URLError, OSError, ValueError, LookupError, TypeError, AttributeError):
            checks[key] = "fail"
    return {"preflight_passed": all(v == "pass" for v in checks.values()), "checks": checks,
            "live_message_delivery": "requires_tenant_test", "daily_report_webhook": "separate_worker"}


def main():
    report = readiness()
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["preflight_passed"] else 1
