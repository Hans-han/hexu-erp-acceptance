"""Fixed-rate agency preview terms. Independent of ledger settlement policies."""
import re
from datetime import datetime

from ads import SHANGHAI, asday

_PRODUCT = '巨量千川'
NO_CONTRACT = '未找到覆盖该客户、产品、账户和激励期的有效返点合同'
_COLS = (
    'id', 'client', 'company_id', 'product', 'account_id',
    'start_date', 'end_date', 'customer_bps', 'reference',
    'created_by', 'created_at', 'void_by', 'void_at', 'void_reason',
)
_SQL_COLS = ', '.join(_COLS)
_INSERT_COLS = ', '.join(_COLS[1:])
_ACCT_RE = re.compile(r'[0-9]{1,32}')
_CREATE_REQ = {'action', 'client', 'product', 'account_id', 'start_date', 'end_date', 'customer_bps', 'reference'}
_VOID_REQ = {'action', 'id', 'reason'}


def _now_bj() -> str:
    return datetime.now(SHANGHAI).isoformat(timespec='seconds')


def _check_text(val, label: str) -> str:
    if not isinstance(val, str) or len(val) > 300 or not val.isprintable() or not val.strip():
        raise ValueError(f'{label}必须为1-300字且不含控制符的非空字符串')
    return val.strip()


def _check_int(val, label: str, lo: int, hi: int) -> int:
    if type(val) is not int or not (lo <= val <= hi):
        raise ValueError(f'{label}必须为{lo}到{hi}之间的整数')
    return val


def _check_account_id(val) -> str:
    if not isinstance(val, str):
        raise ValueError('账户ID必须为字符串')
    if val != '' and not _ACCT_RE.fullmatch(val):
        raise ValueError('账户ID非空时必须为1-32位数字串')
    return val


def _check_product(val) -> str:
    prod = _check_text(val, '产品')
    if prod != _PRODUCT:
        raise ValueError(f'产品固定为{_PRODUCT}')
    return prod


def _actor_name(who) -> str:
    try:
        if who['role'] not in ('admin', 'finance') or ('ad_scoped' in who.keys() and who['ad_scoped']):
            raise ValueError('仅管理员和财务可管理客户返点合同')
        name = who['name']
    except (TypeError, KeyError, IndexError) as exc:
        raise ValueError('操作人信息无效') from exc
    return _check_text(name, '操作人')


def _list_rows(db, client: str, product: str) -> list[dict]:
    cur = db.execute(
        f'SELECT {_SQL_COLS} FROM ad_rebate_contracts '
        'WHERE client = ? AND product = ? ORDER BY id DESC',
        (client, product),
    )
    return [dict(zip(_COLS, row)) for row in cur.fetchall()]


def _infer_company_id(feed, client: str, acct: str, start_date: str, end_date: str) -> str:
    if not isinstance(feed, dict) or not isinstance(feed.get('days'), dict):
        raise ValueError('报表数据无效')
    # A historical owner outside the selected interval does not invalidate the
    # contract. New periods with no observations require unambiguous history.
    observations = []
    for day, recs in feed['days'].items():
        asday(day)
        if not isinstance(recs, list):
            raise ValueError('报表记录格式无效')
        in_period = start_date <= day <= end_date
        for r in recs:
            if not isinstance(r, dict):
                raise ValueError('报表条目格式无效')
            if acct and r.get('advertiser_id') != acct:
                continue
            observations.append((in_period, r))
    current = [r for inside, r in observations if inside and (acct or r.get('customer') == client)]
    scope = current or [r for _, r in observations if acct or r.get('customer') == client]
    if not scope or any(r.get('customer') != client for r in scope):
        raise ValueError('未查到该客户的可用账户，或该账户在合同期内存在归属变更')
    if any(r.get('mismatch') is not False for r in scope):
        raise ValueError('账户的竞价与商务归属尚未核对一致')
    companies = {_check_text(r.get('company_id'), '公司编号') for r in scope}
    if len(companies) != 1:
        raise ValueError('同名客户涉及多个公司编号，请按账户或日期分别登记')
    if not acct:
        ids = {_check_account_id(r.get('advertiser_id')) for r in scope}
        if '' in ids or any(r.get('advertiser_id') in ids and r.get('customer') != client
                            for inside, r in observations if inside or not current):
            raise ValueError('该客户存在账户归属变更，请按账户或日期分别登记')
    return next(iter(companies))


def init(db) -> None:
    """初始化对客返点试算合同表及索引（不提交事务）。"""
    db.execute(
        'CREATE TABLE IF NOT EXISTS ad_rebate_contracts ('
        'id INTEGER PRIMARY KEY, '
        'client TEXT NOT NULL, '
        'company_id TEXT NOT NULL, '
        'product TEXT NOT NULL, '
        'account_id TEXT NOT NULL, '
        'start_date TEXT NOT NULL, '
        'end_date TEXT NOT NULL, '
        'customer_bps INTEGER NOT NULL, '
        'reference TEXT NOT NULL, '
        'created_by TEXT NOT NULL, '
        'created_at TEXT NOT NULL, '
        "void_by TEXT NOT NULL DEFAULT '', "
        "void_at TEXT NOT NULL DEFAULT '', "
        "void_reason TEXT NOT NULL DEFAULT '')"
    )
    db.execute(
        'CREATE INDEX IF NOT EXISTS idx_arc_lookup '
        'ON ad_rebate_contracts (client, company_id, product, void_at, start_date, end_date)'
    )
    db.execute('CREATE INDEX IF NOT EXISTS idx_arc_client_prod ON ad_rebate_contracts (client, product, id)')


def api(db, method: str, data: dict, who, feed=None) -> dict:
    """对客返点合同查询、创建与作废接口（不提交事务）。"""
    if not isinstance(data, dict):
        raise ValueError('请求参数必须为字典')
    actor = _actor_name(who)
    if method == 'GET':
        if set(data) != {'client', 'product'}:
            raise ValueError('仅支持按客户和投放产品查询合同')
        client = _check_text(data['client'], '客户名称')
        product = _check_product(data['product'])
        return {'client': client, 'product': product, 'rows': _list_rows(db, client, product)}
    if method != 'POST':
        raise ValueError('仅支持GET和POST请求')
    action = data.get('action')
    if action == 'create':
        if not (_CREATE_REQ <= set(data) <= (_CREATE_REQ | {'_actor'})):
            raise ValueError('创建合同请求字段不合法')
        client = _check_text(data['client'], '客户名称')
        product = _check_product(data['product'])
        acct = _check_account_id(data['account_id'])
        start_date = asday(data['start_date']).isoformat()
        end_date = asday(data['end_date']).isoformat()
        if start_date > end_date:
            raise ValueError('开始日期不能晚于结束日期')
        bps = _check_int(data['customer_bps'], '返点比例（万分比）', 0, 10000)
        ref = _check_text(data['reference'], '合同出处')
        company_id = _infer_company_id(feed, client, acct, start_date, end_date)
        conflict = db.execute(
            "SELECT 1 FROM ad_rebate_contracts "
            "WHERE client = ? AND company_id = ? AND product = ? AND void_at = '' "
            "AND start_date <= ? AND end_date >= ? "
            "AND (? = '' OR account_id IN ('', ?)) LIMIT 1",
            (client, company_id, product, end_date, start_date, acct, acct),
        ).fetchone()
        if conflict is not None:
            raise ValueError('同一账户已存在日期重叠的有效合同，请核对合同期限或先作废旧合同')
        db.execute(
            f'INSERT INTO ad_rebate_contracts ({_INSERT_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (client, company_id, product, acct, start_date, end_date, bps, ref, actor, _now_bj(), '', '', ''),
        )
        return {'client': client, 'product': product, 'rows': _list_rows(db, client, product)}
    if action == 'void':
        if not (_VOID_REQ <= set(data) <= (_VOID_REQ | {'_actor'})):
            raise ValueError('作废合同请求字段不合法')
        cid = _check_int(data['id'], '合同ID', 1, 2**63 - 1)
        reason = _check_text(data['reason'], '作废理由')
        row = db.execute('SELECT client, product, void_at FROM ad_rebate_contracts WHERE id = ?', (cid,)).fetchone()
        if row is None:
            raise ValueError('合同不存在')
        if row[2] != '':
            raise ValueError('合同已作废，禁止重复作废')
        db.execute(
            "UPDATE ad_rebate_contracts SET void_by = ?, void_at = ?, void_reason = ? WHERE id = ? AND void_at = ''",
            (actor, _now_bj(), reason, cid),
        )
        return {'client': row[0], 'product': row[1], 'rows': _list_rows(db, row[0], row[1])}
    raise ValueError('仅可新增或作废合同')


def resolve(db, client: str, company_id: str, product: str, scope_ids, start: str, end: str):
    """只读匹配唯一完整有效对客返点合同，严禁补零或泄漏合同出处与操作人。"""
    try:
        c = _check_text(client, '客户名称')
        comp = _check_text(company_id, '公司ID')
        prod = _check_product(product)
        s_date = asday(start).isoformat()
        e_date = asday(end).isoformat()
        if s_date > e_date:
            raise ValueError('开始日期不能晚于结束日期')
        if not isinstance(scope_ids, (set, frozenset, list, tuple)) or not scope_ids:
            raise ValueError('账户范围不能为空')
        scope = {_check_account_id(x) for x in scope_ids}
        if '' in scope:
            raise ValueError('账户范围不能为空')
    except ValueError as exc:
        msg = str(exc)
        return False, None, msg, msg
    rows = db.execute(
        "SELECT id, account_id, start_date, end_date, customer_bps FROM ad_rebate_contracts "
        "WHERE client = ? AND company_id = ? AND product = ? AND void_at = '' "
        "AND start_date <= ? AND end_date >= ?",
        (c, comp, prod, e_date, s_date),
    ).fetchall()
    matched = [r for r in rows if r[1] == '' or r[1] in scope]
    if not matched:
        msg = NO_CONTRACT
        return False, None, msg, msg
    if len(matched) > 1:
        msg = '匹配到多条有效对客合同，请按账户或周期拆分核算'
        return False, None, msg, msg
    r = matched[0]
    if r[1] != '' and scope != {r[1]}:
        msg = '单账户合同仅覆盖部分账户，请按账户拆分核算'
        return False, None, msg, msg
    if r[2] > s_date or r[3] < e_date:
        msg = '合同仅覆盖部分日期，请按合同有效期拆分核算'
        return False, None, msg, msg
    if type(r[4]) is not int or not 0 <= r[4] <= 10000:
        msg = '合同返点比例异常，请联系财务核对'
        return False, None, msg, msg
    dates = r[2] if r[2] == r[3] else f'{r[2]}~{r[3]}'
    return True, r[4], f'对客合同 #{r[0]}（{dates}）', None
