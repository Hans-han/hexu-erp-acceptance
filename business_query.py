"""Model-independent read service. Call only after authenticating the ERP principal."""
import os
import stat
from threading import Lock

import agent_read
import workbench_mcp as wb

# Each worker holds at most one small, validated public projection per source.
# Never cache user queries, permissions, or rendered responses.
_snapshots = {}
_locks = {source: Lock() for source in ('inventory', 'advertising')}


def _snapshot(source, path, loader):
    def stamp():
        meta = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(meta.st_mode):
            raise ValueError('数据源文件无效')
        return meta.st_dev, meta.st_ino, meta.st_mtime_ns, meta.st_ctime_ns, meta.st_size

    with _locks[source]:
        try:
            key = (path, stamp())
            cached = _snapshots.get(source)
            if cached and cached[0] == key:
                return cached[1]
            _snapshots.pop(source, None)
            result = loader()
            if key[1] != stamp():
                raise ValueError('数据源已更新，请重查')
            if key[1][-1] <= 4 * 1024 * 1024:
                _snapshots[source] = (key, result)
            return result
        except (OSError, ValueError, RecursionError):
            label = '吉客云库存' if source == 'inventory' else '千川日报'
            raise ValueError(label + '快照暂不可用，请检查同步状态后重试') from None


def validate(who, agent, query):
    if (who['role'] not in ('admin', 'finance', 'operations', 'editor', 'viewer')
            or ('ad_scoped' in who.keys() and who['ad_scoped'])
            or agent not in ('ads', 'distribution')
            or who['name'] in wb.AGENTS and who['name'] != 'agent-' + agent):
        raise ValueError('当前身份不可使用该业务查询')
    if not isinstance(query, dict) or query.keys() - {'tool', 'args', 'offset'}:
        raise ValueError('仅接受工具名、查询条件与分页位置')
    tool, args, offset = query.get('tool'), query.get('args'), query.get('offset', 0)
    if (not isinstance(tool, str) or tool not in wb.AGENTS['agent-' + agent][1]
            or wb.CATALOG[tool][1] != 'GET'):
        raise ValueError('仅允许本业务的只读查询')
    if type(offset) is not int or not 0 <= offset <= 10_000_000 or not isinstance(args, dict):
        raise ValueError('查询条件或分页位置无效')
    if any(isinstance(v, str) and (not v.isprintable() or len(v) > 256) for v in args.values()):
        raise ValueError('查询字段过长或含无效字符')
    return tool, args, offset


def run(db, who, demo, agent, query):
    """Return only a typed, bounded card and a text summary of the same query."""
    import query_feeds
    import assistant
    tool, args, offset = validate(who, agent, query)
    detail = {}
    stock = os.getenv('ERP_JKY_INVENTORY_FILE', '').strip()
    if tool == 'get_stock' and stock and not demo:
        import jackyun_report
        snapshot = _snapshot('inventory', stock, lambda: jackyun_report.load_report(stock))
        if snapshot.get('kind') != 'inventory':
            raise ValueError('当前仅有库存变动记录，请先同步完整库存')
        from inventory_display import with_display_units
        answer, card = query_feeds.inventory(with_display_units(snapshot), args, offset)
        detail['card'] = card
    elif tool == 'get_ad_report' and agent_read.allowed(who, demo):
        feed = _snapshot('advertising', os.environ['ERP_AGENT_FILE'].strip(),
                         lambda: query_feeds.validate_feed(agent_read.load()))
        agent_read._check_agent_scope(feed)
        answer, card = query_feeds.advertising(feed, args, offset)
        detail.update(date=card['query']['args']['date'], card=card)
    else:
        if tool == 'get_settlement' and args.get('side') not in ('ar', 'ap'):
            raise ValueError('请选择应收或应付')
        answer = assistant.render(db, tool, args, detail, offset=offset)
        if (agent == 'distribution' and tool in ('get_overview', 'find_order') and not demo
                and (who['role'] == 'admin' or agent_read.allowed(who, demo))):
            path = os.getenv('ERP_JKY_ORDERS_FILE', '').strip()
            if path:
                import sales_cards
                answer = sales_cards.extend(db, path, answer, detail['card'])
    detail['card']['version'] = 1
    return answer, detail
