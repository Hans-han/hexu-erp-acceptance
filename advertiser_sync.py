"""Read Ocean Engine advertiser balances and Qianchuan daily spend for an explicit account scope."""
import argparse
import contextlib
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

import ads
import jobs
from wallet_sync import NoRedirect, field, numeric_id
from oceanengine_sync import claim_spend_source

ENDPOINTS = {
    "qianchuan_spend": "https://api.oceanengine.com/open_api/v1.0/qianchuan/report/advertiser/get/",
    "qianchuan_balance": "https://api.oceanengine.com/open_api/v1.0/qianchuan/account/balance/get/",
    "advertiser_balance": "https://api.oceanengine.com/open_api/2/advertiser/fund/get/",
}


def fetch(endpoint, token, params):
    if not token or len(token) > 5000 or any(not 33 <= ord(c) <= 126 for c in token):
        raise ValueError("服务器令牌格式无效")
    query = {k: json.dumps(v, separators=(",", ":")) if isinstance(v, (list, dict)) else v
             for k, v in params.items()}
    req = Request(ENDPOINTS[endpoint]+"?"+urlencode(query), headers={"Access-Token": token})
    try:
        with build_opener(NoRedirect()).open(req, timeout=25) as response:
            body = response.read(4*1024*1024+1)
    except HTTPError as exc:
        raise ValueError(f"上游 HTTP {exc.code}，请核对账户授权") from None
    except (URLError, OSError, TimeoutError):
        raise ValueError("巨量接口网络读取失败") from None
    if len(body) > 4*1024*1024:
        raise ValueError("巨量响应超过尺寸限制")
    return json.loads(body, parse_float=Decimal)


def amount(value, unit):
    if unit not in ("fen", "yuan") or isinstance(value, bool):
        raise ValueError("请确认金额字段单位为元或分")
    try:
        num = Decimal(str(value))
        if not num.is_finite() or not 0 <= num <= 10**13 or num.as_tuple().exponent < -16:
            raise ValueError
        cents = num * (100 if unit == "yuan" else 1)
        if cents != cents.to_integral_value() or cents > 10**13:
            raise ValueError
        return int(cents)
    except (ValueError, InvalidOperation):
        raise ValueError("金额缺失、越界或无法精确换算为人民币分") from None


def collect(config, mode, token, day=None, fetcher=fetch, clock=jobs.now):
    if mode not in ("spend", "balance"):
        raise ValueError("采集类型无效")
    if mode == "spend" and jobs.parse_day(day) > clock().date():
        raise ValueError("消耗日期不能晚于今天")
    items = config["accounts"]
    if not isinstance(items, list) or not 1 <= len(items) <= 2000:
        raise ValueError("请显式选择 1–2000 个账户")
    seen, rows = set(), []
    for item in items:
        acct = str(numeric_id(item["id"]))
        if acct in seen or not isinstance(item["product"], str) or not item["product"].strip():
            raise ValueError("账号重复或缺少 ERP 投放产品名称")
        seen.add(acct)
        channel = item.get("balance_endpoint")
        if channel not in ("qianchuan", "advertiser"):
            raise ValueError("账户类型须为 qianchuan 或 advertiser")
        if mode == "spend" and channel != "qianchuan":
            continue
        if mode == "balance" and item.get("wallet") is None:
            continue  # Shared wallets are collected separately.
        endpoint = "qianchuan_spend" if mode == "spend" else channel+"_balance"
        m = config[endpoint]
        params = {"advertiser_id": int(acct)}
        if mode == "spend":
            fields = m["fields"]
            if not isinstance(fields, list) or not fields or not all(isinstance(x,str) and x for x in fields):
                raise ValueError("请指定报表查询字段")
            params.update(start_date=day, end_date=day, fields=fields, filtering=m.get("filtering", {}),
                          page=1, page_size=100)
        payload = fetcher(endpoint, token, params)
        if not isinstance(payload, dict) or type(payload.get("code")) is not int or payload["code"] != 0:
            raise ValueError("巨量业务错误或缺少状态码，本批数据保留原值")
        data = payload["data"]
        records = field(data, m["records"])
        if isinstance(data, dict) and isinstance(data.get("page_info"), dict):
            page = data["page_info"]
            if int(page.get("total_page", 1)) > 1 or int(page.get("total_number", 1)) > 1:
                raise ValueError("该查询须返回单账户单日汇总，请核对报表粒度")
        if isinstance(records, list):
            if len(records) != 1:
                raise ValueError("账户汇总行缺失或重复，整批原值保留")
            records = records[0]
        if not isinstance(records, dict):
            raise ValueError("账户汇总结构不匹配")
        returned = field(records, m["account_id"]) if "account_id" in m else records.get("advertiser_id", acct)
        if str(returned) != acct:
            raise ValueError("上游返回账户与指定账户不符")
        if mode == "spend":
            if "date" in m and str(field(records, m["date"]))[:10] != day:
                raise ValueError("上游报告日期与请求不符")
            cost, eligible = [amount(field(records, m[k]), m["unit"]) for k in ("spend","eligible")]
            if eligible > cost:
                raise ValueError("返点合格消耗超出总消耗")
            value = dict(account_id=acct, date=day, spend=cost, eligible=eligible)
        else:
            observed = clock().astimezone(jobs.CST)
            value = dict(wallet_id=item["wallet"], date=observed.date().isoformat(),
                         balance=amount(field(records, m["balance"]), m["unit"]),
                         observed_at=observed.isoformat(timespec="microseconds"))
        rows.append((acct, item["product"], value))
    if not rows:
        raise ValueError("本配置没有选中适用账户")
    return rows


def apply_rows(db, rows, mode, apply=False):
    db.execute("BEGIN IMMEDIATE")
    try:
        for account, product, row in rows:
            local = db.execute("SELECT product,wallet_id FROM ad_accounts WHERE account_id=? AND start_date<=?",
                               (account, row["date"])).fetchone()
            if not local or local[0] != product:
                raise ValueError("账户产品或业务日期与已登记账户不符")
            if mode == "spend":
                claim_spend_source(db, account, row["date"], "qianchuan")
                ads.spend_row(db, row)
            else:
                count = db.execute("SELECT COUNT(*) FROM ad_accounts WHERE wallet_id=? AND start_date<=?",
                                   (local[1], row["date"])).fetchone()[0]
                if local[1] != row["wallet_id"] or count != 1:
                    raise ValueError("账户余额仅可写入已登记的独立钱包，共享资金需按共享钱包号采集")
                ads.wallet_snapshot(db, row)
        if apply:
            db.commit()
        else:
            db.rollback()
    except BaseException:
        db.rollback()
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--kind", choices=("balance", "spend"), required=True)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--day", default=(jobs.now().date()-timedelta(days=1)).isoformat())
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    tokenfile = os.environ.get("ERP_OCEAN_TOKEN_FILE")
    if not tokenfile:
        raise ValueError("请配置 ERP_OCEAN_TOKEN_FILE")
    rows = collect(json.loads(a.config.read_text(encoding="utf8")), a.kind,
                   Path(tokenfile).read_text(encoding="ascii").strip(), a.day)
    with contextlib.closing(sqlite3.connect(a.db.resolve().as_uri()+"?mode=rw", uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        apply_rows(db, rows, a.kind, a.apply)
    print(f"{'提交' if a.apply else '预检回滚'} {len(rows)} 个账户")


if __name__ == "__main__":
    try:
        main()
    except (TypeError, ValueError, KeyError, OSError, sqlite3.Error) as exc:
        sys.exit(f"账户同步失败：{exc}")
