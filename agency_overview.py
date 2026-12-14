"""Owner's view of the current ledger through a Beijing business day. Integer fen."""
from collections import defaultdict

import ad_profit
import ads
import reconciliation


def _profits(db, start, end, *, client=None):
    details = []
    for row in ad_profit.assessed_snapshots(db, start=start, end=end, client=client):
        p = row['inputs']
        status = ('待复核' if row['unresolved'] else '政策待确认' if row.get('policy_pending')
                  else '待重算' if row['stale']
                  else '重叠' if row['overlap'] else '跨期' if p['start'] < start or p['end'] > end
                  else '计入')
        details.append(dict(id=row['id'], client=p['client'], start=p['start'], end=p['end'],
                            status=status, profit=row['profit'], actor=row['actor'],
                            total=row['total'], customer=row['customer'],
                            spend=row['period']['spend'], accounts=row['scope_ids']))
    return details


def _rollup(values):
    values = list(values)
    known = [v for v in values if v is not None]
    return dict(known=sum(known) if known else None, posted=len(known), expected=len(values),
                spend=sum(known) if known and len(known) == len(values) else None)


def _aging(advances):
    # A loan due on the cutoff date is not overdue. Bucket remaining principal only.
    bounds = [(0, '未逾期'), (7, '1–7 天'), (30, '8–30 天'), (90, '31–90 天'), (None, '90 天以上')]
    rows = [dict(label=label, count=0, amount=0) for _, label in bounds]
    for loan in advances:
        for i, (limit, _) in enumerate(bounds):
            if limit is None or loan['overdue'] <= limit:
                rows[i]['count'] += 1
                rows[i]['amount'] += loan['remaining']
                break
    return rows


def overview(db, day=None):
    today = ads.today()
    cutoff = ads.asday(day) if day is not None else today
    if cutoff > today:
        raise ValueError('不能选择未来日期')
    end = cutoff.isoformat()
    first = cutoff.replace(day=1).isoformat()
    report = ads.report(db, cutoff, cutoff, include_month_days=True)
    accounts = report['accounts']
    missing = [dict(client=a['client'], account=a['account_id'])
               for a in accounts if a['spend'] is None]
    daily = _rollup(a['spend'] for a in accounts)
    month = _rollup(v for a in accounts for v in a['month_days'].values())
    trend = []
    for n in range(1, cutoff.day+1):
        date = cutoff.replace(day=n).isoformat()
        trend.append(dict(day=date, **_rollup(a['month_days'][date] for a in accounts
                                              if date in a['month_days'])))
    advances = [a for a in ads.advances(db, cutoff)['rows'] if a['remaining']]
    pending = reconciliation.pending_review(db, end)
    snapshots = _profits(db, first, end)
    included = [r for r in snapshots if r['status'] == '计入']

    # Build each customer's figures from disjoint account-day observations and
    # effective payments. Never offset a loan with an ad wallet or a deposit.
    by_client = defaultdict(list)
    by_loan = defaultdict(list)
    by_profit = defaultdict(list)
    alerts = []
    wallet = {}
    for c in report['clients']:
        wallet[c['client']] = {k:c[k] for k in ('client','balance','balance_date','balance_observed_at',
                                                 'days_left','status','balance_fresh')}
        if c['status'] not in ('正常','暂无消耗'):
            alerts.append(wallet[c['client']])
    for a in accounts:
        by_client[a['client']].append(a)
    for loan in advances:
        by_loan[loan['client']].append(loan)
    for item in included:
        by_profit[item['client']].append(item)
    customers = []
    for name in sorted(set(by_client) | set(by_loan)):
        linked = by_client[name]
        loans = by_loan[name]
        profits = by_profit[name]
        details = []
        for a in linked:
            days = a['month_days']
            details.append(dict(account_id=a['account_id'], product=a['product'], spend=a['spend'],
                                month=_rollup(days.values()), missing=[d for d,v in days.items() if v is None]))
        customers.append(dict(client=name, accounts=details, wallet=wallet.get(name),
                              daily=_rollup(a['spend'] for a in linked),
                              month=_rollup(v for a in linked for v in a['month_days'].values()),
                              covered=sum(r['spend'] for r in profits),
                              profit=sum(r['profit'] for r in profits) if profits else None,
                              outstanding=sum(a['remaining'] for a in loans),
                              overdue=sum(a['remaining'] for a in loans if a['overdue']),
                              oldest=max((a['overdue'] for a in loans), default=0)))
    clients = sorted([dict(client=c['client'], profit=c['profit']) for c in customers
                      if c['profit'] is not None], key=lambda p:(p['profit'],p['client']))
    last = db.execute('SELECT max(date) FROM ad_spend WHERE date<=?', (end,)).fetchone()[0]
    return dict(day=end, today=today.isoformat(), yesterday=(today-ads.DAY).isoformat(),
                latest=last, start=first, known=daily['known'], spend=daily['spend'],
                accounts=len(accounts), posted=daily['posted'], missing=missing, pending=pending,
                month=month, trend=trend, customers=customers, snapshots=snapshots, clients=clients,
                included=len(included), covered=sum(r['spend'] for r in included),
                profit=sum(r['profit'] for r in included) if included else None,
                advances=advances, outstanding=sum(a['remaining'] for a in advances),
                overdue=sum(a['remaining'] for a in advances if a['overdue']),
                aging=_aging(advances), alerts=alerts)
