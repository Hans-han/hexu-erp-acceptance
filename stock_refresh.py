"""A fixed local signal, never a browser-supplied command, credential or SKU.

The scheduler runs its existing isolated inventory service. Only that service
can write a receipt next to the catalog. The web role can only touch the signal.
"""
import json
import os
from pathlib import Path
import stat
import time

from jackyun_report import _write_atomic

COOLDOWN = 90
START_TIMEOUT = 45
RUN_TIMEOUT = 810
_FINAL = {'complete', 'partial', 'failed', 'pending', 'expired', 'recent', 'unverified'}


def _receipt(catalog):
    path = Path(catalog)
    return path.with_name('.' + path.name + '.refresh.json')


def track(catalog, collect):
    """Report success only after the catalog has been published and closed."""
    path = _receipt(catalog)
    start = time.time_ns()

    def report(state):
        record = dict(start=start, at=time.time_ns(), state=state)
        _write_atomic(path, json.dumps(record).encode(), group_read=True)

    report('running')
    try:
        state = collect()
    except Exception:
        report('failed')
        raise
    report(state if state in _FINAL else 'failed')


def _read_receipt(path):
    try:
        with path.open('rb') as f:
            data = json.loads(f.read(1024))
    except FileNotFoundError:
        return None
    if (not isinstance(data, dict) or type(data.get('at')) is not int
            or type(data.get('start')) is not int or not 0 < data['start'] <= data['at']
            or data.get('state') not in (*_FINAL, 'running')):
        raise ValueError('库存刷新回执无效')
    return data


def status(*, request=False):
    # POSTs run in the server's BEGIN IMMEDIATE transaction, so concurrent
    # workers see the previous signal before attempting another refresh.
    signal = Path(os.environ['ERP_JKY_REFRESH_SIGNAL'])
    info = signal.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('库存刷新通道不可用')
    requested = info.st_mtime_ns if info.st_size else 0
    receipt = _read_receipt(_receipt(os.environ['ERP_JKY_INVENTORY_FILE']))
    now = time.time_ns()
    state = 'idle'
    if receipt and receipt['state'] == 'running' and now - receipt['start'] < RUN_TIMEOUT * 10**9:
        return dict(state='running')
    # An overlapping scheduled run can satisfy the request. The service is
    # single-instance and may coalesce a signal while it is already running.
    if requested and (not receipt or receipt['at'] < requested):
        state = 'queued' if now - requested < START_TIMEOUT * 10**9 else 'failed'
    elif receipt:
        state = receipt['state'] if receipt['state'] != 'running' else 'failed'
    latest = max(requested, receipt['at'] if receipt else 0)
    remaining = max(0, COOLDOWN - (now - latest) // 10**9)
    if request and not remaining and state != 'queued':
        # Closing this write wakes the systemd path unit. The worker never
        # interprets the file contents. A GET cannot initiate a collection.
        fd = os.open(signal, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(b'1')
        return dict(state='queued')
    return dict(state=state, retry_after=remaining)
