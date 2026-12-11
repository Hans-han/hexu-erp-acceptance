# Workbench 连接禾序 ERP

使用支持自定义 Authorization 请求头的 MCP Streamable HTTP 客户端。生产 URL 为 ERP HTTPS 域名下的 `/mcp`。实现版本为 2025-06-18，POST 请求采用 JSON 响应，通知返回 HTTP 202。客户端可在 initialize 握手时核对协议及服务名 hexu-erp。此版支持预置 Bearer 令牌，面向采用这种认证方式的客户端。

## 配置

由管理员在 ERP 建立一个独立服务账号，如 `python3 server.py --user wb-ops --role operations`。Web 服务环境设置 `ERP_MCP_USER=wb-ops` 和 `ERP_MCP_TOKEN`（随机生成，至少 32 个字符）。请在 Workbench 的凭证设置中配置相同令牌。每个请求发送 `Authorization: Bearer <令牌>`，Content-Type 为 application/json，Accept 为 application/json, text/event-stream。握手后的请求携带 MCP-Protocol-Version: 2025-06-18。

默认只读。开通两项运营写操作时，在 Web 服务设置 `ERP_MCP_WRITES=1` 并使配置生效。服务每次检查绑定账号的当前岗位。成功的 MCP 写入记到该账号的 ERP 审计日志。一个实例的这一组凭证代表同一个 ERP 服务账号，适合单个受信任的工作台。专用机器导入凭证只用于 /api/v1/import。

| 工具 | 业务操作 | 参数 |
|---|---|---|
| find_order | 按精确订单号查询行明细 | order_no |
| get_stock | 按 SKU 返回各货主和仓库的库存 | sku |
| get_settlement | 按单位查询应收或应付，金额用分 | party、side（ar 或 ap） |
| list_pending_claims | 待认领行和候选团，每页最多 50 条 | offset，默认 0 |
| claim_order | 运营归团，同一认领重放去重 | source_id、group_code |
| set_group_quota | 维护团和 SKU 的硬配额（件） | group_code、sku、capacity |

验收入口为 `python3 qa/accept_http.py --out results`，默认在隔离测试库中使用回环 TCP 请求。results/acceptance.json 记录回归、业务接口和 MCP 的预期值、实际值与请求状态。客户端适配验收须从实际 Workbench 发起握手、列出工具、查询订单和一次授权写入。如客户端仅支持 stdio 或只接受 OAuth 自动发现，需要适配其连接方式。
