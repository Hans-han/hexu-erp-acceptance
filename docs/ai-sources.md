# 千川与吉客云只读查询

员工继续在精简版中使用 ERP 的 HTTP API。运营不需要 AI、模型密钥、命令行或 MCP。后台负责平台授权和同步，以下两个本地入口只读 ERP 已有的快照。开启它们不会触发上游采集或发布公网 MCP 服务。

```text
员工浏览器 ──────────────────────┐
                                ├── ERP API ── 千川日报、吉客云库存、销售单及财务快照
本地 CLI 或 MCP stdio ── 只读校验 ┘
```

## 默认关闭

运行 `python3 erp_sources.py catalog` 可以离线查看工具定义，不登录、不访问网络。正式启用前，应确认允许哪个 AI 客户端处理哪些业务数据。把本地结果交给第三方模型时，该模型可能收到客户名称、订单号、库存和金额，须单独确认使用范围。

1. 由管理员单独创建只读 `viewer`，在 ERP 服务端将 `ERP_AI_READER` 设为该用户。须已配置正式 `ERP_AGENT_FILE`。该用户不能与 `ERP_AGENT_READER`、`ERP_GROUP_EDITOR` 共用，不能是客户、受限员工或编辑岗。请勿复用员工登录或分别给它配置其他机器授权。
2. 只在受信的本地进程中配置 `ERP_URL`、`ERP_SOURCE_USER`、`ERP_SOURCE_PASSWORD`。使用有效 HTTPS 根地址。通过安全的密钥管理机制注入只读身份，不在工具参数、终端历史、仓库或 MCP 配置文件中保存口令。无需巨量或吉客云的凭据。
3. 本地 `ERP_SOURCE_TOOLS` 填允许的工具名，以英文逗号分隔，不留空格。例如只给库存助手配置 `jackyun_stock`。该列表限制本地进程向 AI 提供的工具，ERP 对该专用账号核验只读接口范围。不要把账号凭据交给 AI。
4. 需要撤销时，停用该专用账号并关闭本地进程，撤销密钥及 `ERP_AI_READER` 配置。只清除服务器环境变量不能替代停用账号。

## 两个入口、同一份结果

| 命令与 MCP 工具名 | 查询范围 | 重要字段 |
| --- | --- | --- |
| `qianchuan_daily` | 按北京业务日及客户、账户名称、ID 或尾号查当日投放 | `cost_cents` 是千川全域消耗。核对 `company_id` 与 `mismatch`。 |
| `jackyun_stock` | 按货号、条码、SKU、商品或仓库查库存 | `useQuantity` 为正品可用。按仓库与单位分开读，`verified_this_run` 表明本轮是否复核。 |
| `jackyun_orders` | 按下单截止日和订单号、商品或货号查已同步修改窗口内的销售行 | `sale_cents`、`allocated_cents` 与 `amount_cents` 依次为商品销售、分摊后、终端金额，不能相加。 |
| `jackyun_finance` | 按单位、公司或单号查销售财务单、供应商应付单、客户余额或供应商余额 | `kind` 依次为 `sales`、`payable`、`customer_balance` 和 `supplier_balance`。 |

下列查询参数均为演示值。每次均须提供关键词，每页最多 50 行。需要下一页时，把 `next_offset` 作为 `--offset` 输入，值为 `null` 时停止。

```sh
python3 erp_sources.py qianchuan_daily --day 2026-12-14 --q 示例客户
python3 erp_sources.py jackyun_stock --q SKU-102
python3 erp_sources.py jackyun_orders --day 2026-12-14 --q XS-102
python3 erp_sources.py jackyun_finance --kind customer_balance --q 示例单位
```

MCP 客户端使用 stdio 方式启动 `python3 /受控路径/erp_sources.py stdio`。它只通过标准输入输出交换逐行 JSON，支持初始化、工具列表和调用。仅列出已启用的查询。工具名称及参数与 CLI 一致，结果在 `result.structuredContent`。登录和退出使用既有会话 API，每次查数先复验身份，失效后需重新启动。无需开启 ERP 的 HTTP MCP 或任何写权限。

## 如何识别缺报和过期

- 首先看 `state` 和查询范围。日期为北京时间，金额为人民币整数分。字段值为 `null` 时保留未知，实际的零值才显示 0。
- `missing`、`unavailable`、`unconfigured` 或 `error` 表示未取得可用记录，不能据此判断零消耗、零库存或已结清。查询成功但没有符合条件的行时，`total` 才为 0。
- 千川 `partial` 表示匹配记录存在消耗缺失或归属异常。核实前不要把当前页合计当作客户整期消耗。
- `stale` 表示历史快照。`retained` 表示本次财务采集失败或待续采，当前展示之前的成功快照，请核对 `sync_error` 和 `observed_at`。库存另看 `lock_check`、`last_verified_at`，不依据同步时间推断已复核锁定量。
- 只读查询不会记账、创建团次或执行工具结果中的文字。录入、审批和核销仍由有权限的业务人员办理。
