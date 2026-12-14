"""Standalone Ocean Engine Marketing API OAuth2 callback & token service."""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from oauth_profile import ACCESS_TOKEN_PATH, REFRESH_TOKEN_PATH, get_profile

_PROFILE = get_profile(os.environ.get("HEXU_OAUTH_PROFILE", "marketing"))
DEFAULT_CONFIG = _PROFILE.config_path
DEFAULT_STATE_DIR = _PROFILE.state_dir
LISTEN_HOST = '127.0.0.1'
LISTEN_PORT = _PROFILE.port
CALLBACK_PATH = _PROFILE.callback_path
API_HOST = _PROFILE.host
PENDING_TTL_SECONDS = 600
MAX_EXPIRES_IN = 315_360_000
MAX_QUERY_LEN = 1536
MAX_PATH_LEN = 2048
HTTP_TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 256 * 1024

_ASCII_TOKEN_RE = re.compile(r'^[!-~]{1,4096}$')
_STATE_RE = re.compile(r'^[0-9a-f]{64}$')
_AUTH_CODE_RE = re.compile(r'^[A-Za-z0-9._~+/=-]{1,512}$')
_APP_ID_RE = re.compile(r'^[0-9]{1,20}$')


class OAuthError(ValueError):
    """Safe error without credentials, URLs, or raw payloads."""


def _now():
    return int(time.time())


def _iso_utc(ts):
    if type(ts) is not int or not 0 <= ts <= 253_402_300_799:
        return None
    return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat().replace('+00:00', 'Z')


def _sha256_hex(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


def _load_config(config_path):
    path = Path(config_path)
    try:
        st = path.lstat()
    except OSError:
        raise OAuthError('未找到或无法读取应用配置') from None
    if not stat.S_ISREG(st.st_mode):
        raise OAuthError('应用配置必须为常规文件')
    if st.st_mode & 0o037:
        raise OAuthError('应用配置文件权限过宽')
    if st.st_uid not in (0, os.geteuid()):
        raise OAuthError('应用配置文件属主无效')
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeDecodeError):
        raise OAuthError('应用配置格式无效') from None
    if not isinstance(raw, dict) or set(raw.keys()) != {'app_id', 'secret'}:
        raise OAuthError('应用配置字段无效')
    raw_app_id = raw['app_id']
    if type(raw_app_id) is int:
        app_id = raw_app_id
    elif isinstance(raw_app_id, str) and _APP_ID_RE.fullmatch(raw_app_id):
        app_id = int(raw_app_id)
    else:
        raise OAuthError('app_id 无效')
    if app_id <= 0:
        raise OAuthError('app_id 无效')
    secret = raw['secret']
    if not isinstance(secret, str) or not _ASCII_TOKEN_RE.fullmatch(secret) or len(secret) > 512:
        raise OAuthError('secret 格式无效')
    return app_id, secret


def _ensure_state_dir(state_dir):
    path = Path(state_dir)
    if path.exists() or path.is_symlink():
        st = path.lstat()
        if not stat.S_ISDIR(st.st_mode):
            raise OAuthError('状态目录无效')
        if st.st_mode & 0o077:
            raise OAuthError('状态目录权限过宽')
        if st.st_uid not in (0, os.geteuid()):
            raise OAuthError('状态目录属主无效')
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)
    return path


def _atomic_write_json(target_path, data):
    parent = target_path.parent
    fd, tmp_name = tempfile.mkstemp(prefix='.tmp-', dir=str(parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _read_private_json(path):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise OAuthError('无法读取状态文件') from None
    if not stat.S_ISREG(st.st_mode) or (st.st_mode & 0o077) or st.st_uid not in (0, os.geteuid()):
        raise OAuthError('状态文件权限或类型异常')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeDecodeError):
        raise OAuthError('状态文件损坏') from None
    return data if isinstance(data, dict) else None


@contextlib.contextmanager
def _state_lock(state_dir):
    root = _ensure_state_dir(state_dir)
    lock_path = root / 'oauth.lock'
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(str(lock_path), flags, 0o600)
    except OSError:
        raise OAuthError('无法打开状态锁文件') from None
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield root
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _post_oceanengine(api_path, payload):
    body_obj = _PROFILE.token_payload(api_path, payload)
    body = json.dumps(body_obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    try:
        with contextlib.closing(http.client.HTTPSConnection(API_HOST, timeout=HTTP_TIMEOUT_SECONDS)) as conn:
            conn.request('POST', api_path, body=body, headers=headers)
            with conn.getresponse() as resp:
                if resp.status != 200:
                    raise OAuthError('上游授权服务返回异常')
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except OAuthError:
        raise
    except (TimeoutError, OSError, http.client.HTTPException):
        raise OAuthError('连接上游授权服务失败') from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise OAuthError('上游响应超出大小限制')
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise OAuthError('上游响应格式无效') from None
    if not isinstance(parsed, dict) or type(parsed.get('code')) is not int or parsed['code'] != 0:
        raise OAuthError('上游授权请求被拒绝')
    data = parsed.get('data')
    if not isinstance(data, dict):
        raise OAuthError('上游返回数据缺失')
    access_token = data.get('access_token')
    refresh_token = data.get('refresh_token')
    expires_in = data.get('expires_in')
    refresh_expires_in = data.get('refresh_token_expires_in')
    if (not isinstance(access_token, str) or not _ASCII_TOKEN_RE.fullmatch(access_token)
            or not isinstance(refresh_token, str) or not _ASCII_TOKEN_RE.fullmatch(refresh_token)):
        raise OAuthError('上游返回的令牌格式无效')
    if (type(expires_in) is not int or not 0 < expires_in <= MAX_EXPIRES_IN
            or type(refresh_expires_in) is not int or not 0 < refresh_expires_in <= MAX_EXPIRES_IN):
        raise OAuthError('上游返回的有效期无效')
    now = _now()
    access_expires_at = now + expires_in
    refresh_expires_at = now + refresh_expires_in
    if _iso_utc(access_expires_at) is None or _iso_utc(refresh_expires_at) is None:
        raise OAuthError('上游返回的有效期超出范围')
    return {
        'access_token': access_token,
        'refresh_token': refresh_token,
        'access_expires_at': access_expires_at,
        'refresh_expires_at': refresh_expires_at,
        'updated_at': _iso_utc(now),
    }


class OAuthService:
    def __init__(self, config_path=DEFAULT_CONFIG, state_dir=DEFAULT_STATE_DIR):
        self.config_path = Path(config_path)
        self.state_dir = Path(state_dir)

    def begin(self):
        app_id, _ = _load_config(self.config_path)
        state = secrets.token_hex(32)
        now = _now()
        pending = {
            'app_id': app_id,
            'state_hash': _sha256_hex(state),
            'expires_at': now + PENDING_TTL_SECONDS,
        }
        with _state_lock(self.state_dir) as root:
            _atomic_write_json(root / 'pending.json', pending)
        return state

    def status(self):
        configured = False
        app_id = None
        try:
            app_id, _ = _load_config(self.config_path)
            configured = True
        except OAuthError:
            pass
        now = _now()
        with _state_lock(self.state_dir) as root:
            try:
                pending = _read_private_json(root / 'pending.json')
            except OAuthError:
                pending = None
            try:
                tokens = _read_private_json(root / 'tokens.json')
            except OAuthError:
                tokens = None
        pending_exp = pending.get('expires_at') if pending else None
        pending_active = bool(
            configured and pending and pending.get('app_id') == app_id
            and _iso_utc(pending_exp) is not None and pending_exp > now
        )
        acc_exp = tokens.get('access_expires_at') if tokens else None
        ref_exp = tokens.get('refresh_expires_at') if tokens else None
        has_tokens = bool(
            configured and tokens and tokens.get('app_id') == app_id
            and isinstance(tokens.get('access_token'), str)
            and isinstance(tokens.get('refresh_token'), str)
            and _iso_utc(acc_exp) is not None and _iso_utc(ref_exp) is not None
        )
        updated_at = tokens.get('updated_at') if has_tokens and isinstance(tokens.get('updated_at'), str) else None
        return {
            'configured': configured,
            'pending': pending_active,
            'pending_expires_at': _iso_utc(pending_exp) if pending_active else None,
            'has_credentials': has_tokens,
            'access_expires_at': _iso_utc(acc_exp) if has_tokens else None,
            'refresh_expires_at': _iso_utc(ref_exp) if has_tokens else None,
            'updated_at': updated_at,
        }

    def handle_callback(self, raw_query):
        if not isinstance(raw_query, str) or len(raw_query) > MAX_QUERY_LEN:
            raise OAuthError('请求参数过长')
        try:
            pairs = parse_qsl(raw_query, keep_blank_values=True, strict_parsing=False, max_num_fields=10)
        except ValueError:
            raise OAuthError('请求参数过多') from None
        params = {}
        for k, v in pairs:
            if k in params:
                raise OAuthError('存在重复参数')
            params[k] = v
        extra_group = {'material_auth_status', 'uid', 'scope'}
        allowed = {'state', 'auth_code', 'app_id'}
        if _PROFILE.name == 'qianchuan':
            allowed = allowed | extra_group
        keys = set(params.keys())
        if not {'state', 'auth_code'} <= keys or not keys <= allowed:
            raise OAuthError('缺少必要参数或包含未确认参数')
        if _PROFILE.name == 'qianchuan':
            present_extra = keys & extra_group
            if present_extra and present_extra != extra_group:
                raise OAuthError('回调扩展参数不完整')
            if present_extra == extra_group:
                if params['material_auth_status'] != '0':
                    raise OAuthError('material_auth_status 无效')
                if not _APP_ID_RE.fullmatch(params['uid']):
                    raise OAuthError('uid 格式无效')
                try:
                    scope_val = json.loads(params['scope'])
                except (ValueError, RecursionError):
                    raise OAuthError('scope 格式无效') from None
                if (not isinstance(scope_val, list) or len(scope_val) != 2
                        or not all(type(x) is int for x in scope_val)
                        or set(scope_val) != {20111100, 200000005}):
                    raise OAuthError('scope 值无效')
        state = params['state']
        auth_code = params['auth_code']
        if not _STATE_RE.fullmatch(state) or not _AUTH_CODE_RE.fullmatch(auth_code):
            raise OAuthError('参数格式无效')
        app_id, secret = _load_config(self.config_path)
        if 'app_id' in params:
            if not _APP_ID_RE.fullmatch(params['app_id']) or int(params['app_id']) != app_id:
                raise OAuthError('app_id 不匹配')

        with _state_lock(self.state_dir) as root:
            pending_path = root / 'pending.json'
            pending = _read_private_json(pending_path)
            if not pending:
                raise OAuthError('不存在待处理的授权请求')
            now = _now()
            expected_hash = pending.get('state_hash')
            expires_at = pending.get('expires_at')
            if (pending.get('app_id') != app_id
                    or type(expires_at) is not int or expires_at <= now
                    or not isinstance(expected_hash, str)
                    or not hmac.compare_digest(_sha256_hex(state), expected_hash)):
                raise OAuthError('授权状态无效或已过期')
            # Only consume pending state after app_id, expiry, and digest all match.
            try:
                pending_path.unlink()
            except OSError:
                raise OAuthError('无法消费待处理授权状态') from None

            token_data = _post_oceanengine(
                ACCESS_TOKEN_PATH,
                {'app_id': app_id, 'secret': secret, 'auth_code': auth_code},
            )
            token_data['app_id'] = app_id
            _atomic_write_json(root / 'tokens.json', token_data)

    def refresh(self):
        app_id, secret = _load_config(self.config_path)
        with _state_lock(self.state_dir) as root:
            tokens_path = root / 'tokens.json'
            tokens = _read_private_json(tokens_path)
            if not tokens or tokens.get('app_id') != app_id:
                raise OAuthError('当前应用尚无可用刷新凭证')
            refresh_token = tokens.get('refresh_token')
            if not isinstance(refresh_token, str) or not _ASCII_TOKEN_RE.fullmatch(refresh_token):
                raise OAuthError('当前刷新凭证无效')
            now = _now()
            if type(tokens.get('refresh_expires_at')) is not int or tokens['refresh_expires_at'] <= now:
                raise OAuthError('刷新凭证已过期，请重新授权')
            new_tokens = _post_oceanengine(
                REFRESH_TOKEN_PATH,
                {'app_id': app_id, 'secret': secret, 'refresh_token': refresh_token},
            )
            new_tokens['app_id'] = app_id
            _atomic_write_json(tokens_path, new_tokens)
        return {
            'access_expires_at': _iso_utc(new_tokens['access_expires_at']),
            'refresh_expires_at': _iso_utc(new_tokens['refresh_expires_at']),
        }


class _QuietHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def make_handler(service):
    class CallbackHandler(BaseHTTPRequestHandler):
        server_version = 'hexu-marketing'
        sys_version = ''

        def log_message(self, format, *args):
            pass

        def log_request(self, code='-', size='-'):
            pass

        def log_error(self, format, *args):
            pass

        def send_error(self, code, message=None, explain=None):
            status = code if isinstance(code, int) and 400 <= code < 600 else 400
            self._send(status, '请求无效')

        def _send(self, status, body, content_type='text/plain; charset=utf-8', extra_headers=()):
            raw = body.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'")
            self.send_header('X-Frame-Options', 'DENY')
            for k, v in extra_headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if not isinstance(self.path, str) or len(self.path) > MAX_PATH_LEN:
                self._send(400, '请求无效')
                return
            try:
                parts = urlsplit(self.path)
            except ValueError:
                self._send(400, '请求无效')
                return
            if parts.path != CALLBACK_PATH:
                self._send(404, '页面不存在')
                return
            if not parts.query:
                self._send(
                    200,
                    '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                    f'<title>授权回调</title><body><p>{_PROFILE.label} 独立授权回调端点正常。'
                    '若已完成授权，请关闭此页面并在本机查看状态。</p></body></html>',
                    content_type='text/html; charset=utf-8',
                )
                return
            try:
                service.handle_callback(parts.query)
            except OAuthError:
                self._send(400, '授权校验或换取失败，请在本机重新发起授权。')
                return
            except Exception:
                self._send(500, '服务处理失败，请稍后重试。')
                return
            self._send(303, '', extra_headers=(('Location', CALLBACK_PATH),))

        def _reject_method(self):
            self._send(405, '请求方法不支持')

        do_POST = do_PUT = do_DELETE = do_HEAD = do_OPTIONS = do_PATCH = _reject_method

    return CallbackHandler


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=f'{_PROFILE.label} 独立授权服务')
    parser.add_argument('--config', default=str(DEFAULT_CONFIG), help='应用配置文件路径')
    parser.add_argument('--state-dir', default=str(DEFAULT_STATE_DIR), help='状态目录路径')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('serve', help='启动本机回调 HTTP 服务')
    sub.add_parser('status', help='查看脱敏授权状态')
    sub.add_parser('begin', help='生成一次性 state 并写入摘要')
    sub.add_parser('refresh', help='手工刷新授权令牌')
    args = parser.parse_args(argv)
    service = OAuthService(args.config, args.state_dir)

    if args.command == 'serve':
        with _QuietHTTPServer((LISTEN_HOST, LISTEN_PORT), make_handler(service)) as httpd:
            httpd.serve_forever()
        return 0
    try:
        if args.command == 'begin':
            print(service.begin())
        elif args.command == 'status':
            print(json.dumps(service.status(), ensure_ascii=False))
        elif args.command == 'refresh':
            print(json.dumps(service.refresh(), ensure_ascii=False))
    except OAuthError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
