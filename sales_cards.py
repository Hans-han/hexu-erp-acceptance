"""Read-only supplement for authorized distribution cards, isolated from ledger totals."""
from contextlib import closing
from pathlib import Path
import sqlite3

import order_snapshot as snapshot
from query_cards import PAGE_SIZE, _card, _col


def _read(path, number, offset):
    target = Path(path)
    if target.is_symlink() or not target.is_file():
        raise ValueError
    uri = target.absolute().as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True)) as source:
        source.execute('PRAGMA trusted_schema=OFF')
        source.row_factory = sqlite3.Row
        meta = source.execute('SELECT format,start,end,observed_at,size,excluded FROM snapshot').fetchone()
        if (not meta or type(meta['excluded']) is not int
                or not 0 <= meta['excluded'] <= snapshot.MAX_ORDERS
                or not 0 <= meta['size'] <= snapshot.MAX_LINES
                or source.execute('SELECT count(*) FROM lines').fetchone()[0] != meta['size']):
            raise ValueError
        columns = snapshot.line_columns(meta['format'])
        _, end = snapshot._window(meta['start'], meta['end'], meta['observed_at'])
        note = f"吉客云修改时间（北京）{meta['start']} 至 {meta['end']}，同步于 {meta['observed_at']}。"
        if snapshot._now() - end > snapshot.STALE_AFTER:
            note += '快照已过期，仅供历史参考。'
        if meta['excluded']:
            note += f"已排除 {meta['excluded']} 单已删除、删除标志不明或资料不全的记录。"
        if number is None:
            count = source.execute('SELECT count(DISTINCT order_no) FROM lines').fetchone()[0]
            return count, [], note
        count = source.execute('SELECT count(*) FROM lines WHERE order_no=?', (number,)).fetchone()[0]
        rows = source.execute('SELECT ' + columns +
                              ' FROM lines WHERE order_no=? ORDER BY ordered_at DESC,line_id LIMIT ? OFFSET ?',
                              (number, PAGE_SIZE, offset))
        return count, [snapshot._checked_row(dict(r)) for r in rows], note


def extend(db, path, answer, card):
    """Only called after the authenticated business_query service approves this principal."""
    query = card['query']
    offset = query['offset']
    overview = query['tool'] == 'get_overview'
    number = None if overview else query['args']['order_no']
    if not overview:
        # An empty later page does not mean the order is absent from the ERP ledger.
        if not number or card['rows'] or db.execute('SELECT 1 FROM tr_orders WHERE order_no=? LIMIT 1',
                                                    (number,)).fetchone():
            return answer
    try:
        count, rows, note = _read(path, number, offset)
    except (ValueError, OSError, sqlite3.Error, TypeError, OverflowError):
        warning = '吉客云只读销售单暂不可用，无法核对该来源。'
        card['note'] += warning
        return answer + '\n' + warning
    if overview:
        card['metrics'][0][0] = 'ERP 台账累计订单'
        card['metrics'].insert(1, ['吉客云只读销售单', f'{count:,} 单'])
        card['source'] = 'ERP 分销台账 · 吉客云只读销售单'
        card['note'] += '以下团次及金额均来自 ERP 台账。' + note + '销售单按订单号去重，含取消状态，两个来源不合并。'
        return ('ERP 分销台账（全期）\n' + answer + f'\n吉客云只读销售单 {count:,} 单，按订单号去重，含取消状态，未并入台账。' + note)
    if not count:
        message = 'ERP 台账和吉客云当前同步范围内均未查到该完整订单号。' + note
        card['note'] = message
        return message
    columns = [_col('order_no','销售单号'), _col('goods_name','商品'), _col('sku','货号'),
               _col('ordered_at','下单时间（北京）'), _col('status','来源状态码'),
               _col('qty','数量','number'), _col('sale_cents','商品销售金额','cents'),
               _col('allocated_cents','分摊后金额','cents'), _col('amount_cents','终端销售金额','cents')]
    message = f'ERP 台账未查到该单。吉客云只读销售单 {number} 共 {count} 行商品明细。三种金额分别核对，不相加，不作为收款凭证。' + note
    card.update(_card('吉客云销售单明细', '吉客云只读销售单', message, 'find_order',
                      {'order_no':number}, offset, card['filters'],
                      [['商品明细', f'{count:,} 行']], columns, rows, count))
    return message
