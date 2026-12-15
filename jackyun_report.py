"""Bounded modification-time Jackyun stock detail report (read-only)."""
import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from jackyun_sync import read_page

METHOD, TIME_FORMAT = 'erp.stockquantity.get', '%Y-%m-%d %H:%M:%S'
BJ_TZ = dt.timezone(dt.timedelta(hours=8))
PAGE_SIZE, DEFAULT_MAX_PAGES, HARD_MAX_PAGES = 50, 1, 20
MAX_ROWS, MAX_FILE_BYTES = HARD_MAX_PAGES * PAGE_SIZE, 12 * 1024 * 1024
TEXT_KEYS = ('warehouseCode', 'warehouseName', 'skuBarcode', 'goodsNo', 'goodsName', 'skuName')
NON_EMPTY_KEYS = {'warehouseCode', 'skuBarcode'}


def _validate_window(start, end):
    try:
        if not (isinstance(start, str) and isinstance(end, str) and len(start) == len(end) == 19):
            raise ValueError
        s_dt, e_dt = (dt.datetime.strptime(v, TIME_FORMAT).replace(tzinfo=BJ_TZ) for v in (start, end))
    except ValueError:
        raise ValueError('时间格式必须为 YYYY-MM-DD HH:MM:SS') from None
    if e_dt <= s_dt or e_dt - s_dt > dt.timedelta(days=1):
        raise ValueError('时间区间无效，须在1天内且结束晚于开始')
    if e_dt > dt.datetime.now(BJ_TZ):
        raise ValueError('时间区间不得晚于当前北京时间')

    return e_dt


def _parse_qty(value):
    if isinstance(value, str) and re.fullmatch(r'-?[0-9]{1,16}(?:[.]0{1,16})?', value):
        value = int(value.partition('.')[0])
    if isinstance(value, Decimal) and value.is_finite() and abs(value) < 2**53 and value == value.to_integral_value():
        value = int(value)
    if value is None or (type(value) is int and abs(value) < 2**53):
        return value
    raise ValueError('库存数量必须为整数或 null')


def _normalize_rows(items, rows, seen, from_upstream):
    for raw in items:
        if not isinstance(raw, dict):
            raise ValueError('库存明细记录格式无效')
        row = {}
        for key in TEXT_KEYS:
            val = raw.get(key)
            if val is None and key not in NON_EMPTY_KEYS:
                val = ''
            if not isinstance(val, str) or len(val)>256 or not val.isprintable():
                raise ValueError('库存明细字段无效')
            val = val.strip()
            if key in NON_EMPTY_KEYS and not val:
                raise ValueError('库存明细字段缺失、空值或类型无效')
            row[key] = val
        if not from_upstream and 'useQuantity' not in raw:
            raise ValueError('库存明细字段不完整')
        row['useQuantity'] = _parse_qty(raw.get('useQuantity'))
        dup_key = (row['warehouseCode'], row['skuBarcode'])
        if dup_key in seen:
            raise ValueError('存在重复仓库条码记录')
        seen.add(dup_key)
        rows.append(row)


def collect(start, end, fetch, max_pages=DEFAULT_MAX_PAGES):
    _validate_window(start, end)
    if type(max_pages) is not int or not 1 <= max_pages <= HARD_MAX_PAGES:
        raise ValueError('最大页数须为 1 到 20 的整数')
    rows, seen = [], set()
    for page_index in range(max_pages):
        resp = fetch({'gmtModifiedStart': start, 'gmtModifiedEnd': end, 'pageIndex': page_index, 'pageSize': PAGE_SIZE})
        if not isinstance(resp, dict) or str(resp.get('code')) != '200':
            raise ValueError('吉客云未返回成功状态，请核实账套、接口订阅、授权与额度')
        result = resp.get('result')
        data = result.get('data') if isinstance(result, dict) else None
        items = data.get('goodsStockQuantity') if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) > PAGE_SIZE:
            raise ValueError('上游响应结构或分页数量无效')
        _normalize_rows(items, rows, seen, from_upstream=True)
        if len(items) < PAGE_SIZE:
            break
    else:
        raise ValueError('结果可能未完，已达到最大页数限制')
    return {'start': start, 'end': end, 'observed_at': dt.datetime.now(BJ_TZ).isoformat(timespec='seconds'), 'rows': rows}


def _validate_report(report):
    if not isinstance(report, dict) or not {'start', 'end', 'observed_at', 'rows'} <= report.keys():
        raise ValueError('报告结构无效')
    if report.get('kind') == 'inventory':
        from inventory_catalog import validate_catalog
        return validate_catalog(report)
    if 'kind' in report:
        raise ValueError('不支持的报告类型')
    end = _validate_window(report['start'], report['end'])
    observed_at, raw_rows = report['observed_at'], report['rows']
    if not isinstance(observed_at, str) or not observed_at.strip() or not isinstance(raw_rows, list) or len(raw_rows) > MAX_ROWS:
        raise ValueError('报告元数据或明细行无效')
    try:
        observed = dt.datetime.fromisoformat(observed_at)
        if observed.utcoffset() != dt.timedelta(hours=8) or not end <= observed <= dt.datetime.now(BJ_TZ):
            raise ValueError
    except ValueError:
        raise ValueError('采集时间无效') from None
    rows = []
    _normalize_rows(raw_rows, rows, set(), from_upstream=False)
    return {'start': report['start'], 'end': report['end'], 'observed_at': observed_at, 'rows': rows}


def load_report(path):
    target = Path(path)
    if not str(path).strip() or target.is_symlink():
        raise ValueError('报告路径无效')
    try:
        with open(target, 'rb') as f:
            raw = f.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError('本地报告文件超过大小限制')
        data = json.loads(raw.decode('utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ValueError('读取或解析本地报告失败') from None
    return _validate_report(data)


def publish(path, report, *, group_read=False):
    clean = _validate_report(report)
    formatting = {'separators': (',', ':')} if clean.get('kind') == 'inventory' else {'indent': 2}
    payload = json.dumps(clean, ensure_ascii=False, **formatting).encode('utf-8')
    target = Path(path)
    if len(payload) > MAX_FILE_BYTES or not str(path).strip() or target.is_symlink():
        raise ValueError('报告体积或路径无效')
    if not clean['rows']:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(target, payload, group_read=group_read)
    return True


def _write_atomic(target, payload, *, group_read=False):
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix='.jackyun_report_', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as f:
            os.fchmod(f.fileno(), 0o640 if group_read else 0o600)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description='读取吉客云限定修改时间库存明细（只读）')
    parser.add_argument('--cli', default='jky-cli')
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--max-pages', type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument('--output')
    args = parser.parse_args(argv)
    try:
        report = collect(args.start, args.end, lambda p: read_page(args.cli, p, method=METHOD), max_pages=args.max_pages)
        if args.output is not None and not publish(args.output, report):
            print('区间没有变动记录，未发布，已有明细保持原样')
        print(f"rows={len(report['rows'])} start={report['start']} end={report['end']}")
        return 0
    except (ValueError, OSError, RecursionError):
        print('未更新库存明细，请检查时间、CLI 授权、接口订阅、额度、分页限制及文件配置', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
