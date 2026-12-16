"""Maintain a single-owner read-only inventory snapshot from complete pages.

There is deliberately no unbounded network query here. An operator supplies
the verified initialization once. Incremental scans never replace the catalog
with a single page or interpret a missing row as a deletion.
"""
import argparse
import jackyun_api
from contextlib import contextmanager
import datetime as dt
import fcntl
import hashlib
import json
from decimal import Decimal
import os
from pathlib import Path
import re
import subprocess
import sys
from jackyun_report import (BJ_TZ, METHOD, TIME_FORMAT, TEXT_KEYS, MAX_FILE_BYTES,
                            _parse_qty, _write_atomic, load_report, publish)

PAGE_SIZE = 100
MAX_PAGES = 20
MAX_ITEMS = 15000
HOT_BATCH_SIZE = 15
HOT_BATCHES = 5
_FAILED_SOURCE = '库存定向查询失败，请检查服务、授权和额度'
_FAILED_PAGE = '库存定向返回满页或分页不完整，未采用本轮复核结果'
_FAILED_FORMAT = '库存定向返回范围或格式异常，未采用本轮复核结果'
_PARTIAL_MATCH = '部分库存未返回或货主、仓库、商品、数量未匹配'
_PARTIAL_ROTATION = '本轮已达条码上限，其余条码下轮继续复核'


def now():
    return dt.datetime.now(BJ_TZ).replace(microsecond=0)


def ts(value):
    if not isinstance(value, str) or len(value) != 19:
        raise ValueError('需要北京时间')
    return dt.datetime.strptime(value, TIME_FORMAT).replace(tzinfo=BJ_TZ)


_DETAIL_QUANTITIES = ('lockedQuantity', 'reserveQuantity')


def _optional_quantity(raw):
    """Keep reported zeroes separate from fields missing on older snapshots."""
    if raw is None:
        return None
    if type(raw) is int:
        return _parse_qty(raw)
    if isinstance(raw, Decimal):
        if not raw.is_finite():
            raise ValueError('库存数量格式无效')
        _, digits, exp = raw.as_tuple()
        if max(1, len(digits) + exp) > 16 or max(0, -exp) > 16:
            raise ValueError('库存数量超出有效范围')
        text = format(raw, 'f')
    elif type(raw) in (str, float):
        text = str(raw).strip()
        if not text:
            return None
        if not re.fullmatch(r'-?[0-9]{1,16}(?:[.][0-9]{1,16})?', text):
            raise ValueError('库存数量格式无效')
        text = format(Decimal(text), 'f')
    else:
        raise ValueError('库存数量格式无效')
    int_part, _, fraction = text.partition('.')
    return text if fraction.strip('0') else _parse_qty(int(int_part))


def normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError('明细格式无效')
    row = {}
    for key in ('quantityId', 'ownerId', 'warehouseId', 'skuId'):
        v = raw.get(key)
        if type(v) not in (int, str) or not re.fullmatch('[0-9]{1,32}', str(v)):
            raise ValueError('缺少稳定的库存或归属编号')
        row[key] = str(v)
    for key in (*TEXT_KEYS, 'unitName', 'ownerName'):
        v = raw.get(key)
        if v is None:
            v = ''
        if not isinstance(v, str) or len(v) > 512:
            raise ValueError('库存文字无效')
        row[key] = ''.join(c if c.isprintable() else ' ' for c in v).strip()
    if not row['ownerName'] or raw.get('useQuantity') is None:
        raise ValueError('缺少货主或正品可用量')
    row['useQuantity'] = _parse_qty(raw['useQuantity'])
    row['currentQuantity'] = _optional_quantity(raw.get('currentQuantity'))
    for key in _DETAIL_QUANTITIES:
        qty = _optional_quantity(raw.get(key))
        if qty is not None:
            row[key] = qty
    return row


def dimension(row):
    return row['ownerId'], row['warehouseId'], row['skuId']


def _validate_hot_check(check, rows, observed):
    if not isinstance(check, dict) or check.get('state') not in ('complete', 'partial', 'failed'):
        raise ValueError('库存复核状态无效')
    attempted = ts(check.get('attempted_at'))
    if not observed <= attempted <= now():
        raise ValueError('库存复核时间无效')
    total, checked, count, cursor = (check.get(key) for key in
                                    ('total_barcodes', 'checked_barcodes', 'checked_rows', 'cursor'))
    ids = check.get('verified_ids')
    if (any(type(n) is not int for n in (total, checked, count, cursor))
            or not 0 <= checked <= total <= len(rows) or not 0 <= cursor < max(1, total)
            or not checked <= count <= HOT_BATCHES * (PAGE_SIZE - 1)
            or checked > HOT_BATCH_SIZE * HOT_BATCHES
            or not isinstance(ids, list) or len(ids) != count or any(type(i) is not str for i in ids)
            or len(set(ids)) != count):
        raise ValueError('库存复核条数无效')
    verified = set(ids)
    codes = {r['skuBarcode'] for r in rows if r['quantityId'] in verified}
    eligible = {r['quantityId'] for r in rows if r['skuBarcode'] and ',' not in r['skuBarcode']
                and r['currentQuantity'] is not None and r.get('lockedQuantity') is not None}
    if (not verified <= eligible or not checked <= len(codes) <= min(total, HOT_BATCH_SIZE * HOT_BATCHES)
            or (check['state'] == 'failed' and count)
            or (check['state'] == 'complete') != (total == checked)):
        raise ValueError('库存复核范围无效')
    reasons = {'complete': ('',), 'partial': (_PARTIAL_MATCH, _PARTIAL_ROTATION),
               'failed': (_FAILED_SOURCE, _FAILED_PAGE, _FAILED_FORMAT)}
    if check.get('reason') not in reasons[check['state']]:
        raise ValueError('库存复核原因无效')
    last = check.get('last_success_at')
    history = check.get('last_verified_at')
    if (not isinstance(history, dict) or not history.keys() <= eligible
            or any(not isinstance(v, str) for v in history.values())
            or (last is not None and ts(last) > attempted)
            or (verified and last != check['attempted_at'])
            or any(history.get(i) != check['attempted_at'] for i in verified)
            or any(last is None or ts(stamp) > ts(last) for stamp in set(history.values()))):
        raise ValueError('库存复核历史无效')
    clean = dict(state=check['state'], attempted_at=check['attempted_at'], total_barcodes=total,
                 checked_barcodes=checked, checked_rows=count, verified_ids=sorted(ids), cursor=cursor,
                 reason=check['reason'], last_success_at=last, last_verified_at=history.copy())
    if 'fill_cursor' in check:
        offset = check['fill_cursor']
        if type(offset) is not int or not 0 <= offset < len(rows):
            raise ValueError('库存锁定量补查位置无效')
        clean['fill_cursor'] = offset
    return clean


def validate_catalog(obj):
    if not isinstance(obj, dict) or obj.get('kind') != 'inventory':
        raise ValueError('库存快照类型无效')
    start, end, observed = (ts(obj.get(k)) for k in ('start', 'end', 'observed_at'))
    items, changed = obj.get('rows'), obj.get('changed')
    if not start <= end <= observed <= now() or not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        raise ValueError('快照时间或记录数量无效')
    if type(changed) != int or not 0 <= changed <= len(items):
        raise ValueError('变动数无效')
    rows = [normalize(r) for r in items]
    if len({(r['ownerId'], r['ownerName']) for r in rows}) != 1:
        raise ValueError('货主不一致')
    if len({r['quantityId'] for r in rows}) != len(rows) or len({dimension(r) for r in rows}) != len(rows):
        raise ValueError('发现重复库存记录')
    clean = dict(kind='inventory', start=obj['start'], end=obj['end'], observed_at=obj['observed_at'],
                 changed=changed, rows=rows)
    if 'hot_check' in obj:
        clean['hot_check'] = _validate_hot_check(obj['hot_check'], rows, observed)
    return clean


def enrich_existing(snapshot, rows):
    """Attach per-row details only. A targeted lookup never advances the incremental cursor."""
    copy = validate_catalog(snapshot)
    if not isinstance(rows, list) or len(rows) > MAX_ITEMS:
        raise ValueError("补充库存列表无效")
    id_keys = ("ownerId", "warehouseId", "skuId", "skuBarcode", "warehouseCode", "ownerName", "goodsNo", "unitName")
    by_id = {row["quantityId"]: row for row in copy["rows"]}
    seen = set()
    for raw in rows:
        item = normalize(raw)
        qid = item["quantityId"]
        if qid in seen:
            raise ValueError("同一批次重复库存记录")
        seen.add(qid)
        old = by_id.get(qid)
        if old is None or any(old.get(k) != item.get(k) for k in id_keys):
            continue
        if old["currentQuantity"] is None or item["currentQuantity"] is None:
            continue
        if old["useQuantity"] != item["useQuantity"] or Decimal(old["currentQuantity"]) != Decimal(item["currentQuantity"]):
            continue
        for k in _DETAIL_QUANTITIES:
            if item.get(k) is None:
                old.pop(k, None)
            else:
                old[k] = item[k]
    return validate_catalog(copy)


class _LookupError(ValueError):
    """Fixed safe messages only. Never store vendor output or subprocess errors."""


def _hot_page(reply, barcodes):
    """Never interpret truncated or unrelated rows as a completed lookup."""
    if not isinstance(reply, dict) or str(reply.get('code')) != '200':
        raise _LookupError(_FAILED_SOURCE)
    result = reply.get('result')
    data = result.get('data') if isinstance(result, dict) else None
    items = data.get('goodsStockQuantity') if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) >= PAGE_SIZE:
        raise _LookupError(_FAILED_PAGE)
    for level in (result, data):
        total = level.get('totalResults')
        if total is not None and str(total) != str(len(items)):
            raise _LookupError(_FAILED_PAGE)
        if str(level.get('hasNext', '')).lower() in ('1', 'true'):
            raise _LookupError(_FAILED_PAGE)
    if any(not isinstance(r, dict) or r.get('skuBarcode') not in barcodes for r in items):
        raise _LookupError(_FAILED_FORMAT)
    return items


def apply_hot_rows(snapshot, rows, *, verified=None):
    """Update availability and locks together without advancing the incremental cursor."""
    copy = validate_catalog(snapshot)
    if not isinstance(rows, list) or len(rows) > HOT_BATCHES * PAGE_SIZE:
        raise ValueError("补充库存列表无效")
    id_keys = ("ownerId", "warehouseId", "skuId", "skuBarcode", "warehouseCode", "ownerName", "goodsNo", "unitName")
    by_id = {row["quantityId"]: row for row in copy["rows"]}
    seen = set()
    for raw in rows:
        item = normalize(raw)
        qid = item["quantityId"]
        if qid in seen:
            raise ValueError("同一批次重复库存记录")
        seen.add(qid)
        old = by_id.get(qid)
        if old is None or any(old.get(k) != item.get(k) for k in id_keys):
            continue
        if old["currentQuantity"] is None or item["currentQuantity"] is None:
            continue
        if not item["skuBarcode"] or "," in item["skuBarcode"] or item.get("lockedQuantity") is None:
            continue
        if Decimal(old["currentQuantity"]) != Decimal(item["currentQuantity"]):
            continue
        if verified is not None:
            verified.add(qid)
        old["useQuantity"] = item["useQuantity"]
        for k in _DETAIL_QUANTITIES:
            if item.get(k) is None:
                old.pop(k, None)
            else:
                old[k] = item[k]
    return validate_catalog(copy)


def _fill_missing_locks(snapshot, fetch, active, batches):
    """Use spare whole batches only. Enrichment confers no allocation rights."""
    rows, check = snapshot['rows'], snapshot['hot_check']
    missing = {r['quantityId'] for r in rows
               if r['currentQuantity'] == r['useQuantity'] == 0 and r.get('lockedQuantity') is None}
    # merge_snapshot preserves existing row order. Rotate through that stable list,
    # not a shrinking list of missing rows. Advance even on empty or bad replies.
    positions = {}
    for step in range(len(rows)):
        index = (check['fill_cursor'] + step) % len(rows)
        row = rows[index]
        code = row['skuBarcode']
        if row['quantityId'] in missing and code and ',' not in code and code not in active:
            positions.setdefault(code, index)
            if len(positions) == batches * HOT_BATCH_SIZE:
                break
    codes = list(positions)
    for offset in range(0, len(codes), HOT_BATCH_SIZE):
        batch = codes[offset:offset + HOT_BATCH_SIZE]
        snapshot['hot_check']['fill_cursor'] = (positions[batch[-1]] + 1) % len(rows)
        try:
            reply = fetch(dict(skuBarcode=','.join(batch), pageIndex=0, pageSize=PAGE_SIZE))
            additions = [r for r in _hot_page(reply, batch) if str(r.get('quantityId')) in missing]
            if additions:
                snapshot = apply_hot_rows(snapshot, additions)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, OverflowError, RecursionError):
            print('零库存锁定量补查未完成，已保留增量和活跃条码复核结果', file=sys.stderr)
            break
    return snapshot


def hot_refresh(snapshot, fetch, *, previous=None, retain_on_error=False, fill_missing=False):
    """Recheck at most 75 active barcodes. Only exact matches from this run can be allocated."""
    baseline = validate_catalog(snapshot)
    previous = previous or baseline
    prev_check = previous.get('hot_check', {})
    old_rows = {r['quantityId']: r for r in previous['rows']}
    history = prev_check.get('last_verified_at', {}).copy()
    candidates = {}
    expected_ids = {}
    for row in baseline['rows']:
        barcode = row['skuBarcode']
        changed = old_rows.get(row['quantityId']) != row
        if changed:
            history.pop(row['quantityId'], None)
        if not barcode or ',' in barcode or not (row['useQuantity'] or row['currentQuantity']):
            continue
        rank = 0 if changed else 1 if row['useQuantity'] > 0 else 2
        candidates[barcode] = min(rank, candidates.get(barcode, 2))
        expected_ids.setdefault(barcode, set()).add(row['quantityId'])

    # Prioritize recent changes and positive availability. Walk the entire
    # stable barcode order for the rest, even when changing locks alter rank.
    ordered = sorted(candidates)
    total = len(ordered)
    limit = HOT_BATCH_SIZE * HOT_BATCHES
    cursor = prev_check.get('cursor', 0)
    next_offset = cursor % total if total > limit else 0
    rotation = ordered[next_offset:] + ordered[:next_offset]
    codes = sorted((code for code in rotation if candidates[code] < 2),
                   key=candidates.get)[:HOT_BATCH_SIZE]
    priority = set(codes)
    for code in rotation:
        next_offset = (next_offset + 1) % total
        if code not in priority:
            codes.append(code)
        if len(codes) == limit:
            break

    rows, verified = [], set()
    attempted_at = now().strftime(TIME_FORMAT)
    try:
        for offset in range(0, len(codes), HOT_BATCH_SIZE):
            batch = codes[offset:offset + HOT_BATCH_SIZE]
            reply = fetch(dict(skuBarcode=','.join(batch), pageIndex=0, pageSize=PAGE_SIZE))
            rows.extend(_hot_page(reply, batch))
        updated = apply_hot_rows(baseline, rows, verified=verified) if rows else baseline
        checked = sum(expected_ids[code].issubset(verified) for code in codes)
        state = 'complete' if checked == total else 'partial'
        reason = '' if state == 'complete' else _PARTIAL_MATCH if checked < len(codes) else _PARTIAL_ROTATION
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        if not retain_on_error:
            raise
        updated, verified, checked, state = baseline, set(), 0, 'failed'
        reason = _FAILED_SOURCE if isinstance(exc, (OSError, subprocess.SubprocessError)) else _FAILED_FORMAT
        if isinstance(exc, _LookupError):
            reason = str(exc)
    history.update(dict.fromkeys(verified, attempted_at))
    updated['hot_check'] = dict(state=state, attempted_at=attempted_at, total_barcodes=total,
                                checked_barcodes=checked, checked_rows=len(verified),
                                verified_ids=sorted(verified), cursor=next_offset, reason=reason,
                                last_success_at=attempted_at if verified else prev_check.get('last_success_at'),
                                last_verified_at=history)
    if fill_missing:
        updated['hot_check']['fill_cursor'] = prev_check.get('fill_cursor', 0) % len(updated['rows'])
        spare = HOT_BATCHES - (len(codes) + HOT_BATCH_SIZE - 1) // HOT_BATCH_SIZE
        if spare > 0 and state != 'failed':
            updated = _fill_missing_locks(updated, fetch, candidates, spare)
    return updated


def merge_snapshot(previous, batch):
    start, end = batch['start'], batch['end']
    if previous is None:
        if start != end:
            raise ValueError('初始水位应为初始化开始时间')
        init_start, merged = start, {}
    else:
        prev = validate_catalog(previous)
        if not ts(prev['start']) <= ts(start) <= ts(prev['end']) < ts(end) <= ts(start) + dt.timedelta(days=1):
            raise ValueError('增量时间不连续或超出范围')
        init_start = prev['start']
        merged = {r['quantityId']: r for r in prev['rows']}
    seen, changed = set(), 0
    for raw in batch['rows']:
        row = normalize(raw)
        key = row['quantityId']
        if key in seen:
            raise ValueError('批次内主键重复')
        seen.add(key)
        old = merged.get(key)
        if old and (dimension(row) != dimension(old) or row['ownerName'] != old['ownerName']
                    or (old['unitName'] and row['unitName'] != old['unitName'])):
            raise ValueError('同一记录的归属或单位变化')
        if old != row:
            merged[key] = row
            changed += 1
    return validate_catalog(dict(kind='inventory', start=init_start, end=end, observed_at=batch['observed_at'],
                                 rows=list(merged.values()), changed=changed))


class PagingError(ValueError):
    """Only fixed messages and counts are suitable for the service log."""


class Pending(PagingError):
    """A complete increment is not yet available; do not publish."""


def _encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def _save_progress(path, prev, end, rows, total):
    # A private continuation is never a publishable inventory file.
    part = dict(base=hashlib.sha256(_encode(prev)).hexdigest(), end=end, rows=rows, total=total)
    part['checksum'] = hashlib.sha256(_encode(part)).hexdigest()
    payload = _encode(part)
    if len(payload) > MAX_FILE_BYTES or path.is_symlink():
        raise PagingError('库存续传文件超限或路径异常，已保留旧快照')
    _write_atomic(path, payload)


def _resume(path, prev, latest):
    if path.is_symlink():
        raise PagingError('库存续传文件路径异常，已保留旧快照')
    if not path.exists():
        return None
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError
        state = json.loads(raw)
        if not isinstance(state, dict) or state.pop('checksum', '') != hashlib.sha256(_encode(state)).hexdigest():
            raise ValueError
        if state['base'] != hashlib.sha256(_encode(prev)).hexdigest():
            path.unlink()
            return None
        rows = state['rows']
        if (not ts(prev['end']) < ts(state['end']) <= latest or not isinstance(rows, list)
                or (state['total'] is not None and type(state['total']) is not int)
                or not 0 < len(rows) <= MAX_ITEMS or len(rows) % PAGE_SIZE):
            raise ValueError
        return state
    except (KeyError, ValueError, TypeError, RecursionError):
        path.unlink(missing_ok=True)
        raise PagingError('库存续传记录已失效，保留旧快照，下轮重新读取') from None


def refresh(previous, fetch, *, progress=None):
    prev = validate_catalog(previous)
    last = ts(prev['end'])
    start = max(ts(prev['start']), last - dt.timedelta(minutes=2))
    latest = min(now() - dt.timedelta(seconds=60), start + dt.timedelta(hours=23))
    if latest <= last:
        return prev
    state = _resume(progress, prev, latest) if progress is not None else None
    end = ts(state['end']) if state else latest
    remaining = MAX_PAGES
    splits = 0

    def read(index):
        nonlocal remaining, total
        if not remaining:
            raise PagingError('库存查询已达本轮上限，保留旧快照')
        remaining -= 1
        reply = fetch(dict(gmtModifiedStart=batch['start'], gmtModifiedEnd=batch['end'],
                           pageIndex=index, pageSize=PAGE_SIZE))
        if not isinstance(reply, dict) or str(reply.get('code')) != '200':
            raise PagingError('库存查询未成功，请检查接口授权和额度')
        result = reply.get('result')
        data = result.get('data') if isinstance(result, dict) else None
        items = data.get('goodsStockQuantity') if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) > PAGE_SIZE:
            raise PagingError('库存列表或分页结构无效，保留旧快照')
        for source in (result, data):
            if len(items) < PAGE_SIZE and str(source.get('hasNext', '')).lower() in ('true', '1'):
                raise PagingError('库存短页仍有后续记录，保留旧快照')
            reported = source.get('totalResults')
            if reported is None:
                continue
            if not re.fullmatch('[0-9]{1,8}', str(reported)) or int(reported) > MAX_ITEMS:
                raise PagingError('库存分页总数无效或超过上限，保留旧快照')
            if total is not None and int(reported) != total:
                raise PagingError('库存分页总数变化，保留旧快照')
            total = int(reported)
        if total is not None and len(items) != min(PAGE_SIZE, max(0, total - index * PAGE_SIZE)):
            raise PagingError('库存页长度与总数不符，保留旧快照')
        return [normalize(r) for r in items]

    while True:
        batch = dict(start=start.strftime(TIME_FORMAT), end=end.strftime(TIME_FORMAT),
                     rows=state['rows'] if state else [])
        rows = batch['rows']
        total = state['total'] if state else None
        index = len(rows) // PAGE_SIZE
        if state:
            # The upstream pages are offsets, so never continue blindly after a timer gap.
            try:
                for anchor in sorted({0, index - 1}):
                    if read(anchor) != rows[anchor * PAGE_SIZE:(anchor + 1) * PAGE_SIZE]:
                        raise PagingError('库存分页在续传期间发生变化，保留旧快照，下轮重查')
            except PagingError:
                progress.unlink(missing_ok=True)
                raise
        # Only a declared total can justify shortening a fresh query up front.
        # Without it, read strictly in order and keep the exact window for the
        # next run. A full final page alone never proves completeness.
        while remaining:
            page = read(index)
            if (not state and index == 0 and splits < 2 and remaining > 0
                    and total is not None and total >= (remaining + 1) * PAGE_SIZE
                    and end - last > dt.timedelta(seconds=1)):
                end = last + dt.timedelta(seconds=int((end - last).total_seconds()) // 2)
                splits += 1
                break
            rows.extend(page)
            if len(rows) > MAX_ITEMS:
                raise PagingError('库存增量超出目录上限，保留旧快照')
            if len(page) < PAGE_SIZE:
                if total is not None and len(rows) != total:
                    raise PagingError('库存分页不一致，保留旧快照')
                batch['observed_at'] = now().strftime(TIME_FORMAT)
                return merge_snapshot(prev, batch)
            index += 1
        else:
            if progress is None:
                raise PagingError('库存增量分页未完成，保留原快照')
            # Validate the prefix against ownership and identity before staging it.
            merge_snapshot(prev, dict(batch, observed_at=now().strftime(TIME_FORMAT)))
            _save_progress(progress, prev, batch['end'], rows, total)
            raise Pending(f'库存分页未完成，已暂存 {len(rows)} 条，保留旧快照，下轮续查')


@contextmanager
def snapshot_lock(path, *, updating=False):
    """Lock the dedicated directory, whose inode survives atomic file replacements."""
    try:
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        raise ValueError('库存快照目录不可用') from None
    try:
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if updating else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('库存正在同步或确认，请稍后重试') from None
        yield
    finally:
        os.close(fd)


def run(args, *, verify_active=False):
    expiry = ts(args.until)
    if now() > expiry:
        print('库存查询授权期已结束，保留上次快照')
        return 'expired'
    path = Path(args.catalog)
    with snapshot_lock(path, updating=True):
        return _sync(args, path, expiry, verify_active)


def _sync(args, path, expiry, verify_active):
    prev = load_report(path)
    credentials = json.loads((Path(os.environ['CREDENTIALS_DIRECTORY']) / 'app.json').read_text())
    env = dict(HOME='/nonexistent', LANG='C.UTF-8', PATH='/usr/bin:/bin',
               JKY_APP_KEY=credentials['app_key'], JKY_APP_SECRET=credentials['app_secret'])
    if not env['JKY_APP_KEY'] or not env['JKY_APP_SECRET']:
        raise ValueError('缺少库存凭证')

    def fetch(params):
        if now() > expiry:
            raise ValueError('已到截止时间')
        if not args.cli:
            return jackyun_api.call(METHOD, params, credentials)
        p = subprocess.run([args.cli, 'api', 'call', '--method', METHOD, '--json', json.dumps(params)],
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=35, check=True)
        if len(p.stdout) > 24000000:
            raise ValueError('响应过大')
        return json.loads(p.stdout, parse_float=Decimal)

    progress = path.with_name('.' + path.name + '.pending')
    try:
        result = refresh(prev, fetch, progress=progress)
    except Pending as exc:
        print(str(exc), '当前库存截至', prev['end'], file=sys.stderr)
        return 'pending'
    except ValueError:
        # An invalid continuation or changed source must never replay a bad prefix.
        if not progress.is_symlink():
            progress.unlink(missing_ok=True)
        raise
    if result['end'] != prev['end']:
        # Never expose a new watermark with old locks while the lookup is pending.
        if verify_active or 'hot_check' in prev:
            verified = hot_refresh(result, fetch, previous=prev, retain_on_error=True, fill_missing=True)
            if verified['hot_check']['state'] == 'failed':
                print('库存定向复核未完成，已保留本轮增量', file=sys.stderr)
            else:
                print('库存定向复核更新', sum(a != b for a, b in zip(result['rows'], verified['rows'])), '条')
            result = verified
        if not publish(path, result, group_read=True):
            raise ValueError('库存快照未发布')
        progress.unlink(missing_ok=True)
    print('inventory through', result['end'], 'rows', len(result['rows']), 'changed', result['changed'])
    checked = result.get('hot_check', {}).get('state')
    if result['end'] == prev['end'] and checked == 'complete':
        return 'recent'
    return checked if checked in ('complete', 'partial') else 'unverified'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='按修改时间增量查询库存，优先复核活跃条码，剩余批次补查零库存锁定量。需已有完整初始快照。')
    parser.add_argument('--catalog', required=True)
    parser.add_argument('--cli', help='仅指定本地程序时使用 CLI，默认直接调用吉客云 HTTPS API')
    parser.add_argument('--until', required=True)
    try:
        args = parser.parse_args()
        if os.environ.get('ERP_JKY_REFRESH_REPORT') == '1':
            from stock_refresh import track
            track(args.catalog, lambda: run(args, verify_active=True))
        else:
            run(args, verify_active=True)
    except PagingError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print('库存增量未发布，请检查调用额度、授权和数据完整性', type(exc).__name__, file=sys.stderr)
        raise SystemExit(1)
