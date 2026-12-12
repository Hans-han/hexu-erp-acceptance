# 历史余额与返货钱包

`wallet_history_sync.py` 读取已授权的 CSV、JSON 对账单或自有 HTTPS 只读网关，并将完整日快照批次发布给 ERP 的 wallets 目录。已验证模拟网关、本地文件和 worker 入库。返货及其他产品的真实字段和授权范围仍须平台方核对，此适配器不调用未确认的官方接口。巨量共享钱包的官方实时采集见 [WALLET_SYNC.md](WALLET_SYNC.md)。

## 配置

先在 ERP 登记对应钱包和广告账户。不同产品、返货专用余额和共享余额应使用不同本地钱包编号，避免重复归集。当前 ERP 汇总的是可投余额，不区分现金、赠款和受限用途。若来源总额已包含返货，切勿再单独叠加。无法与其他余额合计的受限资金仅做校验，不发布到交换目录。

在主机私有目录保存配置，例如 `history.json`。每批只选一种钱包类别，`kind` 可取 `rebate`（返货）、`shared`、`account` 或 `other`。映射键为授权的来源编号，值为已登记的本地钱包编号。

```json
{
  "kind":"rebate",
  "wallets":{"R1":"RETURN-1"},
  "mapping":{"records":"rows","wallet_id":"id","available_balance":"usable","observed_at":"time","unit":"yuan"}
}
```

`unit` 可取 yuan 或 fen，精确换算为分。JSON 字段可以用点分路径。CSV 使用 UTF-8 和对应列名。仅允许带时区的原始采集时间，按北京时间确定所属日。

```csv
id,usable,time
R1,100.01,2026-02-28T16:05:00Z
R1,0,2026-03-02T00:05:00+08:00
```

## 文件校验与发布

```sh
python3 wallet_history_sync.py --config history.json --file history.csv --start 2026-03-01 --end 2026-03-02
```

也可指定 JSON 明细数组或带有 `rows` 的 JSON 对象。默认只校验。核对字段和金额口径后追加 `--feed /交换目录` 发布；worker 处理后再核对 ERP 导入记录。`published` 仅表示交换文件已生成。

## 自有网关

在服务器上设置 `ERP_WALLET_GATEWAY_URL` 为受信任的 HTTPS 端点，禁止重定向、URL 内嵌凭据和查询串。将专用只读令牌保存在仅采集进程可读的文件中，并用 `ERP_WALLET_GATEWAY_TOKEN_FILE` 指定路径。请勿使用巨量的官方访问令牌作为网关令牌。

```sh
python3 wallet_history_sync.py --config history.json --gateway --start 2026-03-01 --end 2026-03-02 --feed /交换目录
```

网关接收 GET 和 Bearer 认证。参数为 `kind`、`start`、`end`（含首尾）、`wallet_ids`（JSON 字符串数组）及续页的 `cursor`。每页返回 HTTP 200 和 JSON 对象，例如

```json
{"code":0,"rows":[{"id":"R1","usable":"100.01","time":"2026-02-28T16:05:00Z"}],"next_cursor":"page-2"}
```

最后一页省略 `next_cursor` 或置空。最多 100 页，单页 4 MiB，响应总计 32 MiB。每批 1 至 200 个已授权钱包，每个钱包每天须恰有一条日快照，最多 10000 条且生成文件不超过 ERP 的 3 MiB 导入限制。新开钱包按启用日拆批。缺失、重复、区间外、未授权或无法精确换算的数据均阻止整批发布，不会按零补齐。若来源没有保留历史快照，无法推算历史余额。
