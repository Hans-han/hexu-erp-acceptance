"""Read a single day's Fangzhou bidding spend into already bound ERP advertising accounts.

Official schema: https://open.oceanengine.com/labels/37/docs/1815032517161050
The operator must confirm that the selected metric matches this client's rebate policy.
Network reads finish before the short database transaction; unknown/missing accounts abort the batch.
"""
import argparse
import contextlib
import csv
import io
import json
import os
import re
import sys
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
import jobs

ENDPOINT = "https://api.oceanengine.com/open_api/2/agent/adv/bidding/list/query/"
ELIGIBLE_FIELDS = ("stat_cost", "cash_cost")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(agent, token, account_ids, day):
    params = {"agent_id":int(agent),"start_date":day,"end_date":day,
              "filtering":{"advertiser_ids":[int(a) for a in account_ids]},"cursor":0,"cursor_size":len(account_ids)}
    query = dict(params, filtering=json.dumps(params["filtering"],separators=(",",":")))
    headers = {"Access-Token":token,"Content-Type":"application/json"}
    request = Request(ENDPOINT+"?"+urlencode(query),headers=headers)
    opener = build_opener(NoRedirect)
    def read(req):
        with opener.open(req,timeout=20) as resp:
            raw = resp.read(4*1024*1024+1)
            if len(raw)>4*1024*1024:
                raise ValueError("方舟响应过大")
        return json.loads(raw, parse_float=Decimal)
    try:
        try:
            return read(request)
        except HTTPError as err:
            if err.code != 405:
                raise
            # Some platform versions use the POST JSON transport shown in the official request example.
            return read(Request(ENDPOINT, data=json.dumps(params).encode(),headers=headers,method="POST"))
    except HTTPError as err:
        raise ValueError("方舟 HTTP %s，请检查授权和接口开通状态" % err.code) from None
    except (URLError,TimeoutError,OSError,UnicodeError,json.JSONDecodeError):
        raise ValueError("无法读取方舟响应，请稍后重试") from None


def bind_ids(config):
    ids = [i.strip() for i in config.split(",") if i.strip()]
    if not ids or len(ids)>5000 or any(not re.fullmatch(r"[1-9][0-9]{0,18}",i) for i in ids) or len(set(ids))!=len(ids):
        raise ValueError("请配置 1–5000 个不重复的有效投放账户 ID")
    return ids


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


def collect(agent,token,ids,day,eligible_field,fetcher=fetch,*,unit="fen",allow_zero_missing=False):
    if unit not in ("fen","yuan") or type(allow_zero_missing) is not bool:
        raise ValueError("请确认金额单位和缺数补零设置")
    if not re.fullmatch(r"[1-9][0-9]{0,18}",agent):
        raise ValueError("代理商 ID 无效")
    if not token or len(token)>5000 or any(ord(c)<32 or ord(c)>126 for c in token):
        raise ValueError("访问令牌格式无效")
    if eligible_field not in ELIGIBLE_FIELDS:
        raise ValueError("请根据返点政策明确指定合格消耗字段 stat_cost 或 cash_cost")
    if jobs.parse_day(day)>jobs.now().date():
        raise ValueError("不能同步未来日期")
    rows = []
    for offset in range(0,len(ids),100):
        # Query explicit account IDs in small groups so a single page covers all requested accounts.
        chunk = ids[offset:offset+100]
        result = fetcher(agent,token,chunk,day)
        if not isinstance(result,dict) or type(result.get("code")) is not int or result["code"]!=0:
            code = result.get("code") if isinstance(result,dict) else None
            raise ValueError("方舟拒绝查询，返回码 %s。请检查令牌有效期和代理商报表权限" % code)
        body = result.get("data")
        records = body.get("data") if isinstance(body,dict) else None
        if not isinstance(records,list):
            raise ValueError("方舟数据结构与竞价报表不一致")
        if body.get("has_more") or (body.get("page_info") or {}).get("total_page",1)>1:
            raise ValueError("方舟返回了未读取的后续页，本批保留原值")
        received = set()
        for record in records:
            if not isinstance(record,dict):
                raise ValueError("方舟记录格式错误")
            account_id = str(record.get("advertiser_id",""))
            if account_id not in chunk or account_id in received or str(record.get("agent_id",agent))!=agent:
                raise ValueError("方舟返回了重复、未请求的账户，或代理商不匹配")
            spend = amount(record.get("stat_cost"),unit)
            eligible = amount(record.get(eligible_field),unit)
            if eligible>spend:
                raise ValueError("账户 %s 消耗字段不完整或单位与整数分不匹配" % account_id)
            received.add(account_id)
            rows.append((account_id,day,spend,eligible))
        missing = set(chunk)-received
        if missing and not allow_zero_missing:
            raise ValueError("方舟未返回以下账户，本批保留原值："+"、".join(sorted(set(chunk)-received)))
        rows.extend((account_id,day,0,0) for account_id in missing)
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(jobs.FIELDS["spend"])
    writer.writerows(sorted(rows))
    return buf.getvalue()


def claim_spend_source(db, account, day, provider):
    db.execute("""CREATE TABLE IF NOT EXISTS native_spend_sources(
        account_id TEXT NOT NULL, day TEXT NOT NULL, provider TEXT NOT NULL,
        PRIMARY KEY(account_id, day))""")
    db.execute("INSERT OR IGNORE INTO native_spend_sources VALUES(?,?,?)",(account,day,provider))
    previous = db.execute("SELECT provider FROM native_spend_sources WHERE account_id=? AND day=?",
                          (account,day)).fetchone()[0]
    if previous != provider:
        raise ValueError("同一账户及日期已选用另一个官方消耗来源，请核对采集范围")


def apply_snapshot(db, raw, day, apply=False):
    db.execute("BEGIN IMMEDIATE")
    try:
        rows = list(csv.DictReader(io.StringIO(raw)))
        for row in rows:
            claim_spend_source(db, row["account_id"], row["date"], "agency")
        result = jobs.import_rows(db,"spend",raw,"方舟竞价 API / "+day)
        result.update({"date":day, "mode":"已提交" if apply else "预检",
                       "spend_cents":sum(int(r["spend"]) for r in rows),
                       "eligible_cents":sum(int(r["eligible"]) for r in rows)})
        if apply:
            db.commit()
        else:
            db.rollback()
            result.pop("id",None)
    except BaseException:
        db.rollback()
        raise
    return result


def main():
    import server
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--day",default=(jobs.now().date()-timedelta(days=1)).isoformat())
    args.add_argument("--apply",action="store_true",help="正式提交到 ERP，默认校验后回滚")
    config = args.parse_args()
    tokenfile = os.getenv("ERP_OCEAN_TOKEN_FILE","")
    if not tokenfile or not Path(tokenfile).is_file():
        raise ValueError("请配置 ERP_OCEAN_TOKEN_FILE 指向服务器上的访问令牌文件")
    token = Path(tokenfile).read_text(encoding="ascii").strip()
    ids = bind_ids(os.getenv("ERP_OCEAN_ACCOUNT_IDS",""))
    server.initialize()
    with contextlib.closing(server.connect()) as db:
        accounts = {r[0] for r in db.execute("SELECT account_id FROM ad_accounts WHERE start_date<=?",(config.day,))}
        if not set(ids)<=accounts:
            raise ValueError("请先在 ERP 登记全部投放账户、起始日期及其钱包归属")
        raw = collect(os.getenv("ERP_OCEAN_AGENT_ID",""),token,ids,config.day,
                      os.getenv("ERP_OCEAN_ELIGIBLE_FIELD",""),unit=os.getenv("ERP_OCEAN_UNIT","fen"),
                      allow_zero_missing=os.getenv("ERP_OCEAN_ZERO_MISSING")=="1")
        result = apply_snapshot(db,raw,config.day,config.apply)
        print(json.dumps(result,ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError,OSError) as err:
        sys.exit(str(err))
