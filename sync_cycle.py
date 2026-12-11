"""Opt-in Shanghai-time batch coordinator for opt-in read-only upstream adapters."""
import argparse
import contextlib
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

BASE = Path(__file__).resolve().parent
SHANGHAI = timezone(timedelta(hours=8))
FMT = "%Y-%m-%d %H:%M:%S"
PROVIDERS = ("jackyun", "supplier", "stock", "spend", "qianchuan_spend", "wallet", "account_balance")
DAY = timedelta(days=1)
SCHEMA = """CREATE TABLE IF NOT EXISTS native_sync_state (
    provider TEXT PRIMARY KEY, watermark TEXT, last_success TEXT, last_attempt TEXT NOT NULL,
    state TEXT NOT NULL, message TEXT NOT NULL)"""


def integer(config, key, default, low, high):
    number = config.get(key, default)
    if type(number) is not int or not low <= number <= high:
        raise ValueError(f"{key} 须为 {low} 至 {high} 的整数")
    return number


def filename(config, key):
    val = config.get(key)
    if not isinstance(val, str) or not val or not Path(val).is_absolute():
        raise ValueError(f"{key} 须为服务器内的绝对路径")
    return val


def stamp(value):
    try:
        parsed = datetime.strptime(value,FMT)
        if parsed.strftime(FMT) != value:
            raise ValueError
        return parsed.replace(tzinfo=SHANGHAI)
    except (TypeError,ValueError):
        raise ValueError("北京时间须为 YYYY-MM-DD HH:MM:SS") from None


def read_watermark(db, provider):
    row = db.execute("SELECT watermark FROM native_sync_state WHERE provider=?", (provider,)).fetchone()
    return row[0] if row else None


def mark(db, provider, state, now, message, watermark=None):
    at = now.isoformat(timespec="seconds")
    success = at if state == "success" else None
    db.execute("""INSERT INTO native_sync_state(provider,watermark,last_success,last_attempt,state,message)
        VALUES (?,?,?,?,?,?) ON CONFLICT(provider) DO UPDATE SET
        watermark=COALESCE(excluded.watermark,native_sync_state.watermark),
        last_success=COALESCE(excluded.last_success,native_sync_state.last_success),
        last_attempt=excluded.last_attempt,state=excluded.state,message=excluded.message""",
        (provider,watermark,success,at,state,message))


def execute(argv, timeout):
    try:
        subprocess.run(argv, stdin=subprocess.DEVNULL, timeout=timeout, check=True)
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"采集器返回退出码 {exc.returncode}") from None
    except subprocess.TimeoutExpired:
        raise ValueError("采集器超时，重试时从成功水位继续") from None


def sync_jackyun(db, cfg, now, run, dbpath, replay, provider="jackyun"):
    initial = stamp(cfg.get("initial_start"))
    window = timedelta(hours=integer(cfg,"window_hours",6,1,24))
    overlap = timedelta(minutes=integer(cfg,"overlap_minutes",5,0,30))
    cap = integer(cfg,"max_windows",4,1,24)
    timeout = integer(cfg,"timeout_seconds",600,30,3600)
    cmd = [sys.executable, str(BASE/("jackyun_sync.py" if provider == "jackyun" else "supplier_sync.py")), "--db", str(dbpath),
           "--mapping", filename(cfg,"mapping"), "--apply"]
    if "cli" in cfg:
        cmd += ["--cli", filename(cfg,"cli")]
    if replay:
        lower,upper = (stamp(x) for x in replay)
        if upper < lower or upper > now or upper-lower > window:
            raise ValueError("补采窗口须不晚于当前，且不超过 window_hours")
        run(cmd+["--start",lower.strftime(FMT),"--end",upper.strftime(FMT)], timeout)
        return "已补采指定窗口，常规水位保持原值"
    saved = read_watermark(db,provider)
    cursor = stamp(saved) if saved else initial
    if cursor>now or initial>cursor:
        raise ValueError("起点或保存的同步水位与当前时间不一致")
    for _ in range(cap):
        if cursor>=now:
            break
        lower = max(initial,cursor-overlap)
        upper = min(lower+window,now)
        run(cmd+["--start",lower.strftime(FMT),"--end",upper.strftime(FMT)], timeout)
        cursor = upper
        mark(db,provider,"success",now,"业务单据窗口已提交",cursor.strftime(FMT))
    if cursor<now:
        return "已到本轮窗口上限，下次从 %s 继续" % cursor.strftime(FMT)
    return "已处理到 %s" % cursor.strftime(FMT)


def sync_spend(db, cfg, now, run, provider="spend", dbpath=None):
    cutoff = now.date()-DAY
    lookback = integer(cfg,"revision_days",0,0,14)
    cap = integer(cfg,"max_days",7,1,31)
    timeout = integer(cfg,"timeout_seconds",600,30,3600)
    try:
        first = date.fromisoformat(cfg["initial_date"]) if "initial_date" in cfg else None
    except (TypeError,ValueError):
        raise ValueError("initial_date 须为 YYYY-MM-DD") from None
    if first and first>cutoff:
        raise ValueError("首次日消耗起点不能晚于昨日")
    previous = read_watermark(db,provider)
    previous = date.fromisoformat(previous) if previous else None
    if previous and previous>cutoff:
        raise ValueError("已存消耗日期晚于本次截止日")
    if previous is None:
        cursor = first or cutoff - lookback * DAY
    elif previous < cutoff:
        cursor = previous+DAY
    else:
        cursor = cutoff
    # Backlog is drained chronologically. Once caught up, revisit a bounded revision interval.
    if previous and cursor >= cutoff-lookback*DAY:
        cursor = max(first or date.min,cutoff-lookback*DAY)
    current = previous
    # Allow all selected revision days and at least one new day to complete.
    if cap < lookback+1:
        raise ValueError("max_days 须大于 revision_days")
    for _ in range(cap):
        if cursor>cutoff:
            break
        if provider == "qianchuan_spend":
            args = [str(BASE/"advertiser_sync.py"), "--config", filename(cfg,"config"),
                    "--db", str(dbpath), "--kind", "spend"]
        else:
            args = [str(BASE/"oceanengine_sync.py")]
        run([sys.executable,*args,"--day",cursor.isoformat(),"--apply"],timeout)
        current=max(cursor,current) if current else cursor
        mark(db,provider,"success",now,"账户日消耗已提交",current.isoformat())
        cursor += DAY
    if cursor<=cutoff:
        return "已到本轮日期上限，下次从 %s 继续" % cursor.isoformat()
    return "已核至 %s" % cutoff.isoformat()


def sync_wallet(cfg,run):
    args = [sys.executable,str(BASE/"wallet_sync.py"),"--config",filename(cfg,"config"),
            "--feed",filename(cfg,"feed")]
    run(args,integer(cfg,"timeout_seconds",120,30,3600))
    return "本次实时余额快照已交给交换目录，导入结果见数据与任务"


def cycle(config, dbpath, now, run=execute, only=None, replay=None):
    if not isinstance(config,dict) or config.get("enabled") is not True:
        raise ValueError("配置未显式启用正式采集")
    if os.environ.get("ERP_DEMO","0") != "0":
        raise ValueError("演示模式不能执行正式采集")
    selected = config.get("providers")
    if not isinstance(selected,dict) or not selected or any(p not in PROVIDERS or not isinstance(c,dict) for p,c in selected.items()):
        raise ValueError("providers 须显式选择：" + "、".join(PROVIDERS))
    if only and only not in selected:
        raise ValueError("该采集器未在正式配置中启用")
    if replay and only not in ("jackyun", "supplier"):
        raise ValueError("指定历史重放窗口须同时选择 --only jackyun 或 supplier")
    if not dbpath.is_absolute() or not dbpath.is_file():
        raise ValueError("请提供已初始化的正式数据库绝对路径")
    now = now.astimezone(SHANGHAI).replace(microsecond=0)
    result = {}
    with contextlib.closing(sqlite3.connect(dbpath.as_uri()+"?mode=rw",uri=True,
                                           timeout=15,isolation_level=None)) as db:
        row = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
        if not row or row[0]!="production":
            raise ValueError("当前数据库未标记为正式环境")
        db.execute(SCHEMA)
        for provider in PROVIDERS:
            if provider not in selected or (only and only!=provider):
                continue
            with open(str(dbpath)+".sync-"+provider+".lock","a") as lock:
                try:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    result[provider]=("busy","此采集器已有任务运行")
                    continue
                try:
                    cfg = selected[provider]
                    if provider in ("jackyun","supplier"):
                        msg=sync_jackyun(db,cfg,now,run,dbpath,replay,provider)
                    elif provider in ("spend","qianchuan_spend"):
                        msg=sync_spend(db,cfg,now,run,provider,dbpath)
                    elif provider=="wallet":
                        msg=sync_wallet(cfg,run)
                    else:
                        if provider == "stock":
                            args=[str(BASE/"stock_sync.py")]
                            if "cli" in cfg:
                                args.extend(["--cli",filename(cfg,"cli")])
                        else:
                            args=[str(BASE/"advertiser_sync.py"),"--kind","balance"]
                        run([sys.executable,*args,"--config",filename(cfg,"config"),
                             "--db",str(dbpath),"--apply"],integer(cfg,"timeout_seconds",600,30,3600))
                        msg="已提交本次快照"
                    mark(db,provider,"success",now,msg)
                    result[provider]=("success",msg)
                except (ValueError,OSError,sqlite3.Error) as exc:
                    msg=str(exc)
                    mark(db,provider,"failed",now,msg)
                    result[provider]=("failed",msg)
    return result


def main():
    parser=argparse.ArgumentParser(description="按显式启用的供应端读取原始数据")
    parser.add_argument("--config",required=True)
    parser.add_argument("--only",choices=PROVIDERS)
    parser.add_argument("--replay",nargs=2,metavar=("起始","截止"),help="仅吉客云的手工补采，北京时间")
    args=parser.parse_args()
    try:
        raw = os.environ.get("ERP_DB")
        if not raw:
            raise ValueError("须显式提供 ERP_DB")
        cfg=json.loads(Path(args.config).read_text(encoding="utf8"))
        results=cycle(cfg,Path(raw),datetime.now(SHANGHAI),only=args.only,replay=args.replay)
        for name,(state,message) in results.items():
            print(name,state,message,flush=True)
        return int(any(state!="success" for state,_ in results.values()))
    except (ValueError,OSError,sqlite3.Error) as exc:
        print(str(exc),file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
