"""Read daily wallet snapshots from a private gateway or authorized local statement."""
import argparse
import csv
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

import ads
import jobs
import wallet_sync as wallet


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("JSON 包含重复字段")
        out[key] = value
    return out


def decode(data):
    try:
        return json.loads(data.decode("utf-8-sig"), parse_float=str, object_pairs_hook=unique_object)
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError("JSON 格式无效或包含重复字段") from None


def read_file(path, limit):
    with Path(path).open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("输入文件过大，请拆分")
    return data


def scope(config, start, end):
    if not isinstance(config, dict) or config.get("kind") not in ("rebate", "shared", "account", "other"):
        raise ValueError("须指定返货、共享、账户或其他钱包类型")
    mapping = config.get("mapping")
    if not isinstance(mapping, dict) or mapping.get("unit") not in ("yuan","fen"):
        raise ValueError("请明确指定可用余额单位 yuan 或 fen")
    for key in ("wallet_id", "available_balance", "observed_at"):
        ads.required(mapping,key)
    wallets = config.get("wallets")
    if not isinstance(wallets, dict) or not 1 <= len(wallets) <= 200:
        raise ValueError("须明确指定 1 至 200 个钱包")
    for key in (*wallets.keys(), *wallets.values()):
        if not isinstance(key,str) or not 1 <= len(key) <= 160 or key.strip()!=key or not key.isprintable():
            raise ValueError("钱包编号无效")
    if len(set(wallets.values())) != len(wallets):
        raise ValueError("同批本地钱包编号不能重复")
    first, last = ads.asday(start), ads.asday(end)
    size = ((last-first).days+1)*len(wallets)
    if not 1 <= size <= jobs.ROW_LIMIT or last > ads.today():
        raise ValueError("请选择截至今天的有效区间，每批最多 10000 条钱包日记录")
    return size


def gateway_records(config, start, end, endpoint, token, opener=None):
    url = urlsplit(endpoint)
    if (url.scheme!="https" or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or any(c.isspace() for c in endpoint)):
        raise ValueError("网关须为无凭据、无查询参数的 HTTPS 地址")
    if not re.fullmatch(r"[!-~]{1,8192}",token):
        raise ValueError("网关令牌无效")
    read = opener or build_opener(wallet.NoRedirect()).open
    params = dict(start=start,end=end,kind=config["kind"],
                  wallet_ids=json.dumps(sorted(config["wallets"]),separators=(",",":")))
    seen = set()
    total = 0
    for _ in range(100):
        request = Request(endpoint+"?"+urlencode(params),headers={
            "Authorization":"Bearer "+token, "Accept":"application/json"})
        try:
            with read(request,timeout=25) as response:
                if response.status != 200:
                    raise ValueError("网关未返回完整的成功响应")
                body = response.read(wallet.MAX_BODY+1)
        except HTTPError as exc:
            raise ValueError(f"网关 HTTP {exc.code}，整批未写入") from None
        except (URLError,OSError):
            raise ValueError("网关网络失败，整批未写入") from None
        total += len(body)
        if len(body)>wallet.MAX_BODY or total>32*1024*1024:
            raise ValueError("网关返回数据过大，请分批")
        payload = decode(body)
        if not isinstance(payload,dict) or type(payload.get("code")) is not int or payload["code"]!=0:
            raise ValueError("网关业务状态异常")
        rows = wallet.field(payload,config["mapping"].get("records","rows"))
        if not isinstance(rows,list):
            raise ValueError("网关明细不是数组")
        yield from rows
        cursor = payload.get("next_cursor")
        if cursor in (None,""):
            return
        if not isinstance(cursor,str) or len(cursor)>1024 or cursor in seen or not rows:
            raise ValueError("网关分页游标无效或重复")
        params["cursor"] = cursor
        seen.add(cursor)
    raise ValueError("超过 100 页，请缩小查询区间")


def local_records(config, path):
    data = read_file(path,32*1024*1024)
    if Path(path).suffix.lower()==".csv":
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"),newline=""),strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
            raise ValueError("请核对 CSV 表头")
        for record in reader:
            if None in record or None in record.values():
                raise ValueError("CSV 列数与表头不一致")
            yield record
    else:
        rows = decode(data)
        if isinstance(rows,dict):
            rows = wallet.field(rows,config["mapping"].get("records","rows"))
        if not isinstance(rows,list):
            raise ValueError("请提供 JSON 明细数组或 CSV 文件")
        yield from rows


def amount(value, unit):
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,16})?",text):
        raise ValueError("余额须为非负十进制数")
    whole, _, fraction = text.partition(".")
    digits = 2 if unit=="yuan" else 0
    if fraction[digits:].strip("0"):
        raise ValueError("余额无法精确转换为分")
    return ads.cents(int(whole+fraction[:digits].ljust(digits,"0")))


def prepare(config, start, end, records):
    expected = scope(config,start,end)
    mapping = config["mapping"]
    batch = {}
    for row in records:
        if not isinstance(row,dict):
            raise ValueError("钱包明细格式无效")
        def read(key):
            path = mapping[key]
            return row[path] if path in row else wallet.field(row,path)
        remote = read("wallet_id")
        if type(remote) not in (str,int) or str(remote) not in config["wallets"]:
            raise ValueError("明细包含未配置的钱包")
        local = config["wallets"][str(remote)]
        raw = read("observed_at")
        if not isinstance(raw,str) or not re.fullmatch(
                r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)",raw):
            raise ValueError("快照须含原始采集日期、时分秒和时区")
        try:
            stamp = datetime.fromisoformat(raw.replace("Z","+00:00")).astimezone(wallet.SHANGHAI)
        except (ValueError,OverflowError):
            raise ValueError("快照日期无效") from None
        day = stamp.date().isoformat()
        if not start <= day <= end or (day,local) in batch:
            raise ValueError("钱包快照超出区间或同日重复")
        batch[day,local] = dict(wallet_id=local,date=day,observed_at=stamp.isoformat(timespec="microseconds"),
                                balance=amount(read("available_balance"),mapping["unit"]))
    if len(batch)!=expected:
        raise ValueError("缺少指定钱包日快照，整批未写入")
    rows = [batch[k] for k in sorted(batch)]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream,fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    if len(stream.getvalue().encode())>jobs.LIMIT:
        raise ValueError("超过 ERP 单批导入大小限制，请拆分")
    return rows


def main(argv=None):
    args = argparse.ArgumentParser(description="导入授权网关或历史数据文件中的钱包日快照")
    args.add_argument("--config",required=True)
    args.add_argument("--start",required=True)
    args.add_argument("--end",required=True)
    source = args.add_mutually_exclusive_group(required=True)
    source.add_argument("--file")
    source.add_argument("--gateway",action="store_true")
    args.add_argument("--feed",help="指定后才发布到交换目录，默认只校验")
    options = args.parse_args(argv)
    try:
        config = decode(read_file(options.config,512*1024))
        if options.gateway:
            token_path = os.getenv("ERP_WALLET_GATEWAY_TOKEN_FILE")
            if not token_path:
                raise ValueError("未设置专用网关令牌文件")
            records = gateway_records(config,options.start,options.end,os.getenv("ERP_WALLET_GATEWAY_URL",""),
                                      read_file(token_path,8192).decode("ascii").strip())
        else:
            records = local_records(config, options.file)
        rows = prepare(config,options.start,options.end,records)
        receipt = dict(kind=config["kind"],start=options.start,end=options.end,count=len(rows),published=False)
        if options.feed:
            path = wallet.publish(options.feed,rows)
            receipt.update(published=True,file=path.name)
        print(json.dumps(receipt,ensure_ascii=False))
        return 0
    except (OSError,UnicodeError,csv.Error):
        print("文件、网络或编码错误，请检查配置",file=sys.stderr)
    except ValueError as exc:
        print(str(exc),file=sys.stderr)
    return 1


if __name__=="__main__":
    sys.exit(main())
