"""Optional Redis wakeups only. SQL remains authoritative for work and retries."""
import logging
import os
import re
import socket
import ssl
import time
from urllib.parse import unquote, urlsplit

# Atomic coalescing: one signal per outstanding scan, even with concurrent producers.
ENQUEUE = """
if redis.call('LLEN',KEYS[1]) > 0 then return 0 end
redis.call('RPUSH',KEYS[1],'scan')
redis.call('EXPIRE',KEYS[1],120)
return 1
"""
_RETRY_AT = 0.0


def _response(reader, depth=0):
    line = reader.readline(1024)
    if not line.endswith(b"\r\n"):
        raise ValueError("bad Redis reply")
    tag, value = line[:1], line[1:-2]
    if tag == b"+":
        return value
    if tag == b":":
        return int(value)
    if tag == b"*" and depth == 0:
        if value == b"-1":
            return None
        if value == b"2":
            return [_response(reader,1), _response(reader,1)]
    if tag == b"$" and 0 <= int(value) <= 256:
        n = int(value)
        body = reader.read(n + 2)
        if len(body) == n + 2 and body.endswith(b"\r\n"):
            return body[:-2]
    raise ValueError("unexpected Redis reply")


def _command(conn, reader, *args):
    parts = [str(s).encode() for s in args]
    payload = [b"*%d\r\n" % len(parts)]
    for part in parts:
        payload.extend((b"$%d\r\n" % len(part), part, b"\r\n"))
    conn.sendall(b"".join(payload))
    return _response(reader)


def _exchange(url, wait):
    parsed = urlsplit(url)
    queue = os.getenv("ERP_REDIS_QUEUE", "hexu:reports:wake")
    if (parsed.scheme not in ("redis","rediss") or not parsed.hostname or parsed.query or parsed.fragment
            or parsed.path not in ("","/","/0") or (parsed.username and not parsed.password)
            or not re.fullmatch(r"[a-zA-Z0-9:_-]{1,128}",queue)):
        raise ValueError("invalid Redis settings")
    with socket.create_connection((parsed.hostname, parsed.port or 6379), timeout=0.4) as raw:
        conn = ssl.create_default_context().wrap_socket(raw,server_hostname=parsed.hostname) if parsed.scheme=="rediss" else raw
        with conn, conn.makefile("rb") as reader:
            if parsed.password:
                credentials = [unquote(parsed.password)]
                if parsed.username:
                    credentials.insert(0,unquote(parsed.username))
                if _command(conn,reader,"AUTH",*credentials) != b"OK":
                    raise ValueError("Redis auth failed")
            if wait:
                conn.settimeout(wait+2)
                result = _command(conn,reader,"BLPOP",queue,wait)
                if result is not None and result != [queue.encode(),b"scan"]:
                    raise ValueError("bad wakeup")
                return result is not None
            return _command(conn,reader,"EVAL",ENQUEUE,1,queue) == 1


def _signal(wait=0):
    global _RETRY_AT
    url = os.getenv("ERP_REDIS_URL")
    start = time.monotonic()
    if url and start >= _RETRY_AT:
        try:
            return _exchange(url,wait)
        except (OSError, ValueError, OverflowError, UnicodeError):
            _RETRY_AT = time.monotonic()+30
            # Never include the connection URL, credentials or remote error text.
            logging.warning("报表唤醒队列不可用，继续按数据库定时扫描")
    if wait:
        time.sleep(max(0, wait-(time.monotonic()-start)))
    return False


def after_commit(environ, status):
    if (status != 200 or environ.get("REQUEST_METHOD","").upper()!="POST"
            or not os.getenv("ERP_REDIS_URL")):
        return False
    path = environ.get("PATH_INFO","")
    if path.startswith("/api/ads/") or path in (
        "/api/v1/import", "/api/jobs/import", "/api/jobs/schedule", "/api/jobs/group-schedules",
        "/api/notifications/resolve", "/api/finance-control",
    ) or (path.startswith("/api/jobs/reports/") and path.endswith("/retry")):
        return _signal()
    return False


def wait_for_work(seconds=60):
    if type(seconds) is not int or not 1 <= seconds <= 60:
        raise ValueError("等待时间应为 1 到 60 秒")
    return _signal(seconds)
