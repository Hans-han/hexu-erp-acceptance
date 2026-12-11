"""Read authorized Ocean Engine shared wallets and write an atomic ERP CSV feed.
Endpoint and scope: https://open.oceanengine.com/tools/visual_debug.html?docId=1798465689405452
Run --inspect on the authorized tenant to determine the response mapping before importing.
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request

ENDPOINT = "https://api.oceanengine.com/open_api/v3.0/shared_wallet/wallet_balance/get/"
SHANGHAI = timezone(timedelta(hours=8))
MAX_BODY = 4 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def numeric_id(value):
    if type(value) not in (int,str) or not re.fullmatch("[1-9][0-9]{0,18}",str(value)):
        raise ValueError("授权账户和远端钱包须为有效数字 ID")
    return int(value)


def validate_scope(config):
    if not isinstance(config, dict):
        raise ValueError("配置文件须为对象")
    account = numeric_id(config.get("account_id"))
    account_type = config.get("account_type")
    if account_type not in ("QIANCHUAN","AGENT","LOCAL","AD"):
        raise ValueError("须明确指定官方账户类型")
    wallets = config.get("wallets")
    if not isinstance(wallets,dict) or not 1 <= len(wallets) <= 200:
        raise ValueError("wallets 需指定 1 至 200 个远端与本地钱包的映射")
    for key,local in wallets.items():
        numeric_id(key)
        if not isinstance(local,str) or not local.strip() or local != local.strip() or len(local)>160:
            raise ValueError("本地钱包编号无效")
    if len(set(wallets.values())) != len(wallets):
        raise ValueError("不同远端钱包须映射至不同本地编号")
    return account,account_type,wallets


def fetch(config, token, opener=None):
    account,kind,wallets = validate_scope(config)
    if not token or any(ord(c)<33 or ord(c)>126 for c in token):
        raise ValueError("请提供有效的服务器端巨量访问令牌")
    params = urlencode({"account_id":account,"account_type":kind,
                        "wallet_id_list":json.dumps([numeric_id(w) for w in wallets],separators=(",",":"))})
    request = Request(ENDPOINT+"?"+params,headers={"Access-Token":token,"Accept":"application/json"})
    open_request = opener or build_opener(NoRedirect()).open
    try:
        with open_request(request,timeout=25) as response:
            raw = response.read(MAX_BODY+1)
    except HTTPError as exc:
        raise ValueError("官方余额接口 HTTP %d；检查授权范围或稍后重试" % exc.code) from None
    except (URLError,TimeoutError,OSError):
        raise ValueError("官方余额接口网络失败，请稍后重试") from None
    if len(raw)>MAX_BODY:
        raise ValueError("官方接口响应超过大小限制")
    try:
        parsed = json.loads(raw,parse_float=Decimal)
    except (ValueError,UnicodeError):
        raise ValueError("官方接口未返回有效 JSON") from None
    if not isinstance(parsed,dict) or type(parsed.get("code")) is not int:
        raise ValueError("缺少官方响应状态码")
    if parsed["code"] != 0:
        raise ValueError("官方业务错误码 %d；检查授权账户与钱包" % parsed["code"])
    if not isinstance(parsed.get("data"),(dict,list)):
        raise ValueError("官方响应缺少余额数据")
    return parsed["data"]


def field(node, path):
    if path == ".":
        return node
    if not isinstance(path,str) or not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*",path):
        raise ValueError("请在 mapping 指定与实账样本一致的字段路径")
    for key in path.split("."):
        if not isinstance(node,dict) or key not in node:
            raise ValueError("平台响应缺少已配置字段 "+path)
        node = node[key]
    return node


def snapshots(config, data, stamp):
    _,_,wallets = validate_scope(config)
    mapping = config.get("mapping")
    if not isinstance(mapping,dict) or mapping.get("unit") not in ("yuan","fen"):
        raise ValueError("mapping 必须显式配置可用余额字段及其 yuan/fen 单位")
    records = field(data,mapping.get("records"))
    if isinstance(records,dict):
        records=[records]
    if not isinstance(records,list) or len(records)>200:
        raise ValueError("响应中的钱包明细格式与映射不符")
    result = {}
    for record in records:
        remote = str(numeric_id(field(record,mapping.get("wallet_id"))))
        if remote not in wallets or remote in result:
            raise ValueError("平台返回未请求或重复的钱包，已停止整批写入")
        amount = field(record,mapping.get("available_balance"))
        if not isinstance(amount,(Decimal,int,str)) or isinstance(amount,bool):
            raise ValueError("可用余额字段应为数字")
        try:
            number = Decimal(str(amount))
        except (InvalidOperation,ValueError):
            raise ValueError("可用余额字段应为有效十进制数") from None
        max_amount = Decimal(10**13) / (100 if mapping["unit"]=="yuan" else 1)
        if not number.is_finite() or not 0 <= number <= max_amount:
            raise ValueError("钱包余额超出可存储范围")
        scaled = number * (100 if mapping["unit"]=="yuan" else 1)
        if scaled!=scaled.to_integral_value():
            raise ValueError("钱包余额与配置单位不匹配，无法精确换算为分")
        result[remote] = {"wallet_id":wallets[remote],"date":stamp.date().isoformat(),
                          "balance":int(scaled),"observed_at":stamp.isoformat(timespec="microseconds")}
    if set(result) != set(wallets):
        raise ValueError("部分钱包无返回，整批快照未生成；检查授权及钱包清单")
    return [result[k] for k in sorted(result)]


def schema(node,depth=0):
    if depth>10: return "…"
    if isinstance(node,dict):
        return {str(k):schema(v,depth+1) for k,v in node.items() if re.fullmatch("[A-Za-z_][A-Za-z0-9_]{0,80}",str(k))}
    if isinstance(node,list):
        return [schema(node[0],depth+1)] if node else []
    if node is None: return "null"
    if isinstance(node,bool): return "boolean"
    if isinstance(node,(int,Decimal)): return "number"
    return "string"


def publish(folder,rows):
    directory=Path(folder)/"wallets"
    directory.mkdir(parents=True,exist_ok=True)
    name=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()[:24]
    target=directory/("wallets-"+name+".csv")
    fd,temp_path=tempfile.mkstemp(prefix=".incoming-",dir=str(directory))
    try:
        with os.fdopen(fd,"w",encoding="utf-8",newline="") as output:
            writer=csv.DictWriter(output,fieldnames=["wallet_id","date","balance","observed_at"])
            writer.writeheader()
            writer.writerows(rows)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_path,target)
    finally:
        if os.path.exists(temp_path): os.unlink(temp_path)
    return target


def main():
    parser=argparse.ArgumentParser(description="读取指定巨量共享钱包余额，生成 ERP CSV")
    parser.add_argument("--config",required=True,help="服务器上的账户、钱包和字段映射 JSON")
    output=parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--inspect",action="store_true",help="仅显示响应结构和类型，据此核对可用余额字段")
    output.add_argument("--feed",help="ERP 交换目录（其下的 wallets 目录供 worker 扫描）")
    args=parser.parse_args()
    try:
        config=json.loads(Path(args.config).read_text(encoding="utf-8"))
        tokenfile = os.environ.get("ERP_OCEAN_TOKEN_FILE")
        token = Path(tokenfile).read_text(encoding="ascii").strip() if tokenfile else os.environ.get("OCEANENGINE_ACCESS_TOKEN","")
        data=fetch(config,token)
        if args.inspect:
            print(json.dumps(schema(data),ensure_ascii=False,indent=2))
        else:
            rows=snapshots(config,data,datetime.now(SHANGHAI))
            path=publish(args.feed,rows)
            print("%d 个钱包快照已写入 %s" % (len(rows),path.name))
    except (ValueError,OSError) as exc:
        print(str(exc),file=sys.stderr)
        return 1
    return 0

if __name__=="__main__":
    sys.exit(main())
