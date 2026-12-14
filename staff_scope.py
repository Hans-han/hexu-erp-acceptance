"""Optional employee assignment to specific advertising customers and accounts."""
import json

import ads


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS staff_ad_scopes(
            user_id INTEGER PRIMARY KEY REFERENCES erp_users(id),
            restricted INTEGER NOT NULL, version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS staff_ad_grants(
            user_id INTEGER NOT NULL REFERENCES staff_ad_scopes(user_id),
            client TEXT NOT NULL REFERENCES ad_clients(client),
            account_id TEXT REFERENCES ad_accounts(account_id));
        CREATE INDEX IF NOT EXISTS ix_scope_grants ON staff_ad_grants(user_id,client,account_id);
        CREATE TABLE IF NOT EXISTS staff_ad_changes(
            user_id INTEGER NOT NULL REFERENCES erp_users(id), version INTEGER NOT NULL,
            actor INTEGER NOT NULL REFERENCES erp_users(id), reason TEXT NOT NULL,
            restricted INTEGER NOT NULL, grants TEXT NOT NULL,
            changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(user_id,version));
    """)


def active(db, uid):
    return bool(db.execute("SELECT restricted FROM staff_ad_scopes WHERE user_id=? AND restricted=1",
                           (uid,)).fetchone())


def members(db):
    return list(db.execute("""SELECT u.id,u.name AS username,COALESCE(j.job,u.role) AS role,
        COALESCE(s.version,0) AS version,COALESCE(s.restricted,0) AS restricted
        FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id
        LEFT JOIN staff_ad_scopes s ON s.user_id=u.id
        WHERE u.role!='admin' AND NOT EXISTS(SELECT 1 FROM portal_users WHERE user_id=u.id)
        AND NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id) ORDER BY u.name"""))


def settings(db):
    users = []
    for member in members(db):
        history = [dict(r) for r in db.execute("""SELECT c.version,c.changed_at,c.reason,c.restricted,
            c.grants,a.name AS actor FROM staff_ad_changes c JOIN erp_users a ON c.actor=a.id
            WHERE c.user_id=? ORDER BY c.version DESC LIMIT 10""",(member['id'],))]
        for item in history:
            item['grants'] = json.loads(item['grants'])
        users.append(dict(member, history=history, grants=history[0]['grants'] if history else []))
    accounts = [dict(r) for r in db.execute(
        "SELECT client,account_id,product FROM ad_accounts ORDER BY client,account_id")]
    return dict(users=users, accounts=accounts)


def save(db, data, who):
    target = next((u for u in members(db) if u['username']==data.get('username')), None)
    if not target or target['id']==who['id']:
        raise ValueError("请选择已启用的内部非管理员账号")
    uid = target['id']
    if type(data.get('expected_version')) is not int or data['expected_version'] != target['version']:
        raise ValueError("客户授权版本已变化，请刷新后再试")
    version = target['version'] + 1
    reason = data.get('reason')
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=200:
        raise ValueError("请填写 1 到 200 字的授权原因")
    restricted, grants = data.get('restricted'), data.get('grants')
    if type(restricted) is not bool or not isinstance(grants,list) or len(grants)>5000:
        raise ValueError("请明确授权方式及客户范围")
    if not restricted and (grants or not target['restricted']):
        raise ValueError("恢复岗位权限时请清空客户范围并确认当前账户受限")
    if restricted and target['role']=='finance' and db.execute(
            "SELECT dual FROM fin_control WHERE id=1").fetchone()[0]:
        others = db.execute("""SELECT count(*) FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id
            WHERE u.id!=? AND COALESCE(j.job,u.role) IN ('admin','finance')
            AND NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)
            AND NOT EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1)""",(uid,)).fetchone()[0]
        if others < 2:
            raise ValueError("已开启双人审批，请先保留两位可复核的财务或管理员")
    rows, seen = [], set()
    for grant in grants:
        if not isinstance(grant,dict) or set(grant)!={'client','accounts'}:
            raise ValueError("每项范围须包含客户及账户列表")
        client, ids = grant['client'], grant['accounts']
        if not isinstance(client,str) or client in seen or not isinstance(ids,list):
            raise ValueError("客户重复或账户列表无效")
        seen.add(client)
        valid = {r[0] for r in db.execute("SELECT account_id FROM ad_accounts WHERE client=?",(client,))}
        if (not valid or any(not isinstance(k,str) or k not in valid for k in ids)
                or len(ids)!=len(set(ids))):
            raise ValueError("账户与所选客户不匹配或账户重复")
        # An explicitly selected customer with [] covers its current and future accounts.
        rows.extend((uid,client,key) for key in (ids or [None]))
    db.execute("""INSERT INTO staff_ad_scopes VALUES(?,?,?) ON CONFLICT(user_id)
        DO UPDATE SET restricted=excluded.restricted,version=excluded.version""",(uid,restricted,version))
    db.execute("DELETE FROM staff_ad_grants WHERE user_id=?",(uid,))
    db.executemany("INSERT INTO staff_ad_grants VALUES(?,?,?)",rows)
    db.execute("""INSERT INTO staff_ad_changes(user_id,version,actor,reason,restricted,grants)
        VALUES(?,?,?,?,?,?)""",(uid,version,who['id'],reason.strip(),restricted,json.dumps(grants,ensure_ascii=False)))
    db.execute("DELETE FROM erp_sessions WHERE user_id=?",(uid,))
    db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
               (who['id'],f"广告客户范围 {target['username']} v{version} " + ('限定' if restricted else '恢复岗位')))
    return dict(ok=True,version=version)


# Every read intersects current ownership with the assignment. Shared wallets,
# other customers' totals, and company-wide profit never enter the response.
VISIBLE = """EXISTS (SELECT 1 FROM staff_ad_grants g WHERE g.user_id=:uid AND g.client=a.client
             AND (g.account_id IS NULL OR g.account_id=a.account_id))"""


def mine(db, uid, day):
    date = ads.asday(day) if day else ads.today()-ads.DAY
    params = dict(uid=uid, day=date.isoformat(), first=date.replace(day=1).isoformat())
    rows = []
    for r in db.execute(f"""SELECT a.client,a.account_id,a.product,a.start_date,
        MAX(CASE WHEN s.date=:day THEN s.spend END) AS daily_cents,
        SUM(s.spend) AS month_cents,COUNT(s.date) AS reported_days
        FROM ad_accounts a LEFT JOIN ad_spend s ON s.account_id=a.account_id
        AND s.date BETWEEN MAX(a.start_date,:first) AND :day
        WHERE a.start_date<=:day AND {VISIBLE}
        GROUP BY a.account_id ORDER BY a.client,a.account_id""",params):
        start = max(ads.asday(r['start_date']),date.replace(day=1))
        rows.append(dict(r, missing_days=(date-start).days+1-r['reported_days']))
    return dict(day=params['day'],rows=rows)


def allowed_correction(db, uid, data):
    key, day = data.get('advertiser_id'), data.get('day')
    if not isinstance(key,str) or not isinstance(day,str):
        return False
    return bool(db.execute(f"""SELECT 1 FROM ad_accounts a JOIN qianchuan_daily q
        ON q.advertiser_id=a.account_id AND q.customer=a.client
        WHERE q.day=:day AND q.advertiser_id=:key AND a.start_date<=q.day AND {VISIBLE}""",
        dict(day=day,key=key,uid=uid)).fetchone())
