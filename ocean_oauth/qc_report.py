"""Offline HTML reconciliation report generator for Qianchuan monthly reports."""
import html


def _esc(value):
    if value is None:
        return "-"
    return html.escape(str(value), quote=True)


def _fmt_fen_yuan(fen):
    if fen is None:
        return "待确认"
    if type(fen) is not int:
        return _esc(fen)
    sign = "-" if fen < 0 else ""
    abs_fen = abs(fen)
    return f"{sign}{abs_fen // 100}.{abs_fen % 100:02d}"


def _fmt_mf_yuan(milli_fen):
    if milli_fen is None:
        return "待确认"
    if type(milli_fen) is not int:
        return _esc(milli_fen)
    sign = "-" if milli_fen < 0 else ""
    abs_mf = abs(milli_fen)
    fen = (abs_mf + 500) // 1000
    return f"{sign}{fen // 100}.{fen % 100:02d}"


def render_month_html(report):
    """Render a self-contained, XSS-safe Chinese HTML reconciliation report."""
    month = _esc(report.get("月份", ""))
    policy_note = _esc(
        report.get(
            "策略口径声明",
            "当前固定比例合同策略仅用于对客返点估算，不代表实际平台激励或实际利润；未配置或存在冲突时保持待确认，禁止真实自动入账",
        )
    )
    status = report.get("月结状态", {})
    summary = report.get("汇总", {})
    daily_rows = report.get("按日汇总", [])
    customers = report.get("客户汇总", [])
    accounts = report.get("账户明细", [])
    anomalies = report.get("异常与待核", {})
    conflicts = anomalies.get("公司冲突", [])
    mismatches = anomalies.get("金额不符", [])
    histories = anomalies.get("历史待核清单", [])
    hist_accounts = anomalies.get("账户历史汇总", [])

    finished_txt = "已完结" if status.get("本月已完结") else "未完结"
    settle_txt = "可月结" if status.get("可否月结") else "禁止自动入账/不可月结"
    settle_cls = "badge-ok" if status.get("可否月结") else "badge-warn"
    missing_days = status.get("缺失日期") or []
    reasons = status.get("禁止自动入账原因") or []

    missing_html = "无" if not missing_days else ", ".join(_esc(d) for d in missing_days)
    reasons_html = (
        "无"
        if not reasons
        else "<ul>" + "".join(f"<li>{_esc(r)}</li>" for r in reasons) + "</ul>"
    )

    daily_rows_html = []
    for dr in daily_rows:
        daily_rows_html.append(
            "<tr>"
            f"<td>{_esc(dr.get('日期'))}</td>"
            f"<td class='num'>{_fmt_fen_yuan(dr.get('清单内竞价消耗_分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(dr.get('清单内品牌消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(dr.get('竞价已含品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(dr.get('另计品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(dr.get('清单内商务消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(dr.get('清单外商务消耗_千分之一分'))}</td>"
            f"<td class='num'>{_esc(dr.get('清单外账户数'))}</td>"
            f"<td class='num'>{_esc(dr.get('清单外公司数'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(dr.get('全部商务总消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(dr.get('竞价与非品牌商务差异_千分之一分'))}</td>"
            "</tr>"
        )

    cust_rows_html = []
    for c in customers:
        cust_rows_html.append(
            "<tr>"
            f"<td>{_esc(c.get('公司ID'))}</td>"
            f"<td>{_esc(c.get('公司名称'))}</td>"
            f"<td>{_esc(c.get('账户数'))}</td>"
            f"<td>{_esc(c.get('有效日数'))}</td>"
            f"<td class='num'>{_fmt_fen_yuan(c.get('竞价总消耗_分'))}</td>"
            f"<td class='num'>{_fmt_fen_yuan(c.get('竞价非赠款消耗_分'))}</td>"
            f"<td class='num'>{_fmt_fen_yuan(c.get('竞价赠款消耗_分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(c.get('商务总消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(c.get('品牌消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(c.get('竞价已含品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(c.get('另计品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(c.get('竞价与非品牌商务差异_千分之一分'))}</td>"
            f"<td>{_esc(c.get('策略状态'))}</td>"
            f"<td>{_esc(c.get('合同号'))}</td>"
            f"<td>{_esc(c.get('生效口径'))}</td>"
            f"<td class='num'>{_esc(c.get('费率_bps'))}</td>"
            f"<td class='num'>{_fmt_fen_yuan(c.get('结算金额_分'))}</td>"
            "</tr>"
        )

    acct_rows_html = []
    for a in accounts:
        days_list = ", ".join(_esc(d) for d in (a.get("归属日期列表") or []))
        acct_rows_html.append(
            "<tr>"
            f"<td>{_esc(a.get('公司ID'))}</td>"
            f"<td>{_esc(a.get('公司名称'))}</td>"
            f"<td>{_esc(a.get('账户ID'))}</td>"
            f"<td>{_esc(a.get('账户名称'))}</td>"
            f"<td>{_esc(a.get('归属日数'))}</td>"
            f"<td>{days_list}</td>"
            f"<td class='num'>{_fmt_fen_yuan(a.get('竞价总消耗_分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(a.get('商务总消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(a.get('品牌消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(a.get('竞价已含品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(a.get('另计品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(a.get('差异_千分之一分'))}</td>"
            "</tr>"
        )

    hist_acct_rows_html = []
    for ha in hist_accounts:
        hist_acct_rows_html.append(
            "<tr>"
            f"<td>{_esc(ha.get('官方公司ID'))}</td>"
            f"<td>{_esc(ha.get('官方公司名称'))}</td>"
            f"<td>{_esc(ha.get('账户ID'))}</td>"
            f"<td>{_esc(ha.get('账户名称'))}</td>"
            f"<td>{_esc(ha.get('首条流水日'))}</td>"
            f"<td>{_esc(ha.get('末条流水日'))}</td>"
            f"<td class='num'>{_esc(ha.get('流水条数'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(ha.get('累计总消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(ha.get('累计非赠款消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(ha.get('累计赠款消耗_千分之一分'))}</td>"
            "</tr>"
        )

    hist_rows_html = []
    for h in histories:
        hist_rows_html.append(
            "<tr>"
            f"<td>{_esc(h.get('日期'))}</td>"
            f"<td>{_esc(h.get('官方公司ID'))}</td>"
            f"<td>{_esc(h.get('官方公司名称'))}</td>"
            f"<td>{_esc(h.get('账户ID'))}</td>"
            f"<td>{_esc(h.get('账户名称'))}</td>"
            f"<td>{_esc(h.get('业务类型'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(h.get('总消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(h.get('非赠款消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(h.get('赠款消耗_千分之一分'))}</td>"
            f"<td>{_esc(h.get('说明'))}</td>"
            "</tr>"
        )

    conflict_rows_html = []
    for cf in conflicts:
        flow_details = cf.get("流水公司明细") or []
        if flow_details:
            flow_str = "; ".join(
                f"{_esc(fd.get('公司ID'))}({_esc(fd.get('公司名称'))}): {_fmt_mf_yuan(fd.get('商务总消耗_千分之一分'))}元"
                for fd in flow_details
            )
        else:
            flow_str = ", ".join(
                f"{_esc(cid)}({_esc(cname)})" for cid, cname in (cf.get("流水公司列表") or [])
            )
        conflict_rows_html.append(
            "<tr>"
            f"<td>{_esc(cf.get('日期'))}</td>"
            f"<td>{_esc(cf.get('账户ID'))} / {_esc(cf.get('账户名称'))}</td>"
            f"<td>{_esc(cf.get('竞价公司ID'))} / {_esc(cf.get('竞价公司名称'))}</td>"
            f"<td>{flow_str}</td>"
            f"<td class='num'>{_fmt_fen_yuan(cf.get('竞价总消耗_分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(cf.get('当日商务总消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(cf.get('冲突商务金额_千分之一分'))}</td>"
            f"<td>{_esc(cf.get('说明'))}</td>"
            "</tr>"
        )

    mismatch_rows_html = []
    for mm in mismatches:
        mismatch_rows_html.append(
            "<tr>"
            f"<td>{_esc(mm.get('日期'))}</td>"
            f"<td>{_esc(mm.get('公司ID'))} / {_esc(mm.get('公司名称'))}</td>"
            f"<td>{_esc(mm.get('账户ID'))} / {_esc(mm.get('账户名称'))}</td>"
            f"<td class='num'>{_fmt_fen_yuan(mm.get('竞价总消耗_分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(mm.get('全部商务消耗_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(mm.get('竞价已含品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(mm.get('另计品牌_千分之一分'))}</td>"
            f"<td class='num'>{_fmt_mf_yuan(mm.get('差异_千分之一分'))}</td>"
            "</tr>"
        )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>千川月度对账报告 - {month}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif; margin: 24px; color: #1f2937; background: #f9fafb; }}
h1, h2 {{ color: #111827; }}
.card {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 8px; padding: 16px; margin-bottom: 20px; }}
.note {{ background: #fffbeb; border: 1px solid #fde68a; color: #92400e; padding: 10px 12px; border-radius: 6px; margin-bottom: 16px; font-size: 13px; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }}
.kv {{ background: #f3f4f6; padding: 10px 12px; border-radius: 6px; }}
.kv .k {{ font-size: 12px; color: #6b7280; }}
.kv .v {{ font-size: 16px; font-weight: 600; margin-top: 4px; }}
.badge-ok {{ color: #065f46; background: #d1fae5; padding: 2px 8px; border-radius: 4px; }}
.badge-warn {{ color: #991b1b; background: #fee2e2; padding: 2px 8px; border-radius: 4px; }}
.search-box {{ margin: 8px 0 12px; padding: 8px 10px; width: 320px; max-width: 100%; border: 1px solid #d1d5db; border-radius: 6px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th, td {{ border: 1px solid #e5e7eb; padding: 8px; text-align: left; }}
th {{ background: #f3f4f6; }}
td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
details summary {{ cursor: pointer; font-weight: 600; padding: 6px 0; }}
</style>
</head>
<body>
<h1>千川月度对账报告（{month}）</h1>
<div class="note"><strong>口径声明：</strong>{policy_note}</div>

<div class="card">
  <h2>月份进度与月结状态</h2>
  <p>月份状态：<strong>{finished_txt}</strong> ｜ 结算结论：<span class="{settle_cls}">{settle_txt}</span></p>
  <p>已采集日数：<strong>{_esc(summary.get('已采集日数'))}</strong> ｜ 缺失日期：{missing_html}</p>
  <div>禁止自动入账原因：{reasons_html}</div>
</div>

<div class="card">
  <h2>全月汇总（单位：元）</h2>
  <div class="grid">
    <div class="kv"><div class="k">竞价总消耗（元）</div><div class="v">{_fmt_fen_yuan(summary.get('竞价总消耗_分'))}</div></div>
    <div class="kv"><div class="k">竞价非赠款消耗（元）</div><div class="v">{_fmt_fen_yuan(summary.get('竞价非赠款消耗_分'))}</div></div>
    <div class="kv"><div class="k">竞价赠款消耗（元）</div><div class="v">{_fmt_fen_yuan(summary.get('竞价赠款消耗_分'))}</div></div>
    <div class="kv"><div class="k">清单内商务总消耗（元）</div><div class="v">{_fmt_mf_yuan(summary.get('商务总消耗_千分之一分'))}</div></div>
    <div class="kv"><div class="k">清单外商务总消耗（元）</div><div class="v">{_fmt_mf_yuan(summary.get('清单外商务总消耗_千分之一分'))}</div></div>
    <div class="kv"><div class="k">全部商务总消耗（元）</div><div class="v">{_fmt_mf_yuan(summary.get('全部商务总消耗_千分之一分'))}</div></div>
    <div class="kv"><div class="k">品牌总消耗（元）</div><div class="v">{_fmt_mf_yuan(summary.get('品牌消耗_千分之一分'))}</div></div>
    <div class="kv"><div class="k">竞价已含品牌（元）</div><div class="v">{_fmt_mf_yuan(summary.get('竞价已含品牌_千分之一分'))}</div></div>
    <div class="kv"><div class="k">另计品牌（元）</div><div class="v">{_fmt_mf_yuan(summary.get('另计品牌_千分之一分'))}</div></div>
    <div class="kv"><div class="k">清单外不同账户/公司数</div><div class="v">{_esc(summary.get('清单外不同账户数'))} / {_esc(summary.get('清单外不同公司数'))}</div></div>
  </div>
</div>

<div class="card">
  <h2>按日汇总（单位：元）</h2>
  <input class="search-box" type="search" placeholder="搜索按日汇总（日期）..." oninput="filterTable('tbl-daily', this.value)">
  <table id="tbl-daily">
    <thead>
      <tr>
        <th>日期</th><th>清单内竞价(元)</th><th>清单内品牌(元)</th><th>竞价已含品牌(元)</th><th>另计品牌(元)</th>
        <th>清单内商务(元)</th><th>清单外商务(元)</th><th>清单外账户数</th><th>清单外公司数</th>
        <th>全部商务合计(元)</th><th>对账差异(元)</th>
      </tr>
    </thead>
    <tbody>{"".join(daily_rows_html) if daily_rows_html else "<tr><td colspan='11'>暂无按日数据</td></tr>"}</tbody>
  </table>
</div>

<div class="card">
  <h2>客户汇总（单位：元，合同返点仅用于对客返点估算）</h2>
  <p class="note">视图说明：本表按当前授权清单公司聚合，仅供核对参考，不能直接当作历史归属；存在冲突或待核时请以「待核冲突」为准。</p>
  <input class="search-box" type="search" placeholder="搜索客户表格（公司/合同号/状态）..." oninput="filterTable('tbl-cust', this.value)">
  <table id="tbl-cust">
    <thead>
      <tr>
        <th>公司ID</th><th>公司名称</th><th>账户数</th><th>有效日数</th>
        <th>竞价总消耗(元)</th><th>竞价非赠款(元)</th><th>竞价赠款(元)</th>
        <th>商务总消耗(元)</th><th>品牌总消耗(元)</th><th>竞价已含品牌(元)</th><th>另计品牌(元)</th><th>差异(元)</th>
        <th>策略状态</th><th>合同号</th><th>生效口径</th><th>费率(bps)</th><th>对客返点估算(元)</th>
      </tr>
    </thead>
    <tbody>{"".join(cust_rows_html) if cust_rows_html else "<tr><td colspan='17'>暂无数据</td></tr>"}</tbody>
  </table>
</div>

<div class="card">
  <h2>账户明细（单位：元）</h2>
  <p class="note">视图说明：本表按当前授权清单公司聚合，仅供核对参考，不能直接当作历史归属；存在冲突或待核时请以「待核冲突」为准。</p>
  <input class="search-box" type="search" placeholder="搜索账户明细（公司/账户/日期）..." oninput="filterTable('tbl-acct', this.value)">
  <table id="tbl-acct">
    <thead>
      <tr>
        <th>公司ID</th><th>公司名称</th><th>账户ID</th><th>账户名称</th>
        <th>归属日数</th><th>归属日期</th><th>竞价总消耗(元)</th>
        <th>商务总消耗(元)</th><th>品牌总消耗(元)</th><th>竞价已含品牌(元)</th><th>另计品牌(元)</th><th>差异(元)</th>
      </tr>
    </thead>
    <tbody>{"".join(acct_rows_html) if acct_rows_html else "<tr><td colspan='12'>暂无数据</td></tr>"}</tbody>
  </table>
</div>

<div class="card">
  <h2>账户历史归集（清单外流水，单位：元）</h2>
  <p class="note">注意：首末流水日仅反映本周期已采集到的实际流水出现日期，不等于平台账户绑定日期，未核实前不自动入账。</p>
  <input class="search-box" type="search" placeholder="搜索历史账户（官方公司/账户）..." oninput="filterTable('tbl-hist-acct', this.value)">
  <table id="tbl-hist-acct">
    <thead>
      <tr>
        <th>官方公司ID</th><th>官方公司名称</th><th>账户ID</th><th>账户名称</th>
        <th>首条流水日</th><th>末条流水日</th><th>流水条数</th>
        <th>累计总消耗(元)</th><th>累计非赠款(元)</th><th>累计赠款(元)</th>
      </tr>
    </thead>
    <tbody>{"".join(hist_acct_rows_html) if hist_acct_rows_html else "<tr><td colspan='10'>暂无历史账户归集</td></tr>"}</tbody>
  </table>
  <details style="margin-top: 12px;">
    <summary>展开/收起按日历史待核明细（共 {len(histories)} 条）</summary>
    <input class="search-box" type="search" placeholder="搜索历史待核明细（日期/官方公司/账户）..." oninput="filterTable('tbl-hist', this.value)">
    <table id="tbl-hist">
      <thead>
        <tr>
          <th>日期</th><th>官方公司ID</th><th>官方公司名称</th><th>账户ID</th><th>账户名称</th>
          <th>业务类型</th><th>总消耗(元)</th><th>非赠款(元)</th><th>赠款(元)</th><th>说明</th>
        </tr>
      </thead>
      <tbody>{"".join(hist_rows_html) if hist_rows_html else "<tr><td colspan='10'>暂无历史待核记录</td></tr>"}</tbody>
    </table>
  </details>
</div>

<div class="card">
  <h2>待核冲突：公司归属冲突（单位：元）</h2>
  <table id="tbl-conflict">
    <thead><tr><th>日期</th><th>账户ID / 名称</th><th>竞价公司</th><th>流水公司明细</th><th>竞价总消耗(元)</th><th>冲突账户当日商务金额(元)</th><th>冲突商务金额(元)</th><th>说明</th></tr></thead>
    <tbody>{"".join(conflict_rows_html) if conflict_rows_html else "<tr><td colspan='8'>无公司冲突</td></tr>"}</tbody>
  </table>
</div>

<div class="card">
  <h2>待核冲突：对账金额不符（单位：元）</h2>
  <table id="tbl-mismatch">
    <thead><tr><th>日期</th><th>公司</th><th>账户</th><th>竞价总消耗(元)</th><th>全部商务消耗(元)</th><th>竞价已含品牌(元)</th><th>另计品牌(元)</th><th>差异(元)</th></tr></thead>
    <tbody>{"".join(mismatch_rows_html) if mismatch_rows_html else "<tr><td colspan='8'>无金额不符</td></tr>"}</tbody>
  </table>
</div>

<script>
function filterTable(tableId, query) {{
  var q = (query || '').toLowerCase().trim();
  var rows = document.getElementById(tableId).tBodies[0].rows;
  for (var i = 0; i < rows.length; i++) {{
    var txt = rows[i].textContent.toLowerCase();
    rows[i].style.display = (!q || txt.indexOf(q) !== -1) ? '' : 'none';
  }}
}}
</script>
</body>
</html>
"""
