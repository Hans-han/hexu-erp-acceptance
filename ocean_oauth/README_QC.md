# 千川日采集与月度对账模块说明

仅使用 Python 3.9+ 标准库实现，运行与测试均在 `06-千川日结` 目录内完成。

## 1. 模块组成

- `marketing_oauth.py`：在 `HEXU_OAUTH_PROFILE=qianchuan` 模式下兼容回调可选扩展参数组（`material_auth_status=0`、`uid`、`scope=[20111100,200000005]`），不存储不转发，营销模式保持不变。
- `qc_collect.py`：千川日采集纯函数 `fetch_day(day, agent_id, api)` 与系统服务 CLI，原子写入私有 `state_dir/days/YYYY-MM-DD.json`（`0600`），支持同日幂等与历史版本保留；采集成功后自动触发同月 `run_month_report`；支持 `--refresh-if-due` 独立刷新模式。
- `qc_schedule.py`：日常调度与自动补漏模块 `run_daily_schedule(...)`，先采集北京时间昨天，成功后按最近到最早补最近 7 个已结束自然日内此前遗漏的快照（每次最多额外 2 个，遇错立即终止，不重复昨天、不跨越 `/etc/hexu-qianchuan/start-day` 启用起日、缺起日文件时仅跑昨天）。
- `qc_month.py`：月度对账纯函数 `build_month(month, snapshots, policies)`、ERP 暂存预检导出 `export_erp_staging(month, snapshots, policies)` 及私有月报 CLI（写入 `state_dir/reports/YYYY-MM.json` 与 `.html`）。
- `qc_report.py`：离线 HTML 对账报告生成模块 `render_month_html(report)`，无外部资源、全字段 HTML 转义、支持表格搜索、按日表与可折叠历史待核明细、金额以元显示。
- `hexu-qc-daily.service` / `hexu-qc-daily.timer`：每日北京时间 `08:30` 定时调用 `qc_schedule.py`（`Persistent=true`、`Restart=no` 避免换令牌失败后立刻重用旧令牌、`TimeoutStartSec=20min`）。
- `hexu-qc-refresh.service` / `hexu-qc-refresh.timer`：每 4 小时检查令牌有效期并在不足 6 小时时刷新一次（`Restart=no`、无自动重试、共享任务锁）。

## 2. 运行方式

### 2.1 离线测试

```bash
python3 -B -m unittest discover
```

### 2.2 生产环境 CLI（需 `HEXU_OAUTH_PROFILE=qianchuan`，禁止 CLI 路径覆写）

日采集（默认采集北京时间昨天，成功后自动更新对应月份 JSON 与 HTML 报告）：

```bash
HEXU_OAUTH_PROFILE=qianchuan python3 -B qc_collect.py
HEXU_OAUTH_PROFILE=qianchuan python3 -B qc_collect.py --day 2026-12-13
```

令牌检查与刷新（仅检查并在不足 6 小时时刷新一次，不查报表）：

```bash
HEXU_OAUTH_PROFILE=qianchuan python3 -B qc_collect.py --refresh-if-due
```

月报生成（默认目标为北京时间昨天所在月，策略文件不存在时视为空）：

```bash
HEXU_OAUTH_PROFILE=qianchuan python3 -B qc_month.py
HEXU_OAUTH_PROFILE=qianchuan python3 -B qc_month.py --month 2026-11
```

## 3. 配置文件格式（脱敏虚构样例）

### 3.1 `/etc/hexu-qianchuan/agent.json`（权限 `0600` 或 `0640`）

```json
{
  "agent_id": 88001122
}
```

### 3.2 `/etc/hexu-qianchuan/policies.json`（可选，权限 `0600` 或 `0640`）

```json
[
  {
    "company_id": 10,
    "valid_from": "2026-11-01",
    "valid_to": "2026-11-30",
    "basis": "no_grant_cost",
    "rate_bps": 500,
    "contract_no": "HT-2026-001"
  }
]
```

- `basis` 仅允许：`cost`、`no_grant_cost`、`agent_performance_cost`。
- `rate_bps` 为整数万分比（如 `500` 表示 `5.00%`）。
- **口径声明**：当前固定比例合同策略仅用于**对客返点估算**，不代表实际平台激励或实际利润。
- 未配置或同日多条策略冲突或公司归属冲突时，报告中策略字段与结算金额均为 `null`（待确认），禁止真实自动入账。

### 3.3 `/etc/hexu-qianchuan/start-day`（可选，权限 `0600` 或 `0640`）

纯文本单行 `YYYY-MM-DD`，指定系统正式启用起日。调度器自动补漏不会跨越该日期；文件不存在时仅采集昨天。

## 4. 数据 Schema

### 4.1 日快照 `days/YYYY-MM-DD.json`

- `day` (`str`): `YYYY-MM-DD`
- `agent_id` (`int`): 代理商 ID
- `bids` (`list[dict]`): 竞价行精简字段（金额单位：**分**，`stat_cost == cash_cost + grant_cost`，不叠加 `roi2_cost`）：
  `agent_id, advertiser_id, advertiser_name, company_id, company_name, stat_cost, roi2_cost, cash_cost, grant_cost`
- `bills` (`list[dict]`): 商务流水精简字段（金额单位：**千分之一分**，`cost == no_grant_cost + grant_cost`，清单外 `adv_id` 保留）：
  `first_agent_id, attribution_date, unique_key, adv_id, company_id, company_name, adv_name, business_type_name, cost, no_grant_cost, grant_cost, agent_performance_cost`

### 4.2 月报 `reports/YYYY-MM.json` 与 `reports/YYYY-MM.html`

- `月份`: `YYYY-MM`
- `策略口径声明`: 明确标注固定比例合同策略仅用于对客返点估算，不代表实际平台激励或实际利润，禁止真实自动入账
- `金额单位`: 明确标注竞价（分）、流水（千分之一分）、汇总（先合计再精确半入到分）
- `月结状态`: `本月已完结`、`缺失日期`、`存在冲突`、`存在历史待核`、`存在待确认策略`、`可否月结`、`禁止自动入账原因`
- `汇总`: 全月汇总指标（含 `竞价非赠款消耗_分`、`清单外商务总消耗_千分之一分/分`、`全部商务总消耗_千分之一分/分`、`清单外不同账户数`、`清单外不同公司数` 及品牌独立列）
- `按日汇总`: 每日清单内竞价/品牌/商务、清单外商务/账户数/公司数、全部商务合计及差异
- `客户汇总`: 按 `company_id` 汇总（支持跨日转户按日归属），含策略状态、合同号、生效口径、`费率_bps`、计费基数与 `结算金额_分`（对客返点估算）
- `账户明细`: 按 `(company_id, advertiser_id)` 列出归属日期与分项消耗
- `异常与待核`: `公司冲突`、`金额不符`、`历史待核清单`、`账户历史汇总`（按公司和账户归集首末流水日、流水条数与累计额，并注明首末流水日不等于平台账户绑定日期）

### 4.3 ERP 暂存预检 `export_erp_staging(month, snapshots, policies)`

返回 `[ {"account_id": "101", "date": "YYYY-MM-DD", "spend": int, "eligible": int}, ... ]`：
- `account_id`：十进制字符串
- `spend`：当日商务总消耗（整数分）
- `eligible`：当日策略口径合格消耗（整数分，禁止使用 `bool`，校验 `0 <= eligible <= spend`）
- 存在缺策略、冲突、清单外无依据或 `spend`/`eligible` 亚分精度丢失（`% 1000 != 0`）时直接抛出 `MonthReportError` 拒绝导出，不直接写 ERP。
- 月报与暂存导出都按当日合同选定的基数逐笔核对。任一流水的合格消耗超出该笔消耗范围时，其他流水不能抵消。合同重叠标为冲突，单纯缺少合同则列为未配置。
- 同一账户在所选月内发生跨日转户时，月报仍按日归属到各公司。暂存行只含账户和日期，ERP 账户仅绑定一个客户，因此阻止整批导出，须先核对历史归属。
