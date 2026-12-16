"""Direct Jackyun API for the five scheduled read methods of our self-built app.

Gateway and signing reference:
https://open.jackyun.com/developer/refactored/document.html?alias=outsystem_openplat
https://open.jackyun.com/developer/refactored/document.html?alias=create_testtool

Collectors own the credential lifetime, paging, company scope and projection to
approved fields. Never expose this transport or the raw response to clients.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import http.client
import json
from urllib.parse import urlencode


HOST = 'open.jackyun.com'
PATH = '/open/openapi/do'
BEIJING = timezone(timedelta(hours=8))
STOCK = 'erp.stockquantity.get'
SALES = 'oms.trade.fullinfoget'
# Maximum records and bytes per page, matching the existing collection jobs.
LIMITS = {
    STOCK: (100, 24_000_000),
    SALES: (200, 24_000_000),
    'fin-fbs.unitbalance.get': (50, 8_000_000),
    'fin-fbs.billinfo.allpayablelist': (50, 8_000_000),
    'fin-fbs.billtranssale.listreceivablespay': (50, 8_000_000),
}


class UpstreamNullError(OSError):
    """The known financial service error, without the vendor diagnostics."""


def _check_scope(method, params):
    if type(method) is not str or method not in LIMITS or type(params) is not dict:
        raise ValueError('吉客云查询范围无效')
    size, index = params.get('pageSize'), params.get('pageIndex')
    if type(index) is not int or index < 0 or type(size) is not int or not 1 <= size <= LIMITS[method][0]:
        raise ValueError('吉客云分页范围无效')
    if method == STOCK:
        # No unfiltered stock requests after the initial inventory snapshot.
        codes = params.get('skuBarcode')
        if not (params.get('gmtModifiedStart') and params.get('gmtModifiedEnd')):
            if not isinstance(codes, str) or not all(x.strip() for x in codes.split(',')) or codes.count(',') >= 15:
                raise ValueError('库存仅可按修改时间或指定条码查询')
    elif method == SALES:
        from order_snapshot import FIELDS
        # The sales endpoint can also return recipient, phone and address data.
        fields = params.get('fields')
        allowed = FIELDS + (('shopId',) if params.get('shopIds') else ())
        if (not params.get('startModified') or not params.get('endModified') or
                not isinstance(fields, str) or not set(fields.split(',')) <= set(allowed)):
            raise ValueError('销售单查询必须限定修改时间和授权字段')
    elif not params.get('companyIds' if method == 'fin-fbs.unitbalance.get' else 'companyId'):
        raise ValueError('财务查询须指定公司')


def _sign(fields, secret):
    # The vendor requires the lowercase UTF-8 string before URL encoding.
    material = ''.join(key + fields[key] for key in sorted(fields))
    return hashlib.md5((secret + material + secret).lower().encode('utf-8')).hexdigest()


def _body(method, params, app):
    if type(app) is not dict or not all(
            type(app.get(k)) is str and app[k].strip() and app[k].isprintable()
            for k in ('app_key', 'app_secret')):
        raise ValueError('吉客云应用凭证无效')
    fields = dict(method=method, appkey=app['app_key'], version='v1.0', contenttype='json',
                  timestamp=datetime.now(BEIJING).strftime('%Y-%m-%d %H:%M:%S'),
                  bizcontent=json.dumps(params, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
    fields['sign'] = _sign(fields, app['app_secret'])
    return urlencode(fields).encode('ascii')


def _reject_constant(_):
    raise ValueError('吉客云响应数值无效')


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('吉客云响应存在重复字段')
    return result


def call(method, params, app, timeout=35):
    """Send one request. No redirects, environment proxies, retries or CLI fallback."""
    _check_scope(method, params)
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError('吉客云请求超时参数无效')
    try:
        body = _body(method, params, app)
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError('吉客云请求参数或应用凭证无效') from None
    limit = LIMITS[method][1]
    headers = {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
               'Accept': 'application/json', 'Accept-Encoding': 'identity'}
    try:
        with closing(http.client.HTTPSConnection(HOST, timeout=timeout)) as conn:
            conn.request('POST', PATH, body=body, headers=headers)
            with closing(conn.getresponse()) as response:
                if response.status != 200 or response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                    raise OSError()
                raw = response.read(limit + 1)
                length = response.getheader('Content-Length')
                if length is not None and length != str(len(raw)):
                    raise OSError()
    except (OSError, http.client.HTTPException, ValueError):
        # Transport exceptions can contain server-provided text and partial bodies.
        raise OSError('吉客云接口请求失败') from None
    if not raw or len(raw) > limit:
        raise ValueError('吉客云响应为空或过大')
    try:
        payload = json.loads(raw.decode('utf-8'), parse_float=Decimal,
                             parse_constant=_reject_constant, object_pairs_hook=_unique)
    except (ValueError, RecursionError, ArithmeticError):
        raise ValueError('吉客云响应格式无效') from None
    if type(payload) is not dict:
        raise ValueError('吉客云响应结构无效')
    if payload.get('code') not in (200, '200'):
        if (len(raw) <= 65_536 and payload.get('subCode') == '0030099009'
                and isinstance(payload.get('msg'), str) and '空指针' in payload['msg']):
            raise UpstreamNullError('吉客云上游查询异常')
        raise OSError('吉客云查询未成功')
    if type(payload.get('result')) is not dict:
        raise ValueError('吉客云响应缺少业务结果')
    return payload
