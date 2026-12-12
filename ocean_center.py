"""Manual Ocean Engine connection checks and single-channel ERP imports.

OAuth endpoint: oceanengine/ad_open_sdk_go, api/api_oauth2_advertiser_get.go.
The upstream API requires access_token in the OAuth query. Never log the request,
response, exception text, URL, remote identifiers or balances from this module.
"""
import json
import re
import sqlite3
from urllib.parse import urlencode
from urllib.request import Request, build_opener

import ads
import advertiser_sync
import jobs
import oceanengine_sync
import wallet_sync


AUTH_ENDPOINT = "https://api.oceanengine.com/open_api/oauth2/advertiser/get/"
CHANNELS = ("spend", "qianchuan_spend", "account_balance", "wallet")


class CenterError(ValueError):
    """Only constant, user-safe descriptions are permitted here."""


def _check(valid):
    if not valid:
        raise CenterError("巨量配置项、账户范围或字段映射不正确，请参照对应渠道的模板")


def _keys(obj, required, optional=()):
    _check(isinstance(obj, dict) and set(required) <= set(obj) <= set(required) | set(optional))


def _name(value):
    _check(isinstance(value, str) and 1 <= len(value) <= 160 and value.strip() == value
           and value.isprintable() and not any(c in value for c in ("/","\\",":","..","?","#","%")))


def _field(name):
    _check(isinstance(name,str) and len(name)<=160 and
           (name=="." or re.fullmatch(r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*",name)))
    _check(not set(name.lower().split(".")) & {"url","token","access_token","secret","password","path"})


def _mapping(obj, required, optional=()):
    _keys(obj, (*required,"unit"), optional)
    _check(obj["unit"] in ("yuan","fen"))
    for key in set(obj)-{"unit","filtering","fields"}:
        _field(obj[key])


def _advertiser_config(cfg):
    _keys(cfg, ("channel","accounts"), ("qianchuan_spend","qianchuan_balance","advertiser_balance"))
    accounts = cfg["accounts"]
    _check(isinstance(accounts,list) and 1 <= len(accounts) <= 2000)
    needed, ids, wallets = set(), set(), set()
    for item in accounts:
        _keys(item, ("id","product","balance_endpoint"), ("wallet",))
        account = wallet_sync.numeric_id(item["id"])
        _check(account not in ids)
        ids.add(account)
        _name(item["product"])
        source = item["balance_endpoint"]
        _check(source in ("qianchuan","advertiser"))
        if item.get("wallet") is not None:
            _name(item["wallet"])
        if cfg["channel"]=="qianchuan_spend":
            if source=="qianchuan":
                needed.add("qianchuan_spend")
        elif item.get("wallet") is not None:
            _check(item["wallet"] not in wallets)
            wallets.add(item["wallet"])
            needed.add(source+"_balance")
    _check(needed and needed <= set(cfg))
    for key in ("qianchuan_balance","advertiser_balance"):
        if key in cfg:
            _mapping(cfg[key], ("records","balance"), ("account_id",))
    if "qianchuan_spend" in cfg:
        mapping = cfg["qianchuan_spend"]
        _mapping(mapping, ("records","fields","spend","eligible"), ("date","account_id","filtering"))
        fields = mapping["fields"]
        _check(isinstance(fields,list) and 1 <= len(fields) <= 100)
        for field in fields:
            _field(field)
        filters = mapping.get("filtering",{})
        _keys(filters, (), ("marketing_goal","order_platform","marketing_scene","smart_bid_type",
                            "status","aweme_ids","campaign_scene"))
        for name, value in filters.items():
            if name == "aweme_ids":
                _check(isinstance(value,list) and len(value)<=100)
                for entry in value:
                    wallet_sync.numeric_id(entry)
            else:
                _check(isinstance(value,str) and re.fullmatch(r"[A-Z0-9_]{1,80}",value))


def validate(config):
    _check(isinstance(config,dict) and config.get("channel") in CHANNELS)
    channel = config["channel"]
    try:
        if channel=="spend":
            _keys(config, ("channel","agent_id","account_ids","eligible_field","unit"))
            wallet_sync.numeric_id(config["agent_id"])
            ids = config["account_ids"]
            _check(isinstance(ids,list) and 1<=len(ids)<=5000)
            _check(len({wallet_sync.numeric_id(i) for i in ids})==len(ids))
            _check(config["eligible_field"] in oceanengine_sync.ELIGIBLE_FIELDS and config["unit"] in ("fen","yuan"))
        elif channel=="wallet":
            _keys(config, ("channel","account_id","account_type","wallets","mapping"))
            wallet_sync.validate_scope(config)
            for value in config["wallets"].values():
                _name(value)
            _mapping(config["mapping"], ("records","wallet_id","available_balance"))
        else:
            _advertiser_config(config)
    except (ValueError,TypeError,KeyError):
        raise CenterError("巨量配置项、账户范围或字段映射不正确，请参照对应渠道的模板") from None
    return config


def _test(secret):
    req = Request(AUTH_ENDPOINT+"?"+urlencode({"access_token":secret}),
                  headers={"Accept":"application/json","Cache-Control":"no-store"})
    with build_opener(wallet_sync.NoRedirect()).open(req,timeout=20) as response:
        if response.getcode() != 200:
            raise CenterError("巨量授权接口未成功响应，请检查令牌和开放权限")
        raw = response.read(wallet_sync.MAX_BODY+1)
    if len(raw)>wallet_sync.MAX_BODY:
        raise CenterError("巨量授权响应过大，请缩小授权范围")
    result = json.loads(raw)
    if not isinstance(result,dict) or type(result.get("code")) is not int or result["code"] != 0:
        raise CenterError("巨量未确认授权，请检查令牌有效期和应用权限")
    entries = result["data"]["list"]
    if not isinstance(entries,list):
        raise CenterError("巨量授权响应格式不匹配")
    valid = set()
    for row in entries:
        if row.get("is_valid",True) is not True:
            continue
        account = row.get("account_id") or row.get("advertiser_id") or row.get("account_string_id")
        valid.add(wallet_sync.numeric_id(account))
    if not valid:
        raise CenterError("巨量未返回有效授权账户，请核对账号授权范围")
    return {"authorized_accounts":len(valid)}


def _read(cfg, secret, day):
    channel = cfg["channel"]
    if channel=="spend":
        return oceanengine_sync.collect(str(cfg["agent_id"]),secret,[str(i) for i in cfg["account_ids"]],
                                        day,cfg["eligible_field"],unit=cfg["unit"])
    if channel=="wallet":
        records = wallet_sync.fetch(cfg,secret)
        return wallet_sync.snapshots(cfg,records,jobs.now())
    mode = "spend" if channel=="qianchuan_spend" else "balance"
    return advertiser_sync.collect(cfg,mode,secret,day)


def _apply(db, channel, rows, day, commit):
    if channel=="spend":
        result = oceanengine_sync.apply_snapshot(db,rows,day,apply=commit)
        return {"rows":result["count"], "duplicate":result["summary"]["duplicate"]}
    if channel!="wallet":
        mode = "spend" if channel=="qianchuan_spend" else "balance"
        advertiser_sync.apply_rows(db,rows,mode,apply=commit)
        return {"rows":len(rows)}
    db.execute("BEGIN IMMEDIATE")
    try:
        results = [ads.wallet_snapshot(db,row) for row in rows]
        counts = {"rows":len(rows),"stale":sum(bool(r.get("stale")) for r in results),
                  "duplicate":sum(bool(r.get("duplicate")) for r in results)}
        if commit:
            db.commit()
        return counts
    finally:
        if db.in_transaction:
            db.rollback()


def run(db,config,secret,action,day):
    """Finish network reads before starting a short write or rolled-back preview."""
    validate(config)
    if not isinstance(secret,str) or not re.fullmatch(r"[!-~]{1,5000}",secret):
        raise CenterError("请配置有效的巨量访问令牌")
    if action not in ("test","preview","sync"):
        raise CenterError("不支持的巨量操作")
    if db.in_transaction:
        raise CenterError("已有数据库事务，请稍后重试")
    if action!="test" and config["channel"] in ("spend","qianchuan_spend"):
        try:
            valid_day = ads.asday(day) <= jobs.now().date()
        except ValueError:
            valid_day = False
        if not valid_day:
            raise CenterError("消耗采集日期无效或晚于今天")
    try:
        if action=="test":
            return _test(secret)
        rows = _read(config,secret,day)
    except CenterError:
        raise
    except OSError:
        raise CenterError("巨量请求未成功，请检查网络、服务状态和应用授权") from None
    except Exception:
        raise CenterError("无法核验巨量返回数据，请检查接口权限、账户范围、指标与单位") from None
    try:
        return _apply(db,config["channel"],rows,day,action=="sync")
    except sqlite3.OperationalError:
        raise CenterError("巨量入库未完成，请检查数据库状态后重试") from None
    except Exception:
        raise CenterError("巨量整批未入账，请检查本地账户归属、钱包、期间与数据冲突") from None
