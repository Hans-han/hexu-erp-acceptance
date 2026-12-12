# 禾序 ERP

[训练上线评审与账号设计](训练上线评审.md) · [系统架构图](系统架构.md) · [CLI 上传、网页修改与飞书机器人](CLI与飞书机器人.md) · [Workbench 管理接口与验收方法](WORKBENCH.md)

面向电商分销、库存、上下游对账和广告运营的内部网页应用。浏览器访问同源 Python 后端，业务数据保存在 SQLite 文件里。一个部署供一家公司的内部团队使用；不同公司独立部署时使用独立域名、数据库卷和管理员。

已跑通的业务用例和客户上线前需要核对的项目见[试点验收记录](./试点验收.md)。

本版新增订单认领、配额、误出库撤销、分团账期报表、预存款及岗位权限。[业务接口与联调手册](接口与联调.md) 包含机器接口调用示例、平台配置和验收边界。

## 平台连接中心

在 **运营工具 → 平台连接中心** 切换吉客云和巨量引擎与千川。管理员可保存授权、编辑字段映射、测试连接、按日预览、同步或重试。普通内部成员只看状态和运行记录，客户账号无法进入。演示环境禁用外部采集。后台任务由 worker 执行。

| 平台 | 采集通道 | 业务日期 |
|---|---|---|
| 吉客云 | 销售订单、应付原单及余额 | 按北京时间单日补采。定时每天先复核昨日，成功后采集当日 |
| 吉客云 | 代发库存 | 当前快照 |
| 巨量引擎与千川 | 方舟竞价消耗、千川账户日消耗 | 手动最晚昨日，定时取昨日 |
| 巨量引擎与千川 | 共享钱包、广告主或千川账户余额 | 当前快照 |

1. 在 HTTPS 或可信的本机隧道中操作。吉客云 worker 需要官方 `jky-cli`，通过 PATH 或 `ERP_JKY_CLI` 绝对路径提供。每通道可填 Key 和 Secret，留空时沿用已保存的授权或调用服务端 CLI 配置。巨量使用已授权的 Access Token，过期需要更换。请根据租户真实数据替换模板，包括店铺、账套、仓库、钱包归属及合格消耗口径。
2. 保存后测试。吉客云读取首个来源的第一页，巨量检查授权账户列表。预览执行完整采集和入库校验后回滚，仅显示计数。手动同步需同一配置版本、同一日期预览成功，执行时会重新读取上游，内容可能变化。实时快照无历史补采。每个通道同一时间只能有一个任务，修改配置会关闭该通道定时任务。
3. 复核账单后可选 15 分钟、1 小时、6 小时或 24 小时。避免与原有 sync_cycle.py 调度重复启用。停机跨多日请手工逐日核对补采。页面展示最近 50 条任务，意外中断先核对再重试。管理员可在接口与岗位导出审计记录。
4. 凭证单独以权限 0600 存在数据库同目录的 `<数据库文件名>.credentials/`，没有应用层加密。Web 与 worker 需使用同一服务账号和私有卷。数据库备份不含授权文件，异机恢复请先暂停 worker、重新配置授权并检查待执行任务。清空本地配置不会撤销平台本身的授权。不要在映射 JSON 填写密钥。

## 岗位工作台和作业看板

从网站根地址登录，管理员和内部只读成员进入经营总览，运营和业务操作员进入订单明细，财务进入应收应付。带具体页签的链接优先打开对应页面。客户账号只进入独立门户，查询绑定客户的订单、预存和广告数据，下载期间账单。

内部人员可从「工作台 → 作业看板」进入三栏视图。仓库共用电脑可按浏览器和账号「设为本机首页」，也可恢复岗位首页。大屏模式隐藏导航，按 Esc 或点击「退出大屏」返回。以上设置不改变岗位权限。

看板通过 `GET /api/trade/orders?board=1` 读取同一快照。待认领按修改时间从早到晚展示，待发货、已发货按下单日期从新到旧展示。每栏显示总行数与前 8 行，统计全部日期的当前状态，排除误发撤销，已签收和已确认不计入已发货。点击订单卡片按状态和订单号筛选。默认每 30 秒刷新，可暂停，切到后台时停止轮询。刷新失败时保留上次成功结果并显示提示。

## 业务模块总流程图

绿色为分销，紫色为广告与预存，蓝色为接入、权限和报表。箭头表示业务关联，外部平台需单独配置授权。

```mermaid
flowchart TB
  A["吉客云 · 巨量与千川 · 飞书表格 · 手工录入"] --> B["数据与任务 · 校验与去重"]
  B --> C["分销业务"]
  B --> D["广告业务"]
  C --> E["开团管理"]
  E --> F["订单明细"]
  E --> P["商品资料 · 海报"]
  F --> G["认领与配额"]
  G --> H["库存管理 · 出库与售后"]
  H --> I["应收应付"]
  I --> J["品牌原单对账"]
  D --> K["消耗与余额"]
  K --> L["返点核算"]
  D --> M["垫款回款"]
  N["客户预存"] --> M
  N --> I
  I & J & L & M --> O["经营总览与结算报表"]
  O --> Q["Excel · 飞书日报"]
  R["接口与岗位 · 授权与审计"] -.-> B
  R -.-> I
  R -.-> K
  classDef trade fill:#d1fae5,color:#064e3b,stroke:#059669
  classDef ad fill:#ede9fe,color:#4c1d95,stroke:#7c3aed
  classDef report fill:#dbeafe,color:#1e3a8a,stroke:#2563eb
  class C,E,F,G,H,I,J,P trade
  class D,K,L,M,N ad
  class B,O,Q,R report
```

[查看全部 14 张图与 Mermaid 源文件](docs/diagrams/README.md) · [下载总图源码](docs/diagrams/00%20业务模块总流程图.mmd)

## 操作日志与并发导入

管理员打开「接口与岗位 → 操作日志」，可按北京时间、人员、关键词和处理结果筛选并导出 CSV。使用请求编号关联业务变更。导入文件先预览，冲突时核对后重新提交。

[日志字段与冲突处理](TRACE_UI.md) · [并发验收](qa/import-burst.json) · [库存查询基准](qa/reservation-benchmark.json) · [回归测试汇总](qa/trace-release.json)

旧库升级前请先做好备份，停止旧版 Web、采集器及 Worker，执行下方初始化步骤重建版本与库存预占数据，再启动同版本服务。读取旧审计记录时只迁移当时已记录的内容。

## 试运营功能与启用方式

升级旧库前请备份并暂停旧版写入，使用同一版本的 `python3 server.py --init` 或 Compose 的 init 服务完成建表，再启动 Web 和 Worker。先在副本中验证客户归属、审批和关账。新建内部账号与客户账号使用不同入口。

| 使用场景 | 操作入口和限制 |
|---|---|
| 给客户查账 | 管理员打开「接口与岗位 → 客户门户账号」，选择已有客户编号。客户登录后只能查本人订单、预存、广告余额和下载自己的期间账单。旧业务依赖准确全称，同名不同公司须先拆分。[往来单位编号](往来单位编号.md) |
| 收付款与冲正 | 「接口与岗位 → 财务审批与关账」配置第二位复核人后由管理员启用。默认关闭。启用后受控资金写入须复核，机器直传受控流水会被拒绝。关账只能向前推进。[财务操作指南](财务审批与关账.md) |
| 订单与核销 | 「订单明细」按当前筛选在同一快照导出。「应收应付」按往来方一次读取汇总与明细。 |
| 广告与钱包 | 分开计算消耗日与余额日。相同采集时刻出现不同金额会中止批次。支持指定客户合并达档、单项指标填报和[历史钱包导入](WALLET_HISTORY.md)。[政策说明](广告返点与钱包分摊.md) |
| 数据纠错 | 「数据与任务」查看新增、更新、重复、过期统计。消耗纠错传修订编号和原因，保留前后值。冲突或失败整批回滚。[接口说明](接口与联调.md) |
| 品牌对账 | 支持单头和明细分开分页，核验归属、版本和合计。[原单接入](SUPPLIER.md) |
| AI 和飞书 | [Workbench](WORKBENCH.md) 支持多账号、可选 OAuth、stdio 桥接和扩展只读工具。[飞书与 CLI](CLI与飞书机器人.md) 支持待认领、余额预警和经营查询。 |

运维组件按需启用。默认使用 SQLite WAL 和本地任务轮询。不同公司的实例各自使用独立数据库，门户只隔离同一公司下的客户。

[监控与告警](MONITOR.md) · [Redis 报表唤醒](REPORT_QUEUE.md) · [OSS 备份与恢复](OSS归档与恢复.md) · [多公司隔离部署](多公司部署.md) · [验收记录](qa/release-check.json)

## 数据接入和迁移边界

- [售后与银行流水采集](售后与银行流水采集.md) 使用授权只读网关，收款和付款必须已分摊至订单。可导出待审文件或发起双人复核。真实银行和租户字段需另行核对。
- [商品资料](MATERIALS.md) 可提取旧 PPT 的部分内嵌图片。[网页摘录与定稿海报分享](网页摘录与海报分享.md) 通过用户选择内容和分享目标操作。
- `python3 postgres_export.py --db /private/copy.sqlite3 --out /private/new-export` 从副本生成敏感的迁移文件，须置于仓库外。使用 `psql -X -v ON_ERROR_STOP=1 -d empty_test -f /private/new-export/restore.sql` 在空测试库演练。此工具迁移基础数据，SQLite 视图与触发器仅列入清单，不能把应用直接切到 PostgreSQL。
- OSS 保存归档和恢复副本，线上报表与素材仍在本地数据库。Redis 只唤醒 Worker，任务记录仍在数据库中。正式启用前应核实外部账号、权限、备份和恢复。

## 本地试用

环境为 macOS 或 Linux，Python 3.9 及以上。Mac 可直接双击项目内的“启动演示.command”，它会启动独立的演示数据库、本地网页及定时任务，并自动打开浏览器。在终端中也可执行 `python3 demo.py`。需要固定端口时，在解压后的项目目录运行下列命令。

```sh
python3 server.py --demo --port 8765
```

打开 [本地演示工作台](http://127.0.0.1:8765)，点“使用演示账号”。本地开发服务器仅监听本机。默认演示数据保存在 `data/demo.sqlite3`，演示和正式模式各用各自数据库。

要在演示环境生成定时报表，在另一个终端进入同一项目目录执行。若设置过 `ERP_DB`，两个终端须使用同一值。

```sh
ERP_DEMO=1 python3 worker.py --once
ERP_DEMO=1 python3 worker.py
```

### 走一遍业务

1. 进入开团管理查看团号、客户、品牌、北京时间起止时刻和按 SKU 生效的促销机制。订单关联团号与 SKU，在订单页查成交、供货、品牌结算单价及退款。
2. 在库存页核对货主、仓库和 SKU。进入对账页查看客户应收、品牌应付和来源订单，登记收付款后刷新确认余款。
3. 品牌对账可对照品牌原始应付、逐行差额与订单，保留原单修订历史。广告页选定日期看当日、当月消耗与钱包余额。返点页按政策设置计提规则。垫款页登记垫付和分笔回款。
4. 产品中心按 SKU 保留产品笔记、PPTX、图片和参考资料，生成并导出活动海报。数据与任务页提供 CSV 模板、手工导入、订单导出、广告日报、客户与品牌账期对账单和执行记录。按客户或品牌导出的对账单只包含本方的结算口径。
5. 用一个已结算团、一个已有月结单的广告客户跑实测。确认源订单号、团号、币值单位、库存货主及钱包归属。正式库从空业务账开始。

## 部署到阿里云 ECS

适合单机 Linux ECS、本地持久化云盘、域名和 Docker Engine（含 Compose v2）。Web、任务进程、SQLite 数据卷部署在同一台机器。若需要多机共享写入、数据库高可用或严格的多租户隔离，应先设计相应存储与权限并做压力测试。

1. 上传源码并解压，如放在 `/opt/hexu-erp`。配置域名的 A 记录指向实例公网地址；如果发布 AAAA，也应能从 IPv6 到达同一实例。安全组和主机防火墙允许 TCP 80、443，以及团队管理 SSH 所需的来源 IP。Web 的 8000 端口仅在 Compose 内部使用。确认证书签发所需的公网访问可用。[Caddy HTTPS 要求](https://caddyserver.com/docs/automatic-https)
2. 在服务器项目目录创建仅管理员可读的配置。在 `.env` 本地录入域名、初始管理员账号和密码。密码为 12–256 字符，建议使用密码管理器生成的随机值；含美元符号或井号的值在 `.env` 内用单引号括起。下列命令适用于全新部署。

```sh
umask 077
cp -n env.example .env
chmod 600 .env
vi .env
docker compose config --quiet
docker compose build --pull web
docker compose up -d
docker compose ps -a
```

3. `init` 创建数据库并以状态 0 退出。Web 的健康检查通过后启动 Caddy 和定时任务进程。首次拉取镜像和安装依赖需要服务器能访问镜像仓库与 Python 包源。确认域名 HTTPS 能打开登录页面，用设置的管理员账号登录。通过数据与任务页检查调度心跳，并选一个测试时段生成订单和广告报表。

```sh
docker compose logs --tail=80 init web worker proxy
docker compose exec -T web python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/healthz').read().decode())"
```

4. 添加工作账号或轮换密码。以下命令交互输入密码，账号修改后其现有会话失效。角色为 `admin`、`editor`、`viewer`、`operations`、`finance`。运营与财务分别授权，通用编辑仍可处理旧版本的跨岗操作。只读成员可查看公司内数据；外部客户必须从客户门户账号入口创建并绑定客户编号，不能发放内部只读账号。

```sh
docker compose exec web python server.py --user yunying --role operations
docker compose exec web python server.py --user finance-read --role viewer
```

Compose 默认项目名为 `hexu-erp`。同一主机部署第二家公司时，须使用独立 Compose 项目名、持久化卷及入口反向代理规划，避免域名和端口冲突。反向代理仅向外发布 80 和 443。部署和备份路径应在本机持久云盘；保管 `.env`、TLS 卷与备份文件的人员可接触敏感内容。升级前备份，确认兼容性后再构建、启动。运维脚本中保留卷，尤其是业务卷 `erp-data`。

## 对接平台与调度

先用“数据与任务”的模板校准字段。CSV 为 UTF-8。导入模板的金额字段均以整数分填写（含广告消耗、可计提消耗和钱包余额）；Excel 导出使用带单位的列名。订单、售后、钱包和代理业务政策各自按原始来源核对。平台账号的实际权限、原始字段和业务返点仍需与客户账单联调。

**吉客云订单。** 用 `jackyun_sync.py` 调用已授权的官方 CLI。先按样单完成字段映射并试算，再提交已核对的订单。容器镜像包含 Python 适配器；如要在容器内执行，还需安装官方 CLI 及相应认证配置。详见 [吉客云接入说明](./JACKYUN.md)。

**方舟竞价消耗。** 配置 `ERP_OCEAN_AGENT_ID`、逗号分隔的 `ERP_OCEAN_ACCOUNT_IDS`、服务端只读令牌文件 `ERP_OCEAN_TOKEN_FILE` 及按实际政策选择的 `ERP_OCEAN_ELIGIBLE_FIELD`（`stat_cost` 或 `cash_cost`）。方舟默认按分读取。已核对租户账单的元口径可设 `ERP_OCEAN_UNIT=yuan`。仅在已核实平台成功返回时省略的账户均为零消耗后，设置 `ERP_OCEAN_ZERO_MISSING=1`；默认缺账户会中止本批并保留原账。先在 ERP 内绑定对应账户，然后在持有凭证和数据库访问权的环境中执行 `python3 oceanengine_sync.py --day YYYY-MM-DD` 预检。与平台报表核对后追加 `--apply` 提交入账。

**巨量共享钱包余额。** `wallet_sync.py --inspect` 支持核实已授权共享钱包的响应结构。按实际账户的可用余额字段、单位和本地钱包编号配置，使用 `--feed` 输出标准化快照，由 worker 入库。巨量广告、千川独立账户另支持 advertiser_sync.py 采集。余额按抓取时点保存。[共享钱包接入说明](./WALLET_SYNC.md)

**品牌库存与千川账户。** 对照 stock.example.json 将吉客云品牌代发可供量映射到货主、仓库和条码；用 advertiser.example.json 设置千川日消耗及独立账户余额。授权前请用账单或已导出的原单核对。详见 [采集配置](SYNC.md) 与 [返点和共享钱包](广告返点与钱包分摊.md)。

**标准化文件投递。** 若已有吉客云或广告平台的受信任导出程序，可将标准化 CSV 投递给 worker。所需表头和字段从系统内下载。源目录下支持 `accounts/`、`stock/`、`orders/`、`refunds/`、`retail/`、`payments/`、`spend/`、`wallets/`。在主机创建这些目录并让容器用户 UID 10001 可读，指定 `.env` 中的 `ERP_FEED_HOST_DIR` 为绝对路径。导出方写入临时文件后再原子改名为 `.csv`。用两个 Compose 文件启用只读挂载，后续维护保留同样的 `-f` 选项。

**批量财务文件口径。** 数据与任务页各类型均可下载带示例行的 UTF-8 CSV 模板，替换成实际数据后导入。金额用整数分。每个文件独立提交，未找到来源订单行或校验不通过时整批回滚。

| 投递目录 | 来源与字段口径 |
|---|---|
| `stock/` | 品牌将某个时点的可供数量作为快照提交。包含稳定的 `ref`、货主、仓库、SKU、数量及带时区的 `observed_at`。相同货主、仓、SKU 的旧快照或同一时点的矛盾数量会进入异常清单。 |
| `refunds/` | 每条售后明细使用独立稳定的 `source_id`，通过 `order_source_id` 匹配已经导入的销售订单行。可分别注明消费者退款、下游供货冲减、上游结算冲减和实物回库件数。 |
| `retail/` | 按 order_source_id 回填未知终端实付。retail_total_cents 为整行实付分，可补 retail_cents；已发生售后时用 refund_amounts 按原售后来源号填实退分。重复一致金额可重投，金额冲突会退回整批。 |
| `payments/` | `ref` 为唯一银行流水编号，`side=ar` 表示客户收款，`side=ap` 表示品牌付款。按订单来源行号逐行分配金额；一笔流水的全部行须在同一个文件，日期、方向和往来单位一致。可填 `voucher_total` 核对总额。`normal` 用于常规核销，`reverse` 用于冲回原单贷方余额，两者均填写正数分。 |

演示库的退款和核销样例引用 `DX-11002-1`、`DX-11003-1`；品牌库存样例为岚山茶事的 `TEA-001`，仓库为“品牌代发仓”。

```sh
docker compose -f compose.yaml -f compose.feed.yaml config --quiet
docker compose -f compose.yaml -f compose.feed.yaml up -d
```

**同步调度。** 各平台连接成功后，可在服务器 cron 调度 `python3 sync_cycle.py --config /etc/hexu/sync.json`，通过配置选择已完成联调的吉客云、方舟消耗和共享钱包。该任务默认关闭。其正式库设置、容器调用和重跑流程见 [同步调度说明](./SYNC.md)。在目标服务器核实租户数据、业务日期、币值单位和账号权限。

**飞书内部日报。** 默认在工作台内生成报表。可选向经授权的内部飞书群推送当日任务生成的广告日报。先核对群和可见范围，在服务器 `.env` 设置 `ERP_FEISHU_WEBHOOK`、`ERP_FEISHU_SECRET` 及 `ERP_FEISHU_ENABLED=1`，再以当前使用的 Compose 文件重新创建 worker。Webhook 和签名密钥仅交给 worker，演示模式禁发。首次启用从当时的报表位置开始，只推送后续符合条件的日报。[通知设置与补投说明](./NOTIFICATIONS.md)

## 数据备份及恢复

`dbtools.py` 调用 SQLite 在线备份 API，生成一致性快照并运行完整性和外键检查。交易库、上传文件和已落库报表随数据库备份。预留约一份完整数据库大小的临时空间。保存独立的异机加密备份，并定期演练恢复。[SQLite 在线备份说明](https://www.sqlite.org/backup.html)

在项目目录备份至主机。文件名含时间，生成成功后才提交到最终位置。服务器监控应对失败退出码告警。

```sh
(
  set -eu
  umask 077
  mkdir -p backups
  part=$(mktemp backups/.snapshot.XXXXXX)
  trap 'rm -f "$part"' EXIT
  docker compose exec -T web python dbtools.py backup > "$part"
  target="backups/erp-$(date -u '+%Y%m%dT%H%M%SZ').sqlite3"
  ln "$part" "$target"
  sha256sum "$target" > "$target.sha256"
)
```

恢复时保留旧库以便回退。先暂停写入和调度，准备一份已核对的备份，再从标准输入还原至数据卷里的**全新文件名**。以下命令中的备份文件名和恢复日期需替换为实际值。

```sh
sha256sum -c backups/erp-20261210T090000Z.sqlite3.sha256
docker compose stop proxy worker web
docker compose run --rm -T --no-deps web python dbtools.py restore /data/restored-20261210.sqlite3 < backups/erp-20261210T090000Z.sqlite3
```

将 `.env` 中 `ERP_DB_NAME` 改为新文件名（如 `restored-20261210.sqlite3`）。运行 `docker compose up -d`，核对登录、最近订单、余额和任务心跳。从备份时刻到故障时刻的业务须按源账单补录。恢复工具会清空登录会话，团队成员需重新登录。旧备份会同时还原账号状态，需复核权限与近期密码变更。回退时停写，再将配置切回旧文件并重新启动。

## 验证

```sh
python3 -m unittest discover -v
```

仓库另提供真实 Chromium 冒烟脚本。保持本地演示服务运行，在装有 Node.js 22+ 的测试机安装 Playwright 和 Chromium 后执行。安装在独立目录中，可在验证结束后清理。

```sh
qa_dir=$(mktemp -d)
npm install --prefix "$qa_dir" playwright
"$qa_dir/node_modules/.bin/playwright" install chromium
PLAYWRIGHT_PACKAGE="$qa_dir/node_modules/playwright" node qa/smoke-browser.mjs
```

`ERP_QA_URL` 可改为另一台测试机的演示地址。脚本只接受演示实例。测试覆盖登录、十四个页面、趋势切换、窄屏导航和退出。正式切换还需在目标 ECS 验证 TLS、容器重启持久化、备份恢复、定时任务和真实平台对账。

## 新版核对资料

[逐项试点验收](试点验收.md) · [品牌原单对账](SUPPLIER.md) · [素材与出图](MATERIALS.md) · [吉客云界面核对](DESIGN.md)

## 功能图与操作验收

- [14 个页面和业务关系](功能模块图.md)
- [实际 HTTP 与 Chrome 验收明细](qa/试点验收结果.md)

管理员在「接口与岗位」可创建只读员工、分配岗位、重设非管理员密码及停用或启用账号。停用立即清除登录会话，也阻止该账号的 MCP 调用。审计支持按经办人及流水号翻页。飞书送达结果须先与群消息核对，管理员在此登记确认或补发，worker 在下一轮处理。
