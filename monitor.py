"""Standalone ERP checks. Only aggregate status codes leave this host."""
import argparse
import contextlib
from datetime import datetime
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time

from erp_cli import Client, ClientError
import notifications

TASKS = {
    "reports": "SELECT count(*) FROM job_reports WHERE state='失败'",
    "feed": "SELECT count(*) FROM job_feed_failures",
    "revisions": "SELECT count(*) FROM job_report_dirty WHERE error<>''",
    "deliveries": "SELECT count(*) FROM notify_delivery WHERE status IN ('待确认','平台拒收','报表不可读')",
}


def database(path, checks, now, full=False):
    # mode=rw avoids ever creating a replacement production database.
    with contextlib.closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True, timeout=1)) as db:
        try:
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
            checks["write_lock"] = True
        except sqlite3.OperationalError:
            checks["write_lock"] = False
        db.execute("PRAGMA query_only=ON")
        sql = "PRAGMA integrity_check(1)" if full else "PRAGMA quick_check(1)"
        checks["integrity"] = db.execute(sql).fetchone() == ("ok",)
        if full:
            checks["foreign_keys"] = db.execute("PRAGMA foreign_key_check").fetchone() is None
        checks["wal"] = db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        mode = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
        checks["mode"] = mode == ("demo" if os.getenv("ERP_DEMO") == "1" else "production",)
        heartbeat = db.execute("SELECT heartbeat FROM job_worker WHERE id=1").fetchone()
        checks["worker"] = bool(heartbeat) and -60 <= (now-datetime.fromisoformat(heartbeat[0])).total_seconds() < 180
        for key, query in TASKS.items():
            checks[key] = db.execute(query).fetchone()[0] == 0


def probe(path, url, min_free_mb, full=False):
    now = notifications.now()
    checks = {}
    try:
        checks["disk"] = shutil.disk_usage(path.parent).free >= min_free_mb * 1024**2
    except OSError:
        checks["disk"] = False
    try:
        database(path, checks, now, full)
        checks["database"] = True
    except (sqlite3.Error, OSError, ValueError, TypeError):
        checks["database"] = False
    try:
        client = Client(url)
        with client.http.open(client.base + "/healthz", timeout=5) as response:
            checks["web"] = response.status == 200 and json.loads(response.read(1024)) == {"status":"ok"}
    except (OSError, ValueError, ClientError, http.client.HTTPException, RecursionError):
        checks["web"] = False
    return {"time": now.isoformat(timespec="seconds"), "checks":checks,
            "failed": sorted(k for k,v in checks.items() if not v)}


def alert(result, state, cooldown):
    if os.getenv("ERP_MONITOR_ENABLED") != "1" or os.getenv("ERP_DEMO") == "1":
        return "未启用"
    hook = notifications.HOOK.fullmatch(os.getenv("ERP_MONITOR_WEBHOOK", ""))
    secret = os.getenv("ERP_MONITOR_SECRET", "")
    if not hook or not secret.strip() or len(secret) > 256:
        return "配置错误"
    failed = ",".join(result["failed"])
    epoch = int(time.time())
    # Claim before network I/O in an independent journal, including ambiguous deliveries.
    try:
        with contextlib.closing(sqlite3.connect(str(state), timeout=2)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS monitor_state(id INTEGER PRIMARY KEY, faults TEXT, stamp INTEGER)")
            last = conn.execute("SELECT faults,stamp FROM monitor_state WHERE id=1").fetchone()
            if not failed and (not last or not last[0]):
                return "正常"
            if last and failed == last[0] and 0 <= epoch - last[1] < cooldown:
                return "已限频"
            conn.execute("INSERT OR REPLACE INTO monitor_state VALUES(1,?,?)", (failed,epoch))
    except (OSError,sqlite3.Error):
        return "告警状态不可用"
    text = "禾序 ERP 运行监控 · " + result["time"] + "\n" + ("异常项 " + failed if failed else "所有检查已恢复")
    return notifications.send(hook.group(1), notifications.signed_payload(text, secret, epoch))


def main(argv=None):
    ap = argparse.ArgumentParser(description="ERP 运行巡检，默认一次，标准输出为 JSON")
    ap.add_argument("--interval", type=int, default=0, help="循环间隔秒数，至少 60 秒")
    ap.add_argument("--cooldown", type=int, default=1800)
    ap.add_argument("--min-free-mb", type=int, default=1024)
    ap.add_argument("--full", action="store_true", help="完整性和外键深度检查")
    args = ap.parse_args(argv)
    if (args.interval and args.interval < 60) or args.cooldown < 60 or args.min_free_mb < 1:
        ap.error("检查与重复提醒间隔至少 60 秒，磁盘阈值至少 1 MiB")
    if not os.getenv("ERP_DB") or not os.getenv("ERP_URL"):
        ap.error("请配置 ERP_DB 和 ERP_URL")
    path = Path(os.environ["ERP_DB"]).resolve()
    state = Path(os.getenv("ERP_MONITOR_STATE") or str(path)+".monitor.sqlite3").resolve()
    if path == state:
        ap.error("监控记录须与 ERP 数据库分离")
    while True:
        result = probe(path, os.environ["ERP_URL"], args.min_free_mb, args.full)
        result["alert"] = alert(result, state, args.cooldown)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if not args.interval:
            if result["alert"] in ("配置错误","告警状态不可用","待确认","平台拒收"):
                return 2
            return int(bool(result["failed"]))
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
