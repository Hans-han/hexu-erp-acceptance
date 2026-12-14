"""巨量千川日消耗离线核对与接入自查服务（只读，不落盘，不访问外部网络）。"""

import csv
from datetime import timedelta
import io
import re
from typing import Any, Dict, FrozenSet, List, Optional, Tuple
from urllib.parse import parse_qs

import ads
import readiness
import reconciliation

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10000
MAX_EXPANDED = 10000
MAX_RANGE_DAYS = 31
MAX_SAFE_INT = 9007199254740991
MAX_YUAN_DIGITS = 15
CSV_HEADER = ["日期", "账户ID", "消耗(元)"]
_AMOUNT_RE = re.compile(r"[0-9]+(?:\.([0-9]{1,2}))?")
_READINESS_KEYS = (
    "enterprise_verified",
    "app_approved",
    "read_scope",
    "account_authorized",
    "token_valid",
    "report_reconciled",
)
_READINESS_ALLOWED = frozenset(_READINESS_KEYS) | frozenset({"business_code"})
_META_ALLOWED = frozenset({"sample"})
_SAMPLE_ALLOWED = frozenset({"sample", "client", "start", "end"})
_CODE_RE = re.compile(r"[0-9]{1,9}")


def parse_strict_query(qs: str, allowed: FrozenSet[str]) -> Dict[str, str]:
    parsed = parse_qs(qs, keep_blank_values=True, max_num_fields=80)
    out: Dict[str, str] = {}
    for k, vals in parsed.items():
        if k not in allowed:
            raise ValueError("包含未知查询参数")
        if len(vals) > 1:
            raise ValueError("查询参数不能重复")
        out[k] = vals[0]
    return out


def _validate_range(start_raw: Any, end_raw: Any) -> Tuple[Any, Any]:
    start_day = ads.asday(start_raw)
    end_day = ads.asday(end_raw)
    if start_day > end_day:
        raise ValueError("结束日期不能早于开始日期")
    if (end_day - start_day).days + 1 > MAX_RANGE_DAYS:
        raise ValueError("核对日期范围最多 31 天")
    if end_day > ads.today():
        raise ValueError("核对日期不能晚于今天")
    return start_day, end_day


def _check_safe_int(value: int) -> int:
    if abs(value) > MAX_SAFE_INT:
        raise ValueError("汇总金额超出安全整数范围")
    return value


def _format_cents(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _parse_csv(
    csv_text: str,
    start_day: Any,
    end_day: Any,
    account_map: Dict[str, str],
) -> Tuple[Dict[Tuple[str, str], int], List[int]]:
    if len(csv_text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("CSV 文件超过 2 MiB 限制")
    if csv_text.startswith("\ufeff"):
        csv_text = csv_text[1:]
    if not csv_text.strip():
        raise ValueError("CSV 文件为空")

    reader = csv.reader(io.StringIO(csv_text, newline=""), strict=True)
    cur_line = 1
    try:
        header = next(reader, None)
    except csv.Error:
        raise ValueError(f"第 {cur_line} 行 CSV 格式错误，请检查引号或字段长度") from None
    if header is None or len(header) != 3 or header != CSV_HEADER:
        raise ValueError("第 1 行表头格式错误，须为：日期,账户ID,消耗(元)")

    platform_map: Dict[Tuple[str, str], int] = {}
    duplicate_lines: List[int] = []
    data_rows = 0

    it = enumerate(reader, start=2)
    while True:
        cur_line += 1
        try:
            line_no, row = next(it)
        except StopIteration:
            break
        except csv.Error:
            raise ValueError(f"第 {cur_line} 行 CSV 格式错误，请检查引号或字段长度") from None

        data_rows += 1
        if data_rows > MAX_ROWS:
            raise ValueError("CSV 数据超过 10000 行限制")
        if len(row) != 3:
            raise ValueError(f"第 {line_no} 行列数错误，须严格为 3 列")

        raw_day = row[0].strip()
        raw_acc = row[1]
        raw_amt = row[2].strip()

        try:
            row_day = ads.asday(raw_day)
        except ValueError:
            raise ValueError(f"第 {line_no} 行日期格式无效，须为 YYYY-MM-DD") from None

        if row_day < start_day or row_day > end_day:
            raise ValueError(f"第 {line_no} 行日期超出所选核对区间")

        if not raw_acc.strip():
            raise ValueError(f"第 {line_no} 行账户ID不能为空")

        day_str = row_day.isoformat()
        if raw_acc not in account_map or day_str < account_map[raw_acc]:
            raise ValueError(f"第 {line_no} 行账户无效、未启用或不属于当前核对范围")

        match = _AMOUNT_RE.fullmatch(raw_amt)
        if not match:
            raise ValueError(f"第 {line_no} 行消耗金额格式无效，仅支持非负十进制且最多2位小数")

        yuan_str, _, dec_str = raw_amt.partition(".")
        if len(yuan_str) > MAX_YUAN_DIGITS:
            raise ValueError(f"第 {line_no} 行消耗金额超出系统上限")
        amount_cents = int(yuan_str) * 100 + int(dec_str.ljust(2, "0"))
        if amount_cents > ads.MAX_CENTS:
            raise ValueError(f"第 {line_no} 行消耗金额超出系统上限")

        key = (day_str, raw_acc)
        if key in platform_map:
            if platform_map[key] != amount_cents:
                raise ValueError(f"第 {line_no} 行存在重复日期与账户且金额冲突")
            duplicate_lines.append(line_no)
        else:
            platform_map[key] = amount_cents

    if data_rows == 0:
        raise ValueError("CSV 无有效数据行")

    return platform_map, duplicate_lines


def meta(db: Any, demo: bool = False) -> Dict[str, Any]:
    clients = [
        r[0]
        for r in db.execute(
            "SELECT DISTINCT client FROM ad_accounts WHERE product='巨量千川' ORDER BY client"
        )
    ]
    today_str = ads.today().isoformat()
    latest = db.execute(
        """SELECT MAX(s.date) FROM ad_spend s
           JOIN ad_accounts a ON a.account_id=s.account_id
           WHERE a.product='巨量千川' AND s.date<=?""",
        (today_str,),
    ).fetchone()[0]
    return {
        "clients": clients,
        "default_date": latest or today_str,
        "today": today_str,
        "demo": bool(demo),
    }


def check(db: Any, data: Any) -> Dict[str, Any]:
    if type(data) is not dict:
        raise ValueError("请求体须为 JSON 对象")
    keys = set(data.keys())
    if keys != {"client", "start", "end", "csv"}:
        raise ValueError("请求体仅允许包含 client、start、end、csv 四个字段")
    for field in ("client", "start", "end", "csv"):
        if type(data[field]) is not str:
            raise ValueError("请求字段须为字符串")

    client = data["client"].strip()
    if not client or len(client) > 160:
        raise ValueError("请核对客户名称")

    start_day, end_day = _validate_range(data["start"], data["end"])
    if not db.execute("SELECT 1 FROM ad_clients WHERE client=?", (client,)).fetchone():
        raise ValueError("请核对客户名称")

    accounts = db.execute(
        """SELECT account_id, start_date FROM ad_accounts
           WHERE client=? AND product='巨量千川' AND start_date<=?
           ORDER BY account_id""",
        (client, end_day.isoformat()),
    ).fetchall()
    if not accounts:
        raise ValueError("该客户在所选期间无已启用的巨量千川账户")

    account_map = {r["account_id"]: r["start_date"] for r in accounts}
    expected_pairs: List[Tuple[str, str]] = []
    days_count = (end_day - start_day).days + 1
    for i in range(days_count):
        day_str = (start_day + timedelta(days=i)).isoformat()
        for acc_id, acc_start in accounts:
            if acc_start <= day_str:
                expected_pairs.append((day_str, acc_id))
                if len(expected_pairs) > MAX_EXPANDED:
                    raise ValueError("核对范围展开超过 10000 条限制，请缩小日期范围")

    if not expected_pairs:
        raise ValueError("该客户在所选期间无有效账户日期")

    platform_map, duplicate_lines = _parse_csv(data["csv"], start_day, end_day, account_map)

    erp_map: Dict[Tuple[str, str], int] = {
        (r["date"], r["account_id"]): r["spend"]
        for r in db.execute(
            """SELECT s.date, s.account_id, s.spend
               FROM ad_spend s
               JOIN ad_accounts a ON a.account_id=s.account_id
               WHERE a.client=? AND a.product='巨量千川' AND a.start_date<=?
                 AND s.date BETWEEN ? AND ? AND s.date>=a.start_date""",
            (client, end_day.isoformat(), start_day.isoformat(), end_day.isoformat()),
        )
    }

    after_day = (start_day - ads.DAY).isoformat()
    pending_keys = set()
    for pr in reconciliation.pending_review(db, end_day.isoformat(), after_day):
        if pr.get("customer") == client:
            acc_id = pr.get("advertiser_id")
            day_str = pr.get("day")
            if acc_id in account_map and day_str >= account_map[acc_id]:
                pending_keys.add((day_str, acc_id))

    rows: List[Dict[str, Any]] = []
    matched_count = 0
    diff_count = 0
    missing_platform_count = 0
    missing_erp_count = 0
    missing_both_count = 0
    pending_review_count = 0
    platform_reported_count = 0
    erp_reported_count = 0
    platform_total_acc = 0
    erp_total_acc = 0
    comparable_platform_acc = 0
    comparable_erp_acc = 0
    net_diff_acc = 0
    abs_diff_acc = 0

    for day_str, acc_id in expected_pairs:
        p = platform_map.get((day_str, acc_id))
        e = erp_map.get((day_str, acc_id))
        is_pending = (day_str, acc_id) in pending_keys
        if is_pending:
            pending_review_count += 1
        if p is not None:
            platform_reported_count += 1
            platform_total_acc = _check_safe_int(platform_total_acc + p)
        if e is not None:
            erp_reported_count += 1
            erp_total_acc = _check_safe_int(erp_total_acc + e)

        if p is not None and e is not None:
            diff_cents: Optional[int] = p - e
            comparable_platform_acc = _check_safe_int(comparable_platform_acc + p)
            comparable_erp_acc = _check_safe_int(comparable_erp_acc + e)
            net_diff_acc = _check_safe_int(net_diff_acc + diff_cents)
            abs_diff_acc = _check_safe_int(abs_diff_acc + abs(diff_cents))
            if diff_cents == 0:
                status = "matched"
                matched_count += 1
            else:
                status = "diff"
                diff_count += 1
        elif p is None and e is not None:
            diff_cents = None
            status = "missing_platform"
            missing_platform_count += 1
        elif p is not None and e is None:
            diff_cents = None
            status = "missing_erp"
            missing_erp_count += 1
        else:
            diff_cents = None
            status = "missing_both"
            missing_both_count += 1

        rows.append(
            {
                "date": day_str,
                "account_id": acc_id,
                "platform_cents": p,
                "erp_cents": e,
                "diff_cents": diff_cents,
                "status": status,
                "pending_review": is_pending,
            }
        )

    comparable_count = matched_count + diff_count
    anomaly_count = sum(1 for r in rows if r["status"] != "matched" or r["pending_review"])
    platform_total_cents: Optional[int] = platform_total_acc if platform_reported_count > 0 else None
    erp_total_cents: Optional[int] = erp_total_acc if erp_reported_count > 0 else None
    comparable_platform_cents: Optional[int] = comparable_platform_acc if comparable_count > 0 else None
    comparable_erp_cents: Optional[int] = comparable_erp_acc if comparable_count > 0 else None
    net_diff_cents: Optional[int] = net_diff_acc if comparable_count > 0 else None
    abs_diff_cents: Optional[int] = abs_diff_acc if comparable_count > 0 else None
    all_matched = (
        len(rows) > 0
        and anomaly_count == 0
        and comparable_count > 0
        and abs_diff_cents == 0
        and pending_review_count == 0
    )

    warnings: List[str] = []
    if duplicate_lines:
        preview_lines = ", ".join(str(n) for n in duplicate_lines[:20])
        suffix = " 等" if len(duplicate_lines) > 20 else ""
        warnings.append(f"已自动去重 {len(duplicate_lines)} 行重复且金额一致的记录（行号：{preview_lines}{suffix}）。")

    return {
        "client": client,
        "start": start_day.isoformat(),
        "end": end_day.isoformat(),
        "rows": rows,
        "summary": {
            "total_rows": len(rows),
            "matched_count": matched_count,
            "diff_count": diff_count,
            "missing_platform_count": missing_platform_count,
            "missing_erp_count": missing_erp_count,
            "missing_both_count": missing_both_count,
            "comparable_count": comparable_count,
            "anomaly_count": anomaly_count,
            "pending_review_count": pending_review_count,
            "platform_total_cents": platform_total_cents,
            "erp_total_cents": erp_total_cents,
            "comparable_platform_cents": comparable_platform_cents,
            "comparable_erp_cents": comparable_erp_cents,
            "net_diff_cents": net_diff_cents,
            "abs_diff_cents": abs_diff_cents,
            "all_matched": all_matched,
        },
        "duplicate_lines": duplicate_lines,
        "warnings": warnings,
    }


def sample(db: Any, query: Dict[str, str]) -> Dict[str, Any]:
    info = meta(db, demo=True)
    clients = info["clients"]
    client = (query.get("client") or "").strip()
    if not client:
        row = db.execute(
            """SELECT a.client FROM ad_spend s
               JOIN ad_accounts a ON a.account_id=s.account_id
               WHERE a.product='巨量千川' AND s.date<=?
               ORDER BY s.date DESC, a.client LIMIT 1""",
            (info["today"],),
        ).fetchone()
        client = row[0] if row else (clients[0] if clients else "")
    if not client:
        raise ValueError("演示账本暂无巨量千川账户数据")

    start_raw = (query.get("start") or "").strip()
    end_raw = (query.get("end") or "").strip()
    if not start_raw and not end_raw:
        latest_client = db.execute(
            """SELECT MAX(s.date) FROM ad_spend s
               JOIN ad_accounts a ON a.account_id=s.account_id
               WHERE a.product='巨量千川' AND a.client=? AND s.date<=?""",
            (client, info["today"]),
        ).fetchone()[0]
        target_day = latest_client or info["default_date"]
        start_raw = end_raw = target_day
    elif start_raw and not end_raw:
        end_raw = start_raw
    elif end_raw and not start_raw:
        start_raw = end_raw

    start_day, end_day = _validate_range(start_raw, end_raw)
    accounts = db.execute(
        """SELECT account_id, start_date FROM ad_accounts
           WHERE client=? AND product='巨量千川' AND start_date<=?
           ORDER BY account_id""",
        (client, end_day.isoformat()),
    ).fetchall()
    if not accounts:
        raise ValueError("该客户在所选期间无已启用的巨量千川账户")

    account_ids = [r["account_id"] for r in accounts]
    erp_rows = db.execute(
        """SELECT s.date, s.account_id, s.spend
           FROM ad_spend s
           JOIN ad_accounts a ON a.account_id=s.account_id
           WHERE a.client=? AND a.product='巨量千川' AND a.start_date<=?
             AND s.date BETWEEN ? AND ? AND s.date>=a.start_date
           ORDER BY s.date, s.account_id""",
        (client, end_day.isoformat(), start_day.isoformat(), end_day.isoformat()),
    ).fetchall()
    erp_map = {(r["date"], r["account_id"]): r["spend"] for r in erp_rows}

    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    data_written = 0
    first_acc = account_ids[0]
    second_acc = account_ids[1] if len(account_ids) > 1 else None
    end_str = end_day.isoformat()
    start_str = start_day.isoformat()

    days_count = (end_day - start_day).days + 1
    for i in range(days_count):
        day_str = (start_day + timedelta(days=i)).isoformat()
        for acc_id, acc_start in accounts:
            if acc_start > day_str:
                continue
            spend = erp_map.get((day_str, acc_id))
            if spend is None:
                if day_str == end_str and acc_id == first_acc:
                    writer.writerow([day_str, acc_id, "100.00"])
                    data_written += 1
                continue
            if start_str < end_str and day_str == start_str and acc_id == first_acc:
                # 故意省略首日首户模拟平台漏报
                continue
            if day_str == end_str and acc_id == first_acc:
                simulated = spend + 1234
            elif day_str == end_str and second_acc and acc_id == second_acc:
                simulated = spend - 500 if spend >= 500 else spend + 500
            else:
                simulated = spend
            writer.writerow([day_str, acc_id, _format_cents(simulated)])
            data_written += 1

    if data_written == 0:
        writer.writerow([end_str, first_acc, "100.00"])

    csv_text = buf.getvalue().rstrip("\n")
    result = check(
        db,
        {
            "client": client,
            "start": start_day.isoformat(),
            "end": end_day.isoformat(),
            "csv": csv_text,
        },
    )
    result.update(
        {
            "sample": True,
            "demo": True,
            "clients": clients,
            "default_date": info["default_date"],
            "today": info["today"],
            "sample_csv": csv_text,
        }
    )
    return result


def check_readiness(query: Dict[str, str]) -> Dict[str, Any]:
    unknown = set(query.keys()) - _READINESS_ALLOWED
    if unknown:
        raise ValueError("包含未知查询参数")

    facts: Dict[str, Any] = {}
    for key in _READINESS_KEYS:
        raw = query.get(key, "")
        if raw == "":
            facts[key] = None
        elif raw == "1":
            facts[key] = True
        elif raw == "0":
            facts[key] = False
        else:
            raise ValueError("自查状态参数仅支持 1、0 或留空")

    code_raw = query.get("business_code", "")
    if code_raw == "":
        facts["business_code"] = None
    elif _CODE_RE.fullmatch(code_raw):
        facts["business_code"] = int(code_raw)
    else:
        raise ValueError("业务码须为空或 1 至 9 位十进制数字")

    assessment = readiness.assess(facts)
    return {
        "status": assessment["status"],
        "step": assessment["step"],
        "message": assessment["message"],
        "self_reported": True,
        "disclaimer": "以下结果仅基于您手动选择的自查条件，不代表平台实时状态；本工具不会访问平台接口，也不会索取密钥或访问凭证。",
        "facts": facts,
    }
