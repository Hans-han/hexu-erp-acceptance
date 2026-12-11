# 读取巨量共享钱包余额

只读命令 `wallet_sync.py` 调用巨量引擎 v3.0 的共享钱包余额查询。适用于已授权的共享钱包；普通账户余额、返货专用钱包及其他产品须按实际账户形态另行对接。官方接口说明列出了账户类型 AD、AGENT、LOCAL、QIANCHUAN 和钱包 ID 列表。[巨量引擎开发者调试页](https://open.oceanengine.com/tools/visual_debug.html?docId=1798465689405452)

1. 在 ERP「广告日报」登记账户及对应钱包。通过 `ERP_OCEAN_TOKEN_FILE` 指向授权令牌文件，可与消耗采集器共用；也支持由服务器机密管理注入 `OCEANENGINE_ACCESS_TOKEN`。按实际授权确定 API 账户编号、类型及钱包清单。
2. 建一个服务器端 JSON 配置，以下数字仅用于展示格式。

```json
{
  "account_id": "123456",
  "account_type": "QIANCHUAN",
  "wallets": {"789012": "本地钱包编号"}
}
```

3. 用 `python3 wallet_sync.py --config /私有目录/wallet.json --inspect` 检查本账户响应结构。它只输出字段名和类型。拿方舟或投放后台一笔同一时点的实际钱包余额，核准可用于投放的余额字段及其单位。期间存在现金、赠款、可用、冻结以及投放产品限制时，选择与报表口径一致的可用余额合计。
4. 在配置中加入 `mapping`。下列路径表示**示例响应结构**，必须改为本租户实际可用字段。路径相对于官方响应的 `data`；若数据本身为单条钱包对象或钱包数组，将 `records` 设为 `"."`。金额单位支持 `yuan` 或 `fen`。

```json
{
  "records": "list",
  "wallet_id": "wallet_id",
  "available_balance": "balance_details.available",
  "unit": "yuan"
}
```

5. 执行 `python3 wallet_sync.py --config /私有目录/wallet.json --feed /交换目录`。首次运行先核对 CSV 的金额（单位为分）、北京时间和钱包，再启用现有目录 worker。后续可由服务器定时作业在日报生成前调用同一命令。采集进程与 worker 应使用能读取同一交换目录文件的同一操作系统身份，CSV 默认仅当前身份可读。

接口报错、钱包缺失/重复、金额单位不能精确换算或响应字段变化时，命令整批失败，不改动已有快照。同日多次采集保留较晚时刻，跨日可回看。访问令牌由部署方按授权方案更新。本版本仅通过仿真官方响应验证，真实账号仍需核对。普通账户余额可通过 CSV 或页面登记。
