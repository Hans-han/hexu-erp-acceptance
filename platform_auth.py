"""Credential checks only. No business writes or user-supplied RPC methods."""
import datetime as dt
import http.client
import json
import re
import time
from urllib.parse import urlsplit

import jackyun_center
from sync_cycle import SHANGHAI

CHANNELS = {'jackyun_auth': '吉客云共享授权', 'ocean_mcp': '巨量引擎 MCP 授权'}
HOSTS = {'open.oceanengine.com', 'api.oceanengine.com', 'mcp.oceanengine.com'}
VERSIONS = ('2025-06-18', '2025-03-26', '2025-11-25')
LIMIT = 1024 * 1024


class CenterError(ValueError):
    pass


def validate(cfg):
    if set(cfg) != {'channel'} or cfg['channel'] not in CHANNELS:
        raise CenterError('授权通道不接受业务参数')


def mcp_config(secret):
    obj = json.loads(secret)
    if not isinstance(obj, dict):
        raise ValueError
    if 'mcpServers' in obj:
        servers = obj['mcpServers']
        if not isinstance(servers, dict) or len(servers) != 1:
            raise ValueError
        obj = next(iter(servers.values()))
    if not isinstance(obj, dict) or 'command' in obj:
        raise ValueError
    url = obj.get('url', obj.get('serverUrl'))
    if not isinstance(url, str) or not re.fullmatch(r'[!-~]+', url) or '\\' in url:
        raise ValueError
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc not in HOSTS or p.fragment or not p.path.startswith('/') or p.path.startswith('//'):
        raise ValueError
    headers = obj.get('headers', {})
    if not isinstance(headers, dict):
        raise ValueError
    for name, val in headers.items():
        if (name.lower() not in ('authorization', 'x-api-key', 'api-key', 'access-token')
                or not isinstance(val, str) or not re.fullmatch(r'[ -~]{1,5000}', val) or not val.strip()):
            raise ValueError
    if not headers and not p.query and len(p.path) < 24:
        raise ValueError
    return p.netloc, p.path + ('?' + p.query if p.query else ''), headers


def validate_secret(channel, secret):
    if channel == 'jackyun_auth':
        jackyun_center.validate_secret(secret)
    else:
        mcp_config(secret)


def decode_response(response, rpc_id, deadline):
    if response.status in (401, 403):
        raise CenterError('巨量 MCP 拒绝授权，请重新选择业务账户并更新凭证')
    if rpc_id is None and response.status in (200, 202, 204):
        return {}
    if response.status != 200:
        raise CenterError('巨量 MCP 未接受请求，请核对官方配置')
    if response.getheader('Content-Type', '').lower().startswith('text/event-stream'):
        remaining, parts = LIMIT, []
        while remaining and time.monotonic() < deadline:
            line = response.readline(remaining + 1)
            remaining -= len(line)
            if not line or remaining < 0:
                break
            if line.startswith(b'data:'):
                parts.append(line[5:].strip())
            if not line.strip() and parts:
                obj = json.loads(b'\n'.join(parts))
                if obj.get('id') == rpc_id:
                    return obj
                parts.clear()
        raise ValueError
    raw = response.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError
    return json.loads(raw)


def open_session(secret, *, budget=25, request_timeout=8, transport=None):
    host, target, auth = mcp_config(secret)
    headers = {**auth, 'Content-Type':'application/json', 'Accept':'application/json, text/event-stream'}
    deadline = time.monotonic() + budget

    def post(method, params, rpc_id=None):
        body = dict(jsonrpc='2.0', method=method, params=params)
        if rpc_id is not None:
            body['id'] = rpc_id
        timeout = min(request_timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError
        conn = (transport or http.client.HTTPSConnection)(host, timeout=timeout)
        try:
            conn.request('POST', target, json.dumps(body), headers)
            with conn.getresponse() as response:
                obj = decode_response(response, rpc_id, deadline)
                if rpc_id is None:
                    return
                if (obj.get('jsonrpc') != '2.0' or obj.get('id') != rpc_id or 'error' in obj
                        or not isinstance(obj.get('result'), dict)):
                    raise CenterError('巨量 MCP 未返回有效结果，请检查工具授权')
                session = response.getheader('Mcp-Session-Id')
                if method == 'initialize' and session:
                    if not re.fullmatch(r'[!-~]{1,1024}', session):
                        raise ValueError
                    headers['Mcp-Session-Id'] = session
                return obj['result']
        finally:
            conn.close()

    result = post('initialize', dict(protocolVersion=VERSIONS[0], capabilities={},
                  clientInfo=dict(name='hexu-erp', version='1')), 1)
    if result.get('protocolVersion') not in VERSIONS or 'tools' not in result.get('capabilities', {}):
        raise CenterError('巨量 MCP 协议不兼容或未开放工具列表')
    headers['MCP-Protocol-Version'] = result['protocolVersion']
    post('notifications/initialized', {})
    return post


def discover(secret):
    post = open_session(secret)
    page = post('tools/list', {}, 2)
    tools = page.get('tools')
    if not isinstance(tools, list) or not tools or not all(isinstance(t.get('name'), str) and t['name'] for t in tools):
        raise CenterError('未发现有效 MCP 工具，请检查授权')
    return {'tools': len(tools)}


def run(db, config, secret, action, day):
    validate(config)
    if action != 'test' or not secret or db.in_transaction:
        raise CenterError('仅允许配置凭证后手动测试')
    try:
        if config['channel'] == 'ocean_mcp':
            return discover(secret)
        end = dt.datetime.now(SHANGHAI).replace(microsecond=0)
        start = end - dt.timedelta(minutes=2)
        reply = jackyun_center._reader(secret)('erp.stockquantity.get', dict(
            pageIndex=0, pageSize=1, gmtModifiedStart=start.isoformat(' '), gmtModifiedEnd=end.isoformat(' ')))
        rows = reply['result']['data']['goodsStockQuantity']
        if str(reply['code']) != '200' or not isinstance(rows, list) or len(rows) > 1:
            raise ValueError
        return {'requests':1, 'read':len(rows)}
    except CenterError:
        raise
    except Exception:
        raise CenterError('授权测试失败，请核对凭证、平台权限、返回格式与网络') from None
