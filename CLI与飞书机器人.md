# ERP 命令行与飞书机器人

## 从上传到网页修订

命令行安装在 ERP 源码目录，要求 Python 3.9 或以上。远程站点使用 HTTPS，本机演示可使用 HTTP。在一个终端运行 `python3 server.py --demo --port 8765`，另一个终端执行以下命令。

```sh
python3 erp_cli.py health
python3 erp_cli.py --demo product-add --sku SAMPLE-01 --name 冷萃茶样品 --brand 山茶
python3 erp_cli.py --demo product-get --sku SAMPLE-01
```

打开同一实例，在「商品资料」中找到 SAMPLE-01，点「编辑档案」，修改商品名称或品牌后保存。再运行最后一条命令，可在 `product.revision` 看到新版本，在 `changes` 看到修改人及前后值。网页保留原 SKU 和已生成的海报快照。商品资料的品牌字段与开团的结算品牌分别管理。

正式站点通过 `ERP_URL` 指定。查询或商品建档使用 `--user` 或 `ERP_CLI_USER` 选择已有岗位账号并交互输入密码；自动化可从密钥管理器注入 `ERP_CLI_PASSWORD`。权限与网页登录一致。

| 命令 | 用途 |
|---|---|
| `python3 erp_cli.py --user ops orders --query GR-001 --limit 50` | 查询订单，后续页沿用条件，把返回的 next_offset 传给 --offset |
| `python3 erp_cli.py --user ops stock --sku SAMPLE-01` | 按 SKU 查看各仓及货主的实存、占用和可用 |
| `python3 erp_cli.py import batch.json` | 上传业务批次，读取环境变量 ERP_IMPORT_TOKEN，可用短横线从标准输入读 JSON |
| `python3 erp_cli.py bot` | 在配置好的机器人主机上持续监听飞书私聊 |

批次使用 `{"kind":"orders","rows":[...]}` 结构。服务端须在 ERP_IMPORT_KINDS 中开放该类型，字段对应 [OpenAPI](openapi.json)。金额单位为整数分，订单和银行流水使用稳定的来源编号。上传失败可根据退出码及标准错误处理；成功会在标准输出返回 JSON 回执。商品建档与修订使用自己的岗位权限，批量导入走按类型授权的机器接口。

## 在飞书私聊查询

1. 在公司飞书应用启用机器人，为机器人配置长连接订阅 `im.message.receive_v1`，授予接收用户发给机器人的单聊消息、以应用身份回复消息的权限。按公司的应用发布流程使权限生效。机器人主机需能访问 ERP 和飞书，安装并配置官方 `lark-cli` 的应用身份。实现已用 1.0.98 的命令和事件结构核验。
2. 在 ERP 给机器人建立独立的 `viewer` 账号。为机器人进程注入下列环境变量，先运行 `python3 erp_cli.py bot-check` 查看分项 JSON，再启动 `python3 erp_cli.py bot`。预检使用机器人自身信息接口、事件与回复预演、白名单格式和一次 ERP 只读查询；真实投递由测试员工单独验收。退出码 0 表示本机预检全部通过。机器人进程可部署在单独主机上，不需要挂载 ERP 业务数据库。
3. 将允许访问公司内部数据的同事在**该飞书应用**下的 open_id 加入白名单。让其中一人在机器人单聊中发送 `帮助`、`库存 TEA-001`、`订单 DX-11002` 或 `商品 SAMPLE-01`，示例编号需替换为该 ERP 库内存在的值。回复订单行的 SKU、状态、数量，或仓库的实存/占用/可用，或商品名称、品牌和修订号。

| 环境变量 | 设置 |
|---|---|
| ERP_URL | ERP 站点根地址 |
| ERP_FEISHU_ERP_USER、ERP_FEISHU_ERP_PASSWORD | 独立只读账号及其密码 |
| ERP_FEISHU_ALLOWED_OPEN_IDS | 逗号分隔的授权员工 open_id |
| ERP_FEISHU_STATE | 可选。用于重启后识别已处理消息的 SQLite 文件，默认位于 ~/.local/state/hexu-erp/feishu-receipts.sqlite3 |

群消息与未授权用户的消息会被跳过。机器人按原消息去重。回复未确认会用同一个幂等键再试一次；如仍未收到，用户可发送一条新查询。离线期间的事件补送需在目标飞书租户实际验收。定时群日报使用独立的 [Webhook 通道](NOTIFICATIONS.md)。

## 数据使用范围

当前权限面向同一公司的员工。真实账务上线前，应按来源单号核对一个完整已结算团和一个广告账期，覆盖退款、冲正、币值单位及期末余额；同时在目标主机完成峰值读写和异机恢复。建议把验收时允许的延迟、数据丢失窗口和恢复时限与实际测量值放在同一张表内。

## 飞书电子表格作为数据源

`sheet-import` 由操作员指定一张普通电子表格、一个工作表和一个明确的矩形区域。飞书账号必须能读取这张表。表格中的客户和账号归属由业务人员确认；ERP 的金额列按整数分填写，日期及长编号使用文本。账单示例分成账户（accounts）、日消耗（spend）、钱包余额（wallets）三个区域，每个区域含自身表头。

```sh
python3 erp_cli.py sheet-import --spreadsheet-token "$SHEET_TOKEN" --sheet-id "$SHEET_ID" --range A1:D2 --kind spend
```

未设置 ERP_IMPORT_TOKEN 时只在本机核对表格，结果含 local_only。提交前，先在操作员环境设置 ERP_URL 和受限 ERP_IMPORT_TOKEN，再执行上面的预览命令。ERP 将收到本批数据以生成预览凭证，预览不入账。核对表格、类型、行数和摘要，把返回的 digest 与 preview_token 分别保存在 PREVIEW_DIGEST 和 PREVIEW_TOKEN，原命令追加 `--apply --expect-digest "$PREVIEW_DIGEST" --preview-token "$PREVIEW_TOKEN"` 才能提交。如预览过期或遇到冲突，必须重新预览核对。不得把凭证提交到仓库。

消耗 A 改 B 后确需恢复为 A 时，在预览和提交两次命令中都加上 `--revision-id fix-20261212-01 --revision-reason "核对账单后恢复原金额"`。修订号每次纠正独立，重投同一次修订沿用相同编号和原因。飞书表格版号只用于核查，不自动当作业务修订号。

先登记 accounts，再登记 spend 与 wallets。在网站「消耗与余额」选择相应日期，核对当日、月累计、钱包余额与快照日期。完全相同的批次重投会返回重复回执。

此流程用于指定范围的单次导入。来源若是飞书多维表格（Bitable），要另行核实表类型、字段和授权，再接入记录接口。签名群日报和员工私聊查询各自独立运行。

## 业务汇总与授权

| CLI 子命令 | 飞书私聊 | 口径 |
|---|---|---|
| `pending --offset 0` | 待认领 | 待认领订单行，CLI 使用 next_offset 翻页 |
| `alerts` | 余额预警 | 昨日消耗、今日余额，包含缺失信息、快照日期和共享钱包待分配等提醒 |
| `overview` | 经营汇总 | 累计净销售、应收应付余额、缺少零售价的行数 |

例如运行 `python3 erp_cli.py --demo alerts`。CLI 金额单位为分，机器人显示元。机器人最多列出 8 行。

上述三条飞书指令默认关闭。将有权查看跨客户经营数据的员工 open_id 同时加入 ERP_FEISHU_ALLOWED_OPEN_IDS 和 ERP_FEISHU_REPORT_OPEN_IDS，均用逗号分隔。普通白名单用户保留原有订单、库存、商品精确查询。

## 手机和电脑共用的飞书入口

手机从飞书私聊进入，电脑可从同一个机器人或内部 ERP 网站进入。两端查同一套业务数据，飞书可返回短文本或卡片，网页负责筛选、导出、录入和审批。飞书聊天历史与网页助手分别保留，不同步会话。可在飞书工作台配置网页入口。

### 启用分业务查询

机器人进程使用已有只读服务账号和私聊白名单。增加以下环境变量后重启机器人。示例中的标识均为占位符。

```ini
ERP_FEISHU_ALLOWED_OPEN_IDS=ou_ads,ou_distribution,ou_manager
ERP_FEISHU_AGENT_SCOPES={"ou_ads":["ads"],"ou_distribution":["distribution"],"ou_manager":["ads","distribution"]}
ERP_FEISHU_WEB_URL=https://erp.example.com
```

- 仅将有权查看所属业务跨客户数据的内部员工加入对应权限组。启用后以业务分组替代旧汇总名单，原有精确查询也受分组限制。未分组用户没有查询权限。未设置分组变量时保留旧版行为。
- 发送「菜单」查看本人可用查询。广告可发「广告 昨天的消耗」「广告 查询返点」「余额预警」，分销可发「分销 待认领」「分销 库存 SKU-001」「订单 DD-001」。飞书使用内置只读查询，不把消息转发给外部大模型。机器人仅接收授权用户私聊，保留消息去重。
- 网页根地址可选，只填对应内部 ERP 的 HTTPS 站点。没有正式站点先省略，不填公开演示地址或回环地址。通过助手查询时，支持的结果可带业务页链接，广告页带入查询日期。收件人需另行登录 ERP，链接不传递登录权限。
- 上线前使用广告、分销、双岗和未授权四类员工在手机及电脑分别测试，确认查询范围、日报日期、网页登录和重复消息。私聊查询使用机器人只读账号，网页登录后使用个人账号。

## 飞书网页登录与卡片

1. 在内部正式站点启用 HTTPS，反向代理转发原始 Host，访问日志只保留路径，不记录授权回调查询串。使用独立窗口或飞书内置浏览器，ERP 禁止第三方 iframe 嵌入。
2. 为飞书自建应用配置网页入口。手机使用 `https://erp.example.com/auth/feishu/start?view=mobile`，电脑可用 `https://erp.example.com/auth/feishu/start?view=dashboard`。重定向地址填 `https://erp.example.com/auth/feishu/callback`。将示例域名全部替换为同一内部站点。
3. 仅向 web 进程注入以下配置，保留安全 Cookie。已有部署先运行初始化迁移再更新 web。密钥由部署环境注入，禁止提交到仓库。

```dotenv
ERP_SECURE_COOKIE=1
ERP_FEISHU_SSO_ORIGIN=https://erp.example.com
ERP_FEISHU_SSO_APP_ID=cli_example
ERP_FEISHU_SSO_APP_SECRET=REPLACE_IN_PRIVATE_ENV
ERP_FEISHU_SSO_TENANT_KEY=example_tenant
ERP_FEISHU_SSO_USERS='{"ou_example":"alice"}'
```

4. 使用该应用对应的 open_id 一对一绑定已有的启用员工。拒绝管理员、客户、停用账号及其他租户。不会自动开户。网页延用 ERP 岗位权限，内部只读员工可能看到广告与分销两类数据。机器人分组不会限制网页范围。未获准查看完整后台的员工请勿绑定。
5. 先验证网页授权，再在已启用业务分组的机器人进程中设置 `ERP_FEISHU_CARDS=1` 及同一站点的 `ERP_FEISHU_WEB_URL`。私聊发送「菜单」或「广告 昨天的消耗」，检查卡片上的工作台和明细按钮。卡片只跳转，不执行写操作。关闭卡片可恢复文字回复。
6. 登录验证有效期五分钟，同一浏览器请完成最近一次登录。授权回调只能使用一次。更改映射并重新加载配置会使全部飞书登录会话失效。离职时同时停用 ERP 员工、移除网页登录映射和私聊白名单并重启对应服务。

本地演示仅验证布局、查询和模型切换。运行 `python3 -m unittest test_feishu_sso test_feishu_bot test_feishu_cards` 可验证模拟身份响应、重放保护与卡片构造。上线前另需用真实租户验证手机、电脑授权回跳、卡片呈现及未授权用户拒绝访问。
