# 正式环境的定时采集

`sync_cycle.py` 是独立的一次性任务。默认部署只启动网页和日报 worker。需要自动采集时，运维在实际授权映射通过预检后选中对应采集器，再让服务器定时启动任务。各采集器独立有进程锁和成功记录。某个平台失败，其余平台仍会处理。任务退出码非零表示失败或有任务正在运行；日志按平台列出状态。

| JSON 配置项 | 采集范围 | 水位及落库方式 |
|---|---|---|
| jackyun | 指定店铺的吉客云销售单，按北京时间修改时间 | 首次须填 initial_start。每次最多处理 max_windows 个区间，每个最多 window_hours 小时。相邻查询重叠 overlap_minutes 分钟，成功提交才推进到本次结束时间。 |
| spend | 方舟已绑定账户的每日竞价消耗 | 默认从昨日开始。可设置 initial_date 明确补采起点；revision_days 表示回看昨日之前几天的数据。每轮最多 max_days 个自然日，成功一日保存一日。 |
| wallet | 清单中获授权的巨量共享钱包 | 查询当时的实时可用额，整批成功后原子生成一次 CSV。worker 导入结果可在「数据与任务」查看。平台历史余额须用历史快照或历史账单补充。 |
| supplier | 吉客云品牌往来余额、采购结算或应付原单 | 配置 mapping、cli、initial_start；采购单据明细方法由租户开通的文档确认。逐行核对，成功才推进独立水位。 |
| stock | 吉客云代发仓按仓码和条码的可供量 | config 指定外部仓码、条码、可供量字段及本地货主和 SKU，支持 cli。每次读取为新快照。 |
| qianchuan_spend | 巨量千川账户日消耗 | config 明确产品、指标、单位及合格消耗。initial_date、revision_days、max_days 控制独立水位及回看天数。 |
| account_balance | 巨量广告普通账户、千川独立账户的余额 | config 明确本地独立钱包、资金字段和单位。无数据保留未采状态。共享钱包请使用 wallet。 |

目录及字段样例仅供部署时替换。JSON 中只保留要启用的采集器。以下配置放在服务器的私有 `sync.json`。

```json
{
  "enabled": true,
  "providers": {
    "jackyun": {
      "initial_start": "2026-12-09 00:00:00",
      "mapping": "/sync/jackyun.json",
      "cli": "/sync/bin/jky-cli",
      "window_hours": 6,
      "overlap_minutes": 5,
      "max_windows": 4
    },
    "supplier": {"initial_start": "2026-12-09 00:00:00", "mapping": "/sync/supplier.json", "cli": "/sync/bin/jky-cli"},
    "stock": {"config": "/sync/stock.json", "cli": "/sync/bin/jky-cli"},
    "qianchuan_spend": {"config": "/sync/advertiser.json", "revision_days": 2, "max_days": 7},
    "account_balance": {"config": "/sync/advertiser.json"},
    "spend": {"revision_days": 2, "max_days": 7},
    "wallet": {"config": "/sync/wallet.json", "feed": "/feed"}
  }
}
```

## 部署与首轮验收

1. 核对真实账户权限、店铺和团次映射、消耗计价单位、返点合格消耗及钱包余额字段。先单独预检对应适配器，再启用定时任务。吉客云工具需要适合服务器架构的官方可执行文件及其依赖。配置目录应由运维管理。[吉客云配置](JACKYUN.md) · [共享钱包配置](WALLET_SYNC.md)
2. 在 Compose 原有部署旁使用 `compose.feed.yaml` 给 web 和 worker 挂载交换目录。在本机的 Compose 环境中设置 `ERP_SYNC_HOST_CONFIG_DIR`（私有目录，包含 sync.json、适配器映射和所需凭证文件）、`ERP_FEED_HOST_DIR`（worker 的同一交换目录）、`ERP_SYNC_ENV_FILE`（采集器私有环境文件）。`compose.sync.yaml` 为独立采集进程挂载与 web 相同的正式数据卷及可写交换目录。使用同一项目名称和数据库名；UID 10001 应能读配置、运行 CLI 及写交换目录。不选择 Docker 时，在当前正式实例的相同操作系统身份下设置绝对路径 `ERP_DB`、`ERP_DEMO=0`，再执行 `python3 sync_cycle.py --config /etc/hexu/sync.json`。
3. 私有环境文件沿用原生采集器配置，方舟竞价读取 `ERP_OCEAN_TOKEN_FILE`、`ERP_OCEAN_AGENT_ID`、`ERP_OCEAN_ACCOUNT_IDS`、`ERP_OCEAN_ELIGIBLE_FIELD`；共享钱包也可读同一令牌文件；吉客云由官方 CLI 的账户配置或官方支持的环境变量读取。令牌文件路径写容器内的 `/sync/...`。不要把真实密钥写进示例、镜像或版本库。
4. 从实际 Compose 项目目录运行一次 `docker compose -f compose.yaml -f compose.feed.yaml -f compose.sync.yaml run --rm --no-deps sync`。核对两个台账、钱包快照与 worker 导入记录，确认日报时间在采集和导入之后。若历史积压超出本轮上限，日志给出接续日期，可继续运行直至追平。源数据迟到或失败时日报按实际缺失状态生成，补数后 worker 会按影响期间检查已出广告日报，发生变化时生成修订版。
5. 首轮核对通过后，使用 ECS 的 cron 等调度工具启动同一条命令。北京时间 08:15 的 Linux cron 示例（在采用北京时间的主机上执行）如下。替换实际项目目录、Docker 绝对路径及可写日志位置，配置系统日志轮转。若 cron 运行时区为 UTC，对应 00:15。

```cron
15 8 * * * cd /opt/hexu && /usr/bin/docker compose -f compose.yaml -f compose.feed.yaml -f compose.sync.yaml run --rm --no-deps sync >> /var/log/hexu-native-sync.log 2>&1
```

## 修订和恢复

使用 `--only` 加上表的配置名可以单独运行采集器。销售单和品牌原单都有独立窗口及水位。手工重放吉客云历史窗口的命令如下；重放成功后保留原定时水位。超过单窗口上限的跨日修订拆成多个区间。方舟更早的历史更正可直接用 `oceanengine_sync.py --day YYYY-MM-DD --apply`。SQLite 备份包含 `native_sync_state` 表，恢复同一备份后，采集器从恢复的成功水位接续。

```sh
python3 sync_cycle.py --config /sync/sync.json --only jackyun --replay '2026-12-01 08:00:00' '2026-12-01 09:00:00'
```

按计划抓到数据、导入钱包和发送日报是三个独立事件。日报发送状态另见后台。原生配置及任务流程已做离线测试，生产网络、当前租户凭证、源平台 API 字段、返回单位与政策仍需在正式租户核对。

## 独立账户及代发库存

`advertiser.example.json`、`stock.example.json` 展示配置形状，字段路径取自演示回包。上线以已授权账单的字段与单位为准，特别区分总余额、可用余额和现金余额，以及账面库存和可供件数。千川账户如果使用共享钱包，将该账户的 wallet 设为 null，消耗仍可归户，余额由共享钱包接口采集。避免将同一账户的同日消耗同时纳入代理竞价和千川采集范围。日期及金额、资金归属或仓码不匹配时，整批回滚。

```sh
python3 advertiser_sync.py --kind balance --db /data/erp.sqlite3 --config /sync/advertiser.json
python3 advertiser_sync.py --kind spend --day 2026-12-09 --db /data/erp.sqlite3 --config /sync/advertiser.json
python3 stock_sync.py --config /sync/stock.json --db /data/erp.sqlite3 --cli /sync/bin/jky-cli
```

这些命令默认只预检，附加 `--apply` 才提交。可供量适配器调用 `erp.stockquantity.get`。广告接口使用官方账户及日期范围，单账户单日汇总才入账。[千川投放账户报表](https://open.oceanengine.com/tools/visual_debug.html?docId=1697466393573376) · [巨量官方 SDK](https://github.com/oceanengine/ad_open_sdk_go)
