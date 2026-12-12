# Workbench 连接禾序 ERP

使用支持自定义 Authorization 请求头的 MCP Streamable HTTP 客户端。生产 URL 为 ERP HTTPS 域名下的 `/mcp`。实现版本为 2025-06-18，POST 请求采用 JSON 响应，通知返回 HTTP 202。客户端可在 initialize 握手时核对协议及服务名 hexu-erp。默认使用预置 Bearer 令牌，也可启用下文的 OAuth 资源服务器。

## 配置

由管理员在 ERP 建立一个独立服务账号，如 `python3 server.py --user wb-ops --role operations`。Web 服务环境设置 `ERP_MCP_USER=wb-ops` 和 `ERP_MCP_TOKEN`（随机生成，至少 32 个字符）。请在 Workbench 的凭证设置中配置相同令牌。每个请求发送 `Authorization: Bearer <令牌>`，Content-Type 为 application/json，Accept 为 application/json, text/event-stream。握手后的请求携带 MCP-Protocol-Version: 2025-06-18。

默认只读。开通两项运营写操作时，在 Web 服务设置 `ERP_MCP_WRITES=1` 并使配置生效。服务每次检查绑定账号的当前岗位。成功的 MCP 写入记到该账号的 ERP 审计日志。单账号配置适合单个受信任的工作台。专用机器导入凭证只用于 /api/v1/import。

| 工具 | 业务操作 | 参数 |
|---|---|---|
| find_order | 按精确订单号查询行明细 | order_no |
| get_stock | 按 SKU 返回各货主和仓库的库存 | sku |
| get_settlement | 按单位查询应收或应付，金额用分 | party、side（ar 或 ap） |
| list_pending_claims | 待认领行和候选团，每页最多 50 条 | offset，默认 0 |
| claim_order | 运营归团，同一认领重放去重 | source_id、group_code |
| set_group_quota | 维护团和 SKU 的硬配额（件） | group_code、sku、capacity |

验收入口为 `python3 qa/accept_http.py --out results`，默认在隔离测试库中使用回环 TCP 请求。results/acceptance.json 记录回归、业务接口和 MCP 的预期值、实际值与请求状态。客户端适配验收须从实际 Workbench 发起握手、列出工具、查询订单和一次授权写入。OAuth 模式下使用已配置的授权服务器。

## 多账号与 stdio

为每名操作员建立独立内部 ERP 账号。在 Web 服务端以密钥配置注入 `ERP_MCP_USERS`，内容是账号名映射到独立随机令牌的 JSON 对象，每个令牌至少 32 个可打印 ASCII 字符且不含空格。启用映射后单账号配置失效。重复令牌及复用机器导入令牌均会阻止服务。每次调用按令牌绑定身份读取最新岗位和停用状态。外部客户账号无法进入内部 MCP。

仅支持标准输入输出的客户端可将程序设为 `python3`，参数为本地 `workbench_mcp.py` 绝对路径和 `--stdio`，仅注入 ERP_URL 与本人的 ERP_MCP_TOKEN。每行一个 JSON-RPC 请求，通知无返回。桥接进程通过 HTTPS 转发到同一 ERP 服务，沿用服务端授权和审计，无需挂载数据库。本机回环地址允许 HTTP。

## 额外只读工具

内部业务数据具有敏感性。默认保留原工具集。服务端设置 `ERP_MCP_EXTENDED=1` 会向全部已绑定内部 MCP 账号开放下表，包括跨客户财务与报表数据。开启前应逐一核对使用人。日期为 YYYY-MM-DD，金额为整数分。

| 工具 | 查询内容 | 参数 |
|---|---|---|
| get_overview | 分销累计、应收应付 | 无 |
| get_ad_report | 广告消耗、余额和预警 | date、balance_date |
| get_rebates | 返点核算 | date |
| get_advances | 垫款和回款 | date |
| get_deposits | 预存、分配和冲正 | date |
| get_supplier_bills | 品牌原单对账 | brand、as_of、可选 offset |
| get_dispatch_review | 误发撤销前核对订单、核销和售后，实际撤销在网页完成 | order_id |
| list_reports | 最近 80 份报表的编号和状态 | 无 |
| download_report | 已生成 XLSX 文件名及 Base64 内容，大文件宜从网页下载 | id |

## 可选 OAuth 资源服务器

保留原配置时默认关闭。以下任意变量非空即切换至 OAuth 专用模式，此时静态令牌不再提供后备登录。配置不完整时服务返回 503。先在独立环境接入可信的授权服务器，登记客户端、回调地址和资源标识。授权服务器负责用户登录、授权、PKCE、签发与撤销。ERP 仅发布资源元数据并验证令牌。使用 HTTPS，凭证由密钥管理系统注入 Web 服务。

| Web 服务变量 | 配置内容 |
|---|---|
| ERP_MCP_OAUTH_RESOURCE | 公开资源标识，如 `https://erp.example.com/mcp` |
| ERP_MCP_OAUTH_ISSUER | 授权服务器颁发方的完整 HTTPS URL，须与 iss 一致 |
| ERP_MCP_OAUTH_INTROSPECTION | 独立配置的 HTTPS 令牌内省地址，支持 client_secret_basic 和 JSON，禁止重定向 |
| ERP_MCP_OAUTH_CLIENT_ID | ERP 调用内省服务的客户端 ID |
| ERP_MCP_OAUTH_CLIENT_SECRET | 内省服务的专用机密 |
| ERP_MCP_OAUTH_USERS | 授权服务器稳定 sub 到 ERP 内部账号的 JSON 映射，如 `{"subject-01":"wb-ops"}` |

访问 `/.well-known/oauth-protected-resource/mcp` 获取资源与授权服务器信息。未认证的 MCP POST 将返回带 resource_metadata 的 401 响应。每次 MCP 请求都会在创建数据库事务前校验凭证，要求内省返回 active 为 true、iss 匹配、aud 精确包含资源标识、exp 有效、sub 已映射、scope 为字符串。若包含 nbf 则须已生效。只接受 Bearer 令牌，不接受绑定其他凭证的令牌。内省超时或响应异常时拒绝服务。

基础权限为 `mcp:read`。额外业务工具另需 `mcp:extended`，写工具另需 `mcp:write`。权限范围不足时返回 403。两项附加权限仍需管理员启用对应实例开关，账号岗位、客户隔离、停用检查继续生效。静态模式可通过删除全部六项 OAuth 配置并重启服务恢复。

验证命令为 `python3 -m unittest test_mcp_oauth test_business_channels`。自动化使用模拟内省服务，仍需在目标授权服务器验证发现、用户授权、过期与撤销。协议参考 [MCP 授权](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization)、[RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html) 和 [RFC 7662](https://www.rfc-editor.org/rfc/rfc7662.html)。

## 广告助手与分销助手

在 Workbench 建立两个独立会话，分别绑定两个专用 viewer 账号与各自的 MCP 令牌。使用固定账号名，其他账号沿用原权限，不可替代下列专用账号。两边不要共享记忆、上传目录、报表、登录密码或额外的通用 ERP 工具。启用扩展查询前先复核原有通用账号，因为开关对整个实例生效。

| 账号名 | 助手 | 可查询 | 试用问题 |
|---|---|---|---|
| agent-ads | 广告 | 消耗和余额、返点、垫款回款 | 按现行政策核对上月返点，列出缺报日期和实结差额 |
| agent-distribution | 分销 | 订单、库存、结算、待认领、经营概览、供应商原单、误发复核 | 核对一个团的退货、客户应收与品牌应付 |

服务端按认证账号返回不同的握手说明，在列举和直接调用时都检查只读工具清单。两个专用账号都不能通过 MCP 写入、下载综合报表或读取混合预存流水。执行操作记入对应账号的审计日志。范围仅限 MCP，不限制普通网页、独立机器人或其他凭证。WorkBench 中只配置专用 MCP 凭证。此设置不自动创建账号或开启任何上游连接。

政策换版先在隔离库用旧规则重算已结算期，再按合同生效日建立新版本。用切换日前后两个期间验证费率、跨档与封顶，旧期间的实结金额必须保持不变。
