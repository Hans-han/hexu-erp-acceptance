"""Checked agent material evidence. Acquisition is separate from HTTP and ledger writes."""
import argparse
import fcntl
import hmac
import json
import os
import re
import stat
import sys
import tempfile
import threading

import ads
import rebate_source

SNAPSHOT_VERSION = 1
MAX_RAW_BYTES = rebate_source.LIMIT
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
MAX_SNAPSHOT_ROWS = 300_000
MAX_MATCHED_ROWS = 30_000
NO_DATA_MSG = ("现有千川日报缺少优质和首发素材消耗。请提供含账户、日期、素材、消耗及两类认定标签的官方返点明细。"
               "未取得独立只读授权前，不自动下载。")

PRODUCT_NAME = "巨量千川"

TASK_RE = re.compile(r"[A-Za-z0-9_-]{1,160}")
MATERIAL_RE = re.compile(r"[0-9]{1,40}")
HEX64_RE = re.compile(r"[0-9a-fA-F]{64}")

ROW_KEYS = frozenset({"account_id", "material_id", "day", "cost_cents", "quality", "first"})
BODY_KEYS = ("version", "agent", "reference", "cfg_hash", "tasks", "rows")
SNAPSHOT_KEYS = frozenset(BODY_KEYS + ("integrity",))


def _validate_task(task):
    if not isinstance(task, str) or not TASK_RE.fullmatch(task):
        raise ValueError("任务编号格式无效")
    return task


def _validate_reference(reference):
    if not isinstance(reference, str):
        raise ValueError("政策依据必须为非空文本")
    ref = reference.strip()
    if not ref or not ref.isprintable() or len(ref) > 240 or re.search("前测|画风|diagnosis",ref,re.I):
        raise ValueError("政策依据无效或包含禁用词")
    return ref


def read_regular(path, limit):
    fd = os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("文件类型或大小不支持")
        raw = f.read(limit + 1)
        if len(raw) != info.st_size:
            raise ValueError("读取期间文件已变化")
        return raw


def _group(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SNAPSHOT_ROWS:
        raise ValueError("素材快照行数无效")
    by_day = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != ROW_KEYS:
            raise ValueError("素材明细字段无效")
        account, day, mid = row["account_id"], row["day"], row["material_id"]
        if not all(isinstance(x,str) and MATERIAL_RE.fullmatch(x) for x in (account,mid)):
            raise ValueError("素材或账户编号无效")
        ads.asday(day)
        ads.cents(row["cost_cents"])
        if not all(type(row[key]) is bool for key in ("quality","first")):
            raise ValueError("素材认定标签不明")
        materials = by_day.setdefault((account,day), {})
        if mid in materials:
            raise ValueError("同一账户日素材重复")
        materials[mid] = row
    return by_day


def _load_snapshot(path):
    data = json.loads(read_regular(path, MAX_SNAPSHOT_BYTES).decode("utf-8"))
    if not isinstance(data, dict) or set(data.keys()) != SNAPSHOT_KEYS:
        raise ValueError("素材快照结构无效")
    if type(data["version"]) is not int or data["version"] != SNAPSHOT_VERSION:
        raise ValueError("素材快照版本不兼容")
    if not isinstance(data["agent"], str) or not re.fullmatch("[1-9][0-9]{0,29}", data["agent"]):
        raise ValueError("素材快照代理商标识无效")
    _validate_reference(data["reference"])
    if not isinstance(data["cfg_hash"], str) or not HEX64_RE.fullmatch(data["cfg_hash"]):
        raise ValueError("素材快照映射哈希无效")
    tasks = data["tasks"]
    if not isinstance(tasks, dict) or not tasks:
        raise ValueError("素材快照任务索引无效")
    for task_id, info in tasks.items():
        _validate_task(task_id)
        if not isinstance(info, dict) or set(info) != {"sha256","day"}:
            raise ValueError("素材快照任务信息无效")
        if info["day"] is not None:
            ads.asday(info["day"])
        digest = info["sha256"]
        if not isinstance(digest, str) or not HEX64_RE.fullmatch(digest):
            raise ValueError("素材快照任务摘要无效")
    integrity = data["integrity"]
    if not isinstance(integrity, str) or not HEX64_RE.fullmatch(integrity):
        raise ValueError("素材快照完整性摘要格式无效")
    expected = rebate_source._hash(rebate_source._json({k: data[k] for k in BODY_KEYS}))
    if not hmac.compare_digest(integrity.lower(), expected.lower()):
        raise ValueError("素材快照完整性校验失败")
    return data


def _target_path():
    target = os.environ.get("ERP_MATERIAL_FILE", "").strip()
    if not os.path.isabs(target):
        raise ValueError("未配置素材快照目标路径")
    return target


def _check_policy(snapshot, agent, ref, cfg_hash):
    if snapshot["agent"] != agent or snapshot["reference"] != ref or snapshot["cfg_hash"] != cfg_hash:
        raise ValueError("拒绝混用不同代理商、政策依据或映射配置")


def acquire(task, reference, *, day=None):
    """Download only a confirmed task. Never make HTTP calls during a query."""
    task_id = _validate_task(task)
    ref = _validate_reference(reference)
    target = _target_path()
    agent, cfg = rebate_source._config()
    if os.path.lexists(target):
        snapshot = _load_snapshot(target)
        _check_policy(snapshot, agent, ref, rebate_source._hash(rebate_source._json(cfg)))
        if task_id in snapshot["tasks"]:
            if day is not None and snapshot["tasks"][task_id]["day"] != day:
                raise ValueError("同一任务不能混用不同日报日期")
            return dict(skipped=True, added=0, total=len(snapshot["rows"]))
    return publish(rebate_source._download(agent, task_id), task_id, ref, day=day)


def publish(raw, task, reference, *, day=None):
    task_id = _validate_task(task)
    ref = _validate_reference(reference)
    if isinstance(raw, bytearray):
        raw = bytes(raw)
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_RAW_BYTES:
        raise ValueError("原件数据无效或超过4MiB上限")
    target = _target_path()
    agent, cfg = rebate_source._config()
    cfg_hash = rebate_source._hash(rebate_source._json(cfg))
    raw_hash = rebate_source._hash(raw)
    parsed_rows, _ = rebate_source.parse(raw, cfg)
    incoming = _group(parsed_rows)
    if day is not None and any(d != day for _,d in incoming):
        raise ValueError("素材日期与日报任务不符")
    parent = os.path.dirname(os.path.abspath(target))
    os.makedirs(parent, mode=0o750, exist_ok=True)
    lock_fd = os.open(f"{target}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        if os.path.lexists(target):
            existing = _load_snapshot(target)
            _check_policy(existing, agent, ref, cfg_hash)
            if task_id in existing["tasks"]:
                if hmac.compare_digest(existing["tasks"][task_id]["sha256"].lower(), raw_hash.lower()):
                    return {"skipped": True, "added": 0, "total": len(existing["rows"])}
                raise ValueError("重复任务原件摘要不一致")
            tasks = dict(existing["tasks"])
            existing_rows = existing["rows"]
        else:
            tasks = {}
            existing_rows = []
        by_day = _group(existing_rows) if existing_rows else {}
        merged_rows = list(existing_rows)
        for key, materials in incoming.items():
            if key in by_day:
                if by_day[key] != materials:
                    raise ValueError("同一账户日已有不同的素材明细，请核对原件后另建快照")
            else:
                merged_rows.extend(materials.values())
        added = len(merged_rows) - len(existing_rows)
        if len(merged_rows) > MAX_SNAPSHOT_ROWS:
            raise ValueError("合并后素材总行数超过上限")
        dates = {d for _,d in incoming}
        tasks[task_id] = dict(sha256=raw_hash, day=next(iter(dates)) if len(dates)==1 else None)
        body = {
            "version": SNAPSHOT_VERSION,
            "agent": agent,
            "reference": ref,
            "cfg_hash": cfg_hash,
            "tasks": tasks,
            "rows": merged_rows,
        }
        snapshot = dict(body, integrity=rebate_source._hash(rebate_source._json(body)))
        payload = rebate_source._json(snapshot).encode("utf-8")
        if len(payload) > MAX_SNAPSHOT_BYTES:
            raise ValueError("快照文件大小超过64MiB上限")
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=parent, prefix=".material_", suffix=".tmp", delete=False
            ) as tmp:
                tmp_path = tmp.name
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.chmod(tmp_path, 0o640)
            os.replace(tmp_path, target)
            tmp_path = None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
        return {"skipped": False, "added": added, "total": len(merged_rows)}
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


# One validated file per worker. Retain compact account-day batches, not
# hundreds of thousands of Python row objects or any customer's query result.
_index_lock = threading.Lock()
_index = None


def _verified_index(path):
    global _index
    def stamp():
        meta = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= MAX_SNAPSHOT_BYTES:
            raise ValueError("素材快照不是有效文件")
        return (path, meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns)

    with _index_lock:
        key = stamp()
        if _index and _index[0] == key:
            return _index[1:]
        _index = None
        snapshot = _load_snapshot(path)
        groups = _group(snapshot["rows"])
        del snapshot["rows"]
        packed = {}
        for pair, rows in groups.items():
            # Store only the varying columns. The IDs are strings, cents and
            # flags keep their original JSON types. Unpack only requested days.
            values = [(mid, r["cost_cents"], r["quality"], r["first"]) for mid, r in rows.items()]
            packed[pair] = (len(values), sum(v[1] for v in values),
                            json.dumps(values, separators=(",", ":")).encode("ascii"))
        if stamp() != key:
            raise ValueError("素材快照已更新，请重试")
        if len(packed) <= 50000 and sum(len(b) for _, _, b in packed.values()) <= 24 * 1024 * 1024:
            _index = (key, snapshot["agent"], packed)
        return snapshot["agent"], packed


def resolve(db, base):
    """Require an explicit file row even for each zero-spend account day."""
    path = os.environ.get("ERP_MATERIAL_FILE", "").strip()
    if not path:
        return None, NO_DATA_MSG
    if base.get("product") != PRODUCT_NAME:
        return None, "当前素材来源仅支持巨量千川"
    try:
        agent, grouped = _verified_index(_target_path())
        if agent != os.getenv("ERP_REBATE_AGENT_ID"):
            return None, "请核实素材与千川报表的代理商归属"
    except FileNotFoundError:
        return None, "还未收到正式优质和首发素材明细，请检查采集进度"
    except (OSError, ValueError, RecursionError, TypeError, OverflowError):
        return None, "素材明细读取或完整性校验失败，请核对快照"
    # One query over the already scoped, ephemeral agent report. Never reuse
    # a result by company name alone or let offsetting errors mask a gap.
    records = db.execute("""
        SELECT a.account_id, MAX(a.start_date,:start), s.date, s.spend
        FROM ad_accounts a LEFT JOIN ad_spend s ON s.account_id=a.account_id
            AND s.date BETWEEN MAX(a.start_date,:start) AND :end
        WHERE a.client=:client AND a.product=:product AND a.start_date<=:end
          AND (:account_id='' OR a.account_id=:account_id)
        ORDER BY a.account_id,s.date""", base)
    amounts = {}
    expected = {}
    end = ads.asday(base["end"])
    for aid, first, day, amount in records:
        if not day or type(amount) is not int or amount < 0:
            return None, "激励期内有账户缺少消耗记录，请先补齐千川日报"
        if (aid,day) in amounts:
            return None, "千川日报中有同一账户同一天的重复记录"
        amounts[aid,day] = amount
        expected[aid] = (end - ads.asday(first)).days + 1
    if not amounts or sum(expected.values()) != len(amounts):
        return None, "所选范围未完整覆盖激励期每个账户日的消耗"
    matched = []
    for (aid,day), amount in amounts.items():
        rows = grouped.get((aid,day))
        if not rows:
            return None, f"{day} 账户尾号 {aid[-4:]} 缺少优质和首发素材明细"
        count, total, encoded = rows
        if total != amount:
            return None, f"{day} 账户尾号 {aid[-4:]} 素材消耗合计与千川全域日耗不符"
        if len(matched) + count > MAX_MATCHED_ROWS:
            return None, "所选素材超过 30000 行，请缩小日期或账户范围"
        matched.extend(dict(account_id=aid, day=day, material_id=mid, cost_cents=cost, quality=q, first=f)
                       for mid, cost, q, f in json.loads(encoded))
    return matched, f"巨量千川官方返点明细已核对 {len(amounts)} 个账户日、{len(matched)} 条素材消耗"


def _build_parser():
    parser = argparse.ArgumentParser(description="发布巨量千川官方素材明细快照")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", help="本地任务结果文件")
    src.add_argument("--download", action="store_true", help="从官网只读下载任务结果")
    parser.add_argument("--task", required=True, help="官方任务编号")
    parser.add_argument("--reference", required=True, help="政策依据")
    parser.add_argument("--confirmed", action="store_true", help="确认执行正式发布")
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    if not args.confirmed:
        print("必须传入 --confirmed 确认正式发布", file=sys.stderr)
        return 1
    try:
        task_id = _validate_task(args.task)
        ref = _validate_reference(args.reference)
        _target_path()
        if args.download:
            result = acquire(task_id, ref)
        else:
            raw = read_regular(args.file, MAX_RAW_BYTES)
            result = publish(raw, task_id, ref)
    except OSError:
        print("发布失败：文件读写错误", file=sys.stderr)
        return 1
    except Exception:
        print("发布失败：请检查参数或环境配置", file=sys.stderr)
        return 1
    if result["skipped"]:
        print("任务已存在且摘要一致，已跳过")
    else:
        print(f"发布成功：新增 {result['added']} 行，总计 {result['total']} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
