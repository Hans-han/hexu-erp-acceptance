"""Qianchuan daily data collector (pure fetch_day + hardened CLI)."""
import argparse
import contextlib
import datetime as dt
import fcntl
import http.client
import json
import os
import re
import stat
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import marketing_oauth as mo

API_HOST = "api.oceanengine.com"
HTTP_TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 4 * 1024 * 1024  # 4 MiB
MAX_ADVERTISERS = 5000
PAGE_SIZE = 100
TOKEN_REFRESH_THRESHOLD_SECONDS = 6 * 3600
RATE_LIMIT_BACKOFF_SECONDS = (20, 65)
TRANSIENT_BACKOFF_SECONDS = (2, 5)
MIN_REQUEST_INTERVAL_SECONDS = 1.2
BRAND_BIDDING_TYPE = "千川品牌竞价"

DEFAULT_AGENT_CONFIG = Path("/etc/hexu-qianchuan/agent.json")
_BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))
_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9_/-]+$")

_BID_FIELDS = (
    "agent_id",
    "advertiser_id",
    "advertiser_name",
    "company_id",
    "company_name",
    "stat_cost",
    "roi2_cost",
    "cash_cost",
    "grant_cost",
)
_BILL_FIELDS = (
    "first_agent_id",
    "attribution_date",
    "unique_key",
    "adv_id",
    "company_id",
    "company_name",
    "adv_name",
    "business_type_name",
    "cost",
    "no_grant_cost",
    "grant_cost",
    "agent_performance_cost",
)


class CollectError(ValueError):
    """Safe error without credentials, IDs, URLs, or raw payloads."""


def _now():
    return int(time.time())


def _beijing_today():
    return dt.datetime.fromtimestamp(_now(), tz=_BEIJING_TZ).date()


def _validate_day(day):
    if not isinstance(day, str) or not _DAY_RE.fullmatch(day):
        raise CollectError("采集日期格式无效")
    try:
        parsed = dt.date.fromisoformat(day)
    except ValueError:
        raise CollectError("采集日期无效") from None
    if parsed >= _beijing_today():
        raise CollectError("仅允许采集北京时间已结束的自然日")
    return day


def _require_pos_int(val, msg="参数必须为正整数"):
    if type(val) is not int or val <= 0:
        raise CollectError(msg)
    return val


def _require_nonneg_int(val, msg="金额必须为非负整数"):
    if type(val) is not int or val < 0:
        raise CollectError(msg)
    return val


def _require_str(val, allow_empty=False, msg="字符串字段无效"):
    if not isinstance(val, str):
        raise CollectError(msg)
    if not allow_empty and not val:
        raise CollectError(msg)
    return val


def _fetch_advertiser_ids(agent_id, api):
    advertiser_ids = []
    seen = set()
    page = 1
    total_page = None
    total_number = None

    while True:
        data = api(
            "2/agent/advertiser/select",
            {"advertiser_id": agent_id, "page": page, "page_size": PAGE_SIZE},
        )
        if not isinstance(data, dict):
            raise CollectError("账户清单响应结构无效")
        page_info = data.get("page_info")
        ids = data.get("advertiser_ids")
        if not isinstance(page_info, dict) or not isinstance(ids, list):
            raise CollectError("账户清单分页或列表缺失")
        resp_page = _require_pos_int(page_info.get("page"), "账户清单页码无效")
        if resp_page != page:
            raise CollectError("账户清单页码不匹配")
        cur_total_number = _require_pos_int(page_info.get("total_number"), "账户总数无效")
        cur_total_page = _require_pos_int(page_info.get("total_page"), "账户总页数无效")
        if cur_total_number > MAX_ADVERTISERS:
            raise CollectError("账户数量超出上限")
        if total_number is None:
            total_number = cur_total_number
            total_page = cur_total_page
        elif cur_total_number != total_number or cur_total_page != total_page:
            raise CollectError("账户清单分页总数变化")

        for adv_id in ids:
            _require_pos_int(adv_id, "广告主账户格式无效")
            if adv_id in seen:
                raise CollectError("账户清单存在重复账户")
            seen.add(adv_id)
            advertiser_ids.append(adv_id)

        if len(advertiser_ids) > MAX_ADVERTISERS:
            raise CollectError("账户数量超出上限")
        if page >= total_page:
            break
        page += 1

    if not advertiser_ids or len(advertiser_ids) != total_number:
        raise CollectError("账户清单数量不完整")
    return advertiser_ids


def _parse_has_more(val):
    if type(val) is bool:
        return val
    if type(val) is int and val in (0, 1):
        return bool(val)
    raise CollectError("竞价消耗游标状态无效")


def _fetch_bids(day, agent_id, advertiser_ids, api):
    bids = []
    seen_adv = set()
    expected_set = set(advertiser_ids)

    for idx in range(0, len(advertiser_ids), PAGE_SIZE):
        batch = advertiser_ids[idx : idx + PAGE_SIZE]
        batch_set = set(batch)
        filtering = json.dumps({"advertiser_ids": batch}, separators=(",", ":"))
        cursor = 0
        seen_cursors = {0}

        while True:
            data = api(
                "2/agent/adv/bidding/list/query",
                {
                    "agent_id": agent_id,
                    "start_date": day,
                    "end_date": day,
                    "filtering": filtering,
                    "cursor": cursor,
                    "cursor_size": PAGE_SIZE,
                },
            )
            if not isinstance(data, dict):
                raise CollectError("竞价消耗响应结构无效")
            rows = data.get("data")
            page_info = data.get("page_info")
            if not isinstance(rows, list) or not isinstance(page_info, dict):
                raise CollectError("竞价消耗数据或游标缺失")
            has_more_bool = _parse_has_more(page_info.get("has_more"))
            next_cursor = page_info.get("cursor")
            if type(next_cursor) is not int or next_cursor < 0:
                raise CollectError("竞价消耗游标值无效")
            count = page_info.get("count")
            if count is not None:
                if type(count) is not int or count != len(rows):
                    raise CollectError("竞价消耗页条数与count不符")
            if (has_more_bool or cursor != 0) and not rows:
                raise CollectError("竞价消耗分页返回空页")

            for row in rows:
                if not isinstance(row, dict):
                    raise CollectError("竞价消耗行格式无效")
                row_agent = _require_pos_int(row.get("agent_id"), "竞价行代理商字段无效")
                if row_agent != agent_id:
                    raise CollectError("竞价行代理商越权")
                adv_id = _require_pos_int(row.get("advertiser_id"), "竞价行账户字段无效")
                if adv_id not in batch_set or adv_id not in expected_set:
                    raise CollectError("竞价行包含越权账户")
                if adv_id in seen_adv:
                    raise CollectError("竞价行存在重复账户")
                seen_adv.add(adv_id)

                adv_name = _require_str(row.get("advertiser_name"), allow_empty=True, msg="竞价行账户名无效")
                company_id = _require_pos_int(row.get("company_id"), "竞价行公司字段无效")
                company_name = _require_str(row.get("company_name"), allow_empty=True, msg="竞价行公司名无效")
                stat_cost = _require_nonneg_int(row.get("stat_cost"), "竞价行总消耗无效")
                roi2_cost = _require_nonneg_int(row.get("roi2_cost"), "竞价行ROI2消耗无效")
                cash_cost = _require_nonneg_int(row.get("cash_cost"), "竞价行现金消耗无效")
                grant_cost = _require_nonneg_int(row.get("grant_cost"), "竞价行赠款消耗无效")

                if stat_cost != cash_cost + grant_cost:
                    raise CollectError("竞价行分项消耗校验失败")

                bids.append(
                    {
                        "agent_id": row_agent,
                        "advertiser_id": adv_id,
                        "advertiser_name": adv_name,
                        "company_id": company_id,
                        "company_name": company_name,
                        "stat_cost": stat_cost,
                        "roi2_cost": roi2_cost,
                        "cash_cost": cash_cost,
                        "grant_cost": grant_cost,
                    }
                )

            if not has_more_bool:
                break
            if next_cursor in seen_cursors:
                raise CollectError("竞价消耗游标未推进")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    if seen_adv != expected_set:
        raise CollectError("竞价消耗存在漏报账户")
    bids.sort(key=lambda r: r["advertiser_id"])
    return bids


def _fetch_bills(day, agent_id, api):
    bills = []
    seen_keys = set()
    page = 1
    total_number = None

    while True:
        data = api(
            "2/agent/adv/cost_report/list/query",
            {
                "agent_id": agent_id,
                "start_date": day,
                "end_date": day,
                "page": page,
                "page_size": PAGE_SIZE,
            },
        )
        if not isinstance(data, dict):
            raise CollectError("商务流水响应结构无效")
        page_info = data.get("page_info")
        rows = data.get("list")
        if not isinstance(page_info, dict) or not isinstance(rows, list):
            raise CollectError("商务流水分页或列表缺失")
        resp_page = _require_pos_int(page_info.get("page"), "商务流水页码无效")
        if resp_page != page:
            raise CollectError("商务流水页码不匹配")
        cur_total = _require_nonneg_int(page_info.get("total_number"), "商务流水总数无效")
        if total_number is None:
            total_number = cur_total
        elif cur_total != total_number:
            raise CollectError("商务流水总数变化")

        for row in rows:
            if not isinstance(row, dict):
                raise CollectError("商务流水行格式无效")
            first_agent = _require_pos_int(row.get("first_agent_id"), "商务流水代理商无效")
            if first_agent != agent_id:
                raise CollectError("商务流水代理商越权")
            attr_date = _require_str(row.get("attribution_date"), msg="商务流水归因日期无效")
            if attr_date != day:
                raise CollectError("商务流水归因日期不匹配")
            unique_key = _require_str(row.get("unique_key"), msg="商务流水唯一键无效")
            if unique_key in seen_keys:
                raise CollectError("商务流水唯一键重复")
            seen_keys.add(unique_key)

            adv_id = _require_pos_int(row.get("adv_id"), "商务流水账户无效")
            company_id = _require_pos_int(row.get("company_id"), "商务流水公司无效")
            company_name = _require_str(row.get("company_name"), allow_empty=True, msg="商务流水公司名无效")
            adv_name = _require_str(row.get("adv_name"), allow_empty=True, msg="商务流水账户名无效")
            biz_type_name = _require_str(row.get("business_type_name"), msg="商务流水业务类型无效")

            cost = _require_nonneg_int(row.get("cost"), "商务流水总消耗无效")
            no_grant_cost = _require_nonneg_int(row.get("no_grant_cost"), "商务流水非赠款无效")
            grant_cost = _require_nonneg_int(row.get("grant_cost"), "商务流水赠款无效")
            agent_perf_cost = _require_nonneg_int(row.get("agent_performance_cost"), "商务流水代理商业绩消耗无效")
            if cost != no_grant_cost + grant_cost:
                raise CollectError("商务流水总消耗与分项不一致")

            bills.append(
                {
                    "first_agent_id": first_agent,
                    "attribution_date": attr_date,
                    "unique_key": unique_key,
                    "adv_id": adv_id,
                    "company_id": company_id,
                    "company_name": company_name,
                    "adv_name": adv_name,
                    "business_type_name": biz_type_name,
                    "cost": cost,
                    "no_grant_cost": no_grant_cost,
                    "grant_cost": grant_cost,
                    "agent_performance_cost": agent_perf_cost,
                }
            )

        if total_number == 0 or page * PAGE_SIZE >= total_number:
            break
        if not rows:
            raise CollectError("商务流水分页提前结束")
        page += 1

    if len(bills) != total_number:
        raise CollectError("商务流水总条数不匹配")
    bills.sort(key=lambda r: r["unique_key"])
    return bills


def fetch_day(day, agent_id, api):
    """Pure daily collection function returning normalized bids and bills."""
    _validate_day(day)
    _require_pos_int(agent_id, "代理商编号无效")
    if not callable(api):
        raise CollectError("接口调用器无效")
    advertiser_ids = _fetch_advertiser_ids(agent_id, api)
    bids = _fetch_bids(day, agent_id, advertiser_ids, api)
    bills = _fetch_bills(day, agent_id, api)
    return {
        "day": day,
        "agent_id": agent_id,
        "bids": bids,
        "bills": bills,
    }


def _load_agent_id(agent_config_path):
    path = Path(agent_config_path)
    try:
        st = path.lstat()
    except OSError:
        raise CollectError("未找到或无法读取代理商配置") from None
    if not stat.S_ISREG(st.st_mode):
        raise CollectError("代理商配置必须为常规文件")
    if st.st_mode & 0o037:
        raise CollectError("代理商配置文件权限过宽")
    if st.st_uid not in (0, os.geteuid()):
        raise CollectError("代理商配置文件属主无效")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise CollectError("代理商配置格式无效") from None
    if not isinstance(raw, dict) or set(raw.keys()) != {"agent_id"}:
        raise CollectError("代理商配置字段无效")
    return _require_pos_int(raw["agent_id"], "代理商配置编号无效")


def _get_valid_access_token(service):
    app_id, _ = mo._load_config(service.config_path)

    def _read_tokens():
        with mo._state_lock(service.state_dir) as root:
            return mo._read_private_json(root / "tokens.json")

    tokens = _read_tokens()
    if not tokens or tokens.get("app_id") != app_id:
        raise CollectError("当前应用尚无可用授权凭证")
    access_token = tokens.get("access_token")
    access_expires_at = tokens.get("access_expires_at")
    if not isinstance(access_token, str) or not mo._ASCII_TOKEN_RE.fullmatch(access_token):
        raise CollectError("访问令牌格式无效")
    if type(access_expires_at) is not int:
        raise CollectError("访问令牌有效期无效")

    now = _now()
    if access_expires_at - now < TOKEN_REFRESH_THRESHOLD_SECONDS:
        try:
            service.refresh()
        except mo.OAuthError:
            raise CollectError("刷新访问令牌失败") from None
        tokens = _read_tokens()
        if not tokens or tokens.get("app_id") != app_id:
            raise CollectError("刷新后未找到匹配凭证")
        access_token = tokens.get("access_token")
        access_expires_at = tokens.get("access_expires_at")
        if (
            not isinstance(access_token, str)
            or not mo._ASCII_TOKEN_RE.fullmatch(access_token)
            or type(access_expires_at) is not int
        ):
            raise CollectError("刷新后访问令牌无效")
        now = _now()

    if access_expires_at <= now:
        raise CollectError("访问令牌已过期")
    return access_token


class _RequestPacer:
    def __init__(self, min_interval=MIN_REQUEST_INTERVAL_SECONDS):
        self.min_interval = min_interval
        self.last_request_at = None

    def wait(self):
        if self.min_interval <= 0:
            return
        now_m = time.monotonic()
        if self.last_request_at is not None:
            elapsed = now_m - self.last_request_at
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
        self.last_request_at = time.monotonic()


def _http_call(method, path, params, headers, pacer=None):
    if not isinstance(path, str) or not _SAFE_PATH_RE.fullmatch(path) or path.startswith("/") or path.endswith("/"):
        raise CollectError("接口路径无效")
    url_path = f"/open_api/{path}/"
    body = None
    req_headers = dict(headers)
    req_headers["Accept"] = "application/json"

    if method == "GET":
        if params:
            url_path = f"{url_path}?{urlencode(params)}"
    elif method == "POST":
        req_headers["Content-Type"] = "application/json"
        body = json.dumps(params or {}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    else:
        raise CollectError("不支持的请求方法")

    max_attempts = len(RATE_LIMIT_BACKOFF_SECONDS) + 1
    for attempt in range(max_attempts):
        if pacer is not None:
            pacer.wait()
        retry_kind = None
        try:
            with contextlib.closing(http.client.HTTPSConnection(API_HOST, timeout=HTTP_TIMEOUT_SECONDS)) as conn:
                conn.request(method, url_path, body=body, headers=req_headers)
                with conn.getresponse() as resp:
                    if 300 <= resp.status < 400:
                        raise CollectError("上游接口禁止重定向")
                    if resp.status == 429:
                        retry_kind = "rate"
                    elif 500 <= resp.status < 600:
                        retry_kind = "transient"
                    elif resp.status != 200:
                        raise CollectError("上游接口返回异常状态")
                    raw = resp.read(MAX_RESPONSE_BYTES + 1)
        except CollectError:
            raise
        except (TimeoutError, OSError, http.client.HTTPException):
            retry_kind = "transient"
            raw = b""

        if retry_kind is None:
            if len(raw) > MAX_RESPONSE_BYTES:
                raise CollectError("上游接口响应超出大小限制")
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise CollectError("上游接口响应格式无效") from None
            if not isinstance(parsed, dict) or type(parsed.get("code")) is not int:
                raise CollectError("上游接口返回码无效")
            code = parsed["code"]
            if code == 0:
                if "data" not in parsed:
                    raise CollectError("上游接口缺少数据体")
                return parsed["data"]
            if code == 40100:
                retry_kind = "rate"
            else:
                raise CollectError("上游接口业务请求被拒绝")

        if attempt < len(RATE_LIMIT_BACKOFF_SECONDS):
            delay = (
                RATE_LIMIT_BACKOFF_SECONDS[attempt]
                if retry_kind == "rate"
                else TRANSIENT_BACKOFF_SECONDS[attempt]
            )
            time.sleep(delay)
        else:
            raise CollectError("上游接口请求频控或网络超时")

    raise CollectError("上游接口请求失败")


def _verify_agent_authorization(agent_id, access_token, pacer=None):
    data = _http_call(
        "GET",
        "oauth2/advertiser/get",
        {"access_token": access_token},
        {},
        pacer=pacer,
    )
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise CollectError("授权账户列表响应无效")
    matched = [
        item
        for item in data["list"]
        if isinstance(item, dict)
        and item.get("account_type") == "PLATFORM_ROLE_QIANCHUAN_AGENT"
        and item.get("is_valid") is True
        and type(item.get("account_id")) is int
    ]
    if len(matched) != 1 or matched[0]["account_id"] != agent_id:
        raise CollectError("代理商授权账户校验失败")


def _ensure_private_dir(dir_path):
    path = Path(dir_path)
    if path.exists() or path.is_symlink():
        st = path.lstat()
        if not stat.S_ISDIR(st.st_mode):
            raise CollectError("存储目录无效")
        if st.st_mode & 0o077:
            raise CollectError("存储目录权限过宽")
        if st.st_uid not in (0, os.geteuid()):
            raise CollectError("存储目录属主无效")
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)
    return path


@contextlib.contextmanager
def _qc_job_lock(state_dir):
    root = mo._ensure_state_dir(state_dir)
    lock_path = root / "qc_job.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(lock_path), flags, 0o600)
    except OSError:
        raise CollectError("无法打开任务锁文件") from None
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield root
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


@contextlib.contextmanager
def _days_lock(state_dir):
    mo._ensure_state_dir(state_dir)
    days_dir = _ensure_private_dir(Path(state_dir) / "days")
    lock_path = days_dir / "collect.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(lock_path), flags, 0o600)
    except OSError:
        raise CollectError("无法打开采集锁文件") from None
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield days_dir
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _canonical_snapshot_payload(snapshot):
    return {
        "day": snapshot["day"],
        "agent_id": snapshot["agent_id"],
        "bids": sorted(
            ({k: row[k] for k in _BID_FIELDS} for row in snapshot["bids"]),
            key=lambda r: r["advertiser_id"],
        ),
        "bills": sorted(
            ({k: row[k] for k in _BILL_FIELDS} for row in snapshot["bills"]),
            key=lambda r: r["unique_key"],
        ),
    }


def save_day_snapshot(state_dir, snapshot):
    """Atomically store day snapshot with idempotency and history preservation."""
    day = _validate_day(snapshot["day"])
    canonical = _canonical_snapshot_payload(snapshot)
    with _days_lock(state_dir) as days_dir:
        target = days_dir / f"{day}.json"
        existing = mo._read_private_json(target)
        if existing is not None:
            try:
                existing_canonical = _canonical_snapshot_payload(existing)
            except (KeyError, TypeError):
                existing_canonical = None
            if existing_canonical == canonical:
                return "unchanged"
            history_dir = _ensure_private_dir(days_dir / "history")
            ts_tag = dt.datetime.fromtimestamp(_now(), tz=dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            hist_path = history_dir / f"{day}.{ts_tag}.json"
            seq = 1
            while hist_path.exists():
                hist_path = history_dir / f"{day}.{ts_tag}.{seq}.json"
                seq += 1
            mo._atomic_write_json(hist_path, existing)
            mo._atomic_write_json(target, canonical)
            return "updated"
        mo._atomic_write_json(target, canonical)
        return "created"


def refresh_if_due(config_path=None, state_dir=None):
    """Check token TTL under job lock and refresh once if < 6h remaining."""
    profile = mo._PROFILE
    if profile.name != "qianchuan":
        raise CollectError("仅允许在千川模式下刷新令牌")
    cfg_path = Path(config_path) if config_path is not None else profile.config_path
    st_dir = Path(state_dir) if state_dir is not None else profile.state_dir
    with _qc_job_lock(st_dir):
        oauth_service = mo.OAuthService(cfg_path, st_dir)
        app_id, _ = mo._load_config(oauth_service.config_path)
        with mo._state_lock(oauth_service.state_dir) as root:
            tokens = mo._read_private_json(root / "tokens.json")
        if not tokens or tokens.get("app_id") != app_id:
            raise CollectError("当前应用尚无可用授权凭证")
        access_expires_at = tokens.get("access_expires_at")
        if type(access_expires_at) is not int:
            raise CollectError("访问令牌有效期无效")
        if access_expires_at - _now() < TOKEN_REFRESH_THRESHOLD_SECONDS:
            res = oauth_service.refresh()
            return {"refreshed": True, "access_expires_at": res["access_expires_at"]}
        return {"refreshed": False, "access_expires_at": mo._iso_utc(access_expires_at)}


def run_collect(
    day=None,
    config_path=None,
    state_dir=None,
    agent_config_path=DEFAULT_AGENT_CONFIG,
    min_request_interval=MIN_REQUEST_INTERVAL_SECONDS,
):
    profile = mo._PROFILE
    if profile.name != "qianchuan":
        raise CollectError("仅允许在千川模式下运行日采集")
    cfg_path = Path(config_path) if config_path is not None else profile.config_path
    st_dir = Path(state_dir) if state_dir is not None else profile.state_dir
    target_day = day if day is not None else (_beijing_today() - dt.timedelta(days=1)).isoformat()
    _validate_day(target_day)

    with _qc_job_lock(st_dir):
        agent_id = _load_agent_id(agent_config_path)
        oauth_service = mo.OAuthService(cfg_path, st_dir)
        access_token = _get_valid_access_token(oauth_service)
        pacer = _RequestPacer(min_request_interval)
        _verify_agent_authorization(agent_id, access_token, pacer=pacer)

        def _api(path, params):
            method = "POST" if path == "2/agent/adv/cost_report/list/query" else "GET"
            return _http_call(method, path, params, {"Access-Token": access_token}, pacer=pacer)

        snapshot = fetch_day(target_day, agent_id, _api)
        status = save_day_snapshot(st_dir, snapshot)

        import qc_month

        report_res = qc_month.run_month_report(
            month=target_day[:7],
            state_dir=st_dir,
            _hold_job_lock=False,
        )
    return {
        "day": target_day,
        "status": status,
        "bids": len(snapshot["bids"]),
        "bills": len(snapshot["bills"]),
        "month": report_res["month"],
        "report_days": report_res["days"],
        "can_settle": report_res["can_settle"],
    }


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="千川日结数据采集")
    parser.add_argument("--day", default=None, help="采集日期 YYYY-MM-DD（默认北京时间昨天）")
    parser.add_argument("--refresh-if-due", action="store_true", help="仅检查并在不足6小时时刷新令牌")
    args = parser.parse_args(argv)
    try:
        if args.refresh_if_due:
            if args.day is not None:
                raise CollectError("刷新模式不支持指定采集日期")
            result = refresh_if_due()
        else:
            result = run_collect(day=args.day)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (CollectError, mo.OAuthError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("采集执行失败", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
