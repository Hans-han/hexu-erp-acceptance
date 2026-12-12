"""Receive Feishu bot DMs via lark-cli and answer exact ERP lookups."""
import argparse
import contextlib
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import uuid

EVENT = "im.message.receive_v1"
HELP = "可用指令：订单 <订单号>、库存 <SKU>、商品 <SKU>、帮助。"
REPORTS = {"待认领":"pending", "余额预警":"alerts", "经营汇总":"overview"}
DAY = 86400
MAX_ROWS = 8


def allowlist(value):
    users = {entry.strip() for entry in value.split(",") if entry.strip()}
    if not users or any(not re.fullmatch(r"ou_[a-zA-Z0-9_-]{1,128}", user) for user in users):
        raise ValueError("ERP_FEISHU_ALLOWED_OPEN_IDS 应为逗号分隔的用户 open_id")
    return users


def authorized(event, users, now):
    if not isinstance(event, dict) or event.get("type") != EVENT:
        return False
    if event.get("message_type") != "text" or event.get("chat_type") != "p2p" or event.get("sender_type") != "user":
        return False
    user, mid, created = (event.get(key) for key in ("sender_id", "message_id", "create_time"))
    if not isinstance(user, str) or user not in users or not isinstance(mid, str) or not re.fullmatch(r"om_[a-zA-Z0-9_-]{1,128}", mid):
        return False
    if not isinstance(created, str) or not re.fullmatch(r"[0-9]{13}", created):
        return False
    age = now - int(created) / 1000
    return -60 <= age <= DAY and isinstance(event.get("content"), str) and len(event["content"]) <= 300


def display(value):
    if value is None:
        return "待确认"
    return " ".join(str(value).split())[:100]


def amount(value):
    if value is None:
        return "待确认"
    return f"{'-' if value < 0 else ''}{abs(value)//100:,}.{abs(value)%100:02d} 元"


def report_text(cmd, report):
    if cmd == "经营汇总":
        return (f"分销累计 · {report['order_count']} 单 · 净销售 {amount(report['net_sales'])}\n"
                f"应收余额 {amount(report['receivable'])} · 应付余额 {amount(report['payable'])}\n"
                f"缺零售价 {report['missing_retail']} 行，销售额以已录入数据为准。")
    rows = report["rows"]
    if cmd == "待认领":
        count = report.get("total", str(len(rows)) + ("+" if report.get("next_offset") is not None else ""))
        lines = [f"待认领 {count} 行"]
        for r in rows[:MAX_ROWS]:
            lines.append(f"{display(r['order_no'])} · {display(r['sku'])} · {display(r['qty'])} 件")
    else:
        lines = [f"消耗截至 {report['date']} · 余额截至 {report['balance_date']} · 需关注 {len(rows)} 家"]
        for r in rows[:MAX_ROWS]:
            lines.append(f"{display(r['client'])} · {display(r['status'])} · {amount(r['balance'])}"
                         f"（快照 {display(r['balance_date'])}） · 预计可投天数 {display(r['days_left'])}")
    if len(rows) > MAX_ROWS or report.get("next_offset") is not None:
        lines.append("更多记录请在 ERP 工作台查看。")
    return "\n".join(lines)


def answer(text, query, reports=False):
    if reports and text.strip() in REPORTS:
        cmd = text.strip()
        return report_text(cmd, query(cmd, ""))
    if reports and text.strip() == "帮助":
        return HELP + "汇总指令：" + "、".join(REPORTS) + "。"
    pieces = text.strip().split(maxsplit=1)
    if len(pieces) != 2 or pieces[0] not in ("订单", "库存", "商品"):
        return HELP
    cmd, key = pieces
    if len(key) > 128 or not key.isprintable():
        return HELP
    result = query(cmd, key)
    if cmd == "商品":
        product = result["product"]
        if product["sku"] != key:
            return "未找到对应的商品记录。"
        return (f"商品 {key}\n名称 {display(product['name'])} · 品牌 {display(product['brand']) or '未填写'}"
                f" · 修订 {display(product['revision'])}")
    field = "order_no" if cmd == "订单" else "sku"
    rows = [r for r in result["rows"] if r[field] == key]
    if not rows:
        return "未找到对应的" + cmd + "记录。"
    lines = [f"{cmd} {key}"]
    for row in rows[:MAX_ROWS]:
        if cmd == "订单":
            lines.append(" · ".join([display(row["sku"]), display(row["status"]), display(row["qty"])+" 件"]))
        else:
            lines.append(f"{display(row['warehouse'])}（{display(row['owner'])}） · 实存 {display(row['on_hand'])} · 占用 {display(row['reserved'])} · 可用 {display(row['available'])}")
    if len(rows) > MAX_ROWS or result.get("next_offset") is not None:
        lines.append("更多记录请在 ERP 工作台查看。")
    return "\n".join(lines)


def open_receipts(path):
    path = Path(path).expanduser()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    db = sqlite3.connect(path, timeout=5)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS receipts(
            message_hash TEXT PRIMARY KEY, created INTEGER NOT NULL, state TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS receipt_date ON receipts(created)")
    return db


def handle(event, users, db, query, reply, now=None):
    now = int(time.time() if now is None else now)
    if not authorized(event, users, now):
        return "ignored"
    mid = event["message_id"]
    digest = hashlib.sha256(mid.encode()).hexdigest()
    with db:
        db.execute("DELETE FROM receipts WHERE created < ?", (now - 2*DAY,))
        claimed = db.execute("INSERT OR IGNORE INTO receipts VALUES(?,?,'pending')", (digest,now))
    if not claimed.rowcount:
        return "duplicate"
    try:
        report_users = os.getenv("ERP_FEISHU_REPORT_OPEN_IDS", "")
        reports = bool(report_users) and event["sender_id"] in allowlist(report_users)
        text = answer(event["content"], query, reports)
    except Exception:
        logging.warning("ERP 查询失败；请检查只读账号和服务状态")
        text = "ERP 暂时无法查询。请稍后重发指令或联系管理员。"
    # Both attempts target the original message with the same provider-side idempotency key.
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, "feishu-erp:" + mid))
    state = "unconfirmed"
    for attempt in range(2):
        try:
            reply(mid, text, key)
        except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
            logging.warning("飞书回复未确认（第 %s 次）", attempt+1)
        else:
            state = "sent"
            break
    with db:
        db.execute("UPDATE receipts SET state=? WHERE message_hash=?", (state,digest))
    return state


def lark_env():
    # The Feishu subprocess does not need the ERP service account or import tokens.
    return {k:v for k,v in os.environ.items() if not k.startswith("ERP_")}


def reply_lark(mid, text, key):
    result = subprocess.run(["lark-cli","im","+messages-reply","--as","bot","--message-id",mid,
                             "--text","-","--idempotency-key",key,"--format","json"],
                            input=text, text=True, capture_output=True, timeout=12, env=lark_env())
    if result.returncode or json.loads(result.stdout).get("ok") is not True:
        raise RuntimeError("飞书回复未确认")


def query_erp(cmd, key):
    from erp_cli import Client, summary
    client = Client(os.environ["ERP_URL"])
    with client.session(os.environ["ERP_FEISHU_ERP_USER"], password=os.environ["ERP_FEISHU_ERP_PASSWORD"]) as identity:
        if identity["role"] != "viewer":
            raise ValueError("飞书机器人需要只读 ERP 账号")
        if cmd in REPORTS:
            return summary(client, REPORTS[cmd])
        if cmd == "订单":
            return client.request("/api/trade/orders", query={"order_no":key,"limit":MAX_ROWS+1})
        if cmd == "商品":
            return client.request("/api/products/detail", query={"sku":key})
        return client.request("/api/trade/stock", query={"sku":key})


def run(db, users):
    command = ["lark-cli","event","consume",EVENT,"--as","bot"]
    # Keep stdin open until shutdown. lark-cli treats EOF as a stop signal.
    with subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          text=True,encoding="utf-8",env=lark_env()) as consumer:
        try:
            for line in consumer.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    logging.warning("已忽略无法解析的飞书事件")
                    continue
                handle(event,users,db,query_erp,reply_lark)
        finally:
            consumer.stdin.close()
            if consumer.poll() is None:
                try:
                    consumer.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    consumer.terminate()
        return consumer.wait()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    for key in ("ERP_URL","ERP_FEISHU_ERP_USER","ERP_FEISHU_ERP_PASSWORD"):
        if not os.environ.get(key):
            parser.error("缺少 " + key)
    users = allowlist(os.getenv("ERP_FEISHU_ALLOWED_OPEN_IDS",""))
    state = os.getenv("ERP_FEISHU_STATE") or "~/.local/state/hexu-erp/feishu-receipts.sqlite3"
    with contextlib.closing(open_receipts(state)) as db:
        return run(db, users)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError,OSError,sqlite3.Error) as exc:
        sys.exit("飞书机器人启动或状态存储出错：" + type(exc).__name__)
