"""Connection-center bridge to the three read-only Jackyun adapters.

config = {"channel": "jackyun" | "stock" | "supplier", "mapping": {...}}
secret is empty (operator configured CLI) or a JSON string with app_key and
app_secret. Official CLI credential variables are lowercase, see
https://open.jackyun.com/developer/jkyuncli/index.html .
"""
import datetime as dt
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from urllib.parse import urlsplit

import jackyun_sync as orders
import jobs
import stock_sync as stock
import supplier_sync as supplier


class CenterError(ValueError):
    """Operator-safe error. Never interpolate upstream data, command lines or credentials."""


def _credentials(secret):
    if secret == '':
        return {}
    if isinstance(secret, str) and len(secret) <= 4096:
        try:
            values = json.loads(secret)
        except (ValueError, RecursionError):
            values = None
        if (isinstance(values, dict) and set(values) == {'app_key','app_secret'}
                and all(isinstance(v, str) and 0 < len(v) <= 1024 and v.isprintable()
                        and v.strip() == v for v in values.values())):
            return values
    raise CenterError('吉客云凭证须留空或填写包含 app_key 和 app_secret 的 JSON 对象')


def validate_secret(secret):
    _credentials(secret)


def _safe_mapping(value, depth=0):
    if depth > 12:
        raise CenterError('吉客云配置嵌套过深')
    if isinstance(value, dict):
        for name, item in value.items():
            if not isinstance(name, str):
                raise CenterError('配置字段名无效')
            if name == 'official_doc' and depth in (2,3) and 'method' in value and isinstance(item, str):
                # This reference is only validated, never fetched.
                url = urlsplit(item)
                if (url.scheme != 'https' or url.netloc not in ('open.jackyun.com','www.jackyun.com')
                        or url.path in ('','/') or '..' in url.path or '\\' in item):
                    raise CenterError('应付原单文档须使用吉客云官方 HTTPS 地址')
                continue
            normalized = re.sub(r'[^a-z0-9]', '', name.lower())
            if normalized in {'cli','path','file','binary','command','executable','url','endpoint',
                              'host','proxy','token','accesstoken','secret','appkey','appsecret',
                              'password','authorization','apikey','accesskey','accesssecret','credential'}:
                raise CenterError('业务配置不能指定命令、路径、网络地址或凭证')
            _safe_mapping(name, depth+1)
            _safe_mapping(item, depth+1)
    elif isinstance(value, list):
        for item in value:
            _safe_mapping(item, depth+1)
    elif isinstance(value, str):
        if (not value.isprintable() or '://' in value or '\\' in value or value.startswith(('/','~','--'))
                or '../' in value or re.match(r'^[a-zA-Z]:/', value)):
            raise CenterError('吉客云映射含无效路径、地址或控制字符')
    elif value is not None and type(value) not in (bool,int):
        raise CenterError('不支持此配置字段类型')


def _stock_mapping(mapping):
    response = mapping['response']
    required = {'code','success','records','warehouseCode','skuBarcode','available'}
    if not required <= set(response) <= required | {'total'}:
        raise CenterError('库存回执映射缺少必要字段或含未知字段')
    for key, value in response.items():
        if key != 'success':
            orders.field({}, value, optional=True)
        else:
            orders.id_text(value)
    items = mapping['items']
    if not isinstance(items,list) or not 1 <= len(items) <= 2000:
        raise CenterError('库存映射须配置 1 至 2000 项')
    remote, local = set(), set()
    fields = ('warehouseCode','skuBarcode','sku','warehouse','owner')
    for item in items:
        if set(item) != set(fields):
            raise CenterError('库存映射字段不完整')
        ids = tuple(orders.id_text(item[k]) for k in fields)
        if ids[:2] in remote or ids[2:] in local:
            raise CenterError('库存映射存在重复仓库条码或 ERP 库存键')
        remote.add(ids[:2])
        local.add(ids[2:])


def validate(config):
    try:
        if not isinstance(config,dict) or set(config) != {'channel','mapping'}:
            raise CenterError('吉客云配置须包含且仅包含 channel、mapping')
        channel, mapping = config['channel'], config['mapping']
        if channel not in ('jackyun','stock','supplier') or not isinstance(mapping,dict):
            raise CenterError('请选择吉客云订单、代发库存或应付原单，并提供映射对象')
        _safe_mapping(mapping)
        orders.id_text(mapping['tenant'])
        if channel == 'jackyun':
            if set(mapping) != {'tenant','response','order','line','groups','warehouses','statuses',
                                'status_dates','prices','currency'}:
                raise CenterError('订单映射缺少必要字段或含未知字段')
            orders.validate(mapping)
        elif channel == 'stock' and set(mapping) == {'tenant','response','items'}:
            _stock_mapping(mapping)
        elif channel == 'supplier' and set(mapping) == {'tenant','sources'}:
            if not isinstance(mapping['sources'],list) or not 1 <= len(mapping['sources']) <= 12:
                raise CenterError('应付数据源须配置 1 至 12 项')
            for source in mapping['sources']:
                supplier.validate_source(source)
        else:
            raise CenterError('请使用对应通道的完整吉客云映射对象')
    except CenterError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        raise CenterError('吉客云映射无效，请检查字段路径、状态、币种和只读方法') from None
    return config


def _reader(secret):
    credentials = _credentials(secret)
    binary = os.environ.get('ERP_JKY_CLI') or shutil.which('jky-cli')
    if not binary or not Path(binary).is_absolute() or not Path(binary).is_file() or not os.access(binary, os.X_OK):
        raise CenterError('未找到可执行的吉客云官方 CLI，请由运维安装或设置 ERP_JKY_CLI 绝对路径')
    # Never mutate os.environ in a multithreaded web process or pass secrets on argv.
    env = {key:os.environ[key] for key in ('HOME','PATH','LANG','LC_ALL','USER','XDG_CONFIG_HOME',
                                         'app_key','app_secret') if key in os.environ}
    env.update(credentials)
    if bool(env.get('app_key')) != bool(env.get('app_secret')):
        raise CenterError('运维配置的吉客云环境凭证不完整')
    deadline = time.monotonic()+90

    def read(method, params):
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise CenterError('吉客云读取超时，请改用后台分段同步')
        try:
            process = subprocess.run([binary,'api','call','--method',method,'--json',
                                      json.dumps(params,ensure_ascii=False)], env=env,
                                     stdin=subprocess.DEVNULL, capture_output=True, check=False,
                                     timeout=min(remaining,30))
        except (OSError,subprocess.SubprocessError):
            raise CenterError('吉客云 CLI 启动失败或请求超时') from None
        if process.returncode or len(process.stdout)>24*1024*1024:
            raise CenterError('吉客云 CLI 读取失败，请检查凭证、权限和网络')
        try:
            return json.loads(process.stdout, parse_float=Decimal)
        except (ValueError,RecursionError):
            raise CenterError('吉客云回执不是有效 JSON') from None

    return read


class _FirstPage(Exception):
    """Stop collection after a single read-only probe, without posting any data."""


def _probe(reply, mapping, channel):
    if channel == 'stock':
        # Reuse the exact warehouse/barcode and available-quantity checks without a second call.
        first = dict(mapping, items=mapping['items'][:1])
        return len(stock.collect(first, lambda req: reply))
    response = mapping['sources'][0]['response'] if channel == 'supplier' else mapping['response']
    if str(orders.field(reply,response['code'])) != str(response['success']):
        raise CenterError('吉客云未返回成功码，请检查授权、方法订阅及请求参数')
    rows = orders.field(reply, response['orders' if channel=='jackyun' else 'records'])
    if not isinstance(rows,list) or len(rows) > 100:
        raise CenterError('吉客云首屏记录格式或分页异常')
    if 'total' in response:
        count = orders.whole(orders.field(reply,response['total']))
        if count < len(rows) or (not rows and count):
            raise CenterError('吉客云首屏列表与总数不一致')
    return len(rows)


def run(db, config, secret, action, day):
    """Probe the first source, roll back a full preview, or atomically post one day."""
    if action not in ('test','preview','sync') or db.in_transaction:
        raise CenterError('吉客云操作无效或数据库连接已有事务')
    if not isinstance(day,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day):
        raise CenterError('请指定有效的业务日期')
    try:
        dt.date.fromisoformat(day)
    except ValueError:
        raise CenterError('请指定有效的业务日期') from None
    validate(config)
    channel, mapping = config['channel'],config['mapping']
    read = _reader(secret)
    apply = action=='sync'
    result = dict(read=0, inserted=0, updated=0, unchanged=0, pending=0, requests=0, applied=False)

    def fetch(method, params):
        reply = read(method, params)
        result['requests'] += 1
        if channel == 'jackyun':
            response = mapping['response']
            if (str(orders.field(reply,response['code'])) == str(response['success'])
                    and orders.field(reply,response['total'],optional=True) is None):
                raise CenterError('销售单缺少分页总数，请核对 hasTotal=1 和 totalResults 映射。仅凭 scrollId 无法确认完整性，已停止入账')
        if action=='test':
            result['read'] = _probe(reply,mapping,channel)
            raise _FirstPage
        return reply

    start,end = day+' 00:00:00',day+' 23:59:59'
    try:
        if channel=='jackyun':
            rows = orders.collect(mapping,start,end,100,lambda req:fetch(orders.METHOD,req))
            stats = orders.import_window(db,rows,apply)
            for key in ('inserted','updated','unchanged','pending'):
                result[key] = stats.get(key,0)
        elif channel=='stock':
            rows = stock.collect(mapping,lambda req:fetch(stock.METHOD,req))
            # Count newly recorded snapshots, including legitimate zero stock.
            db.execute('BEGIN IMMEDIATE')
            try:
                for row in rows:
                    outcome = jobs.partner_stock(db,row)
                    result['unchanged' if outcome and outcome.get('duplicate') else 'inserted'] += 1
                if apply:
                    db.commit()
                else:
                    db.rollback()
            except BaseException:
                db.rollback()
                raise
        else:
            rows = supplier.collect(mapping,start,end,100,fetch)
            stats = supplier.import_window(db,rows,apply)
            result.update(inserted=stats['new_versions'], unchanged=stats['duplicates'])
        result.update(read=len(rows),applied=apply)
    except _FirstPage:
        return result
    except CenterError:
        raise
    except sqlite3.Error:
        raise CenterError('吉客云入账未完成，请核对会计期间、审批要求及数据库状态') from None
    except (TypeError,ValueError,KeyError,AttributeError,RecursionError,ArithmeticError):
        raise CenterError('吉客云数据校验未通过，请核对映射、分页、币种及本地档案') from None
    return result
