# 运行监控与告警

监控独立于 Web 和 Worker。每次输出一条 JSON。默认只记录检查结果，不发送消息。容器沿用同版本 ERP 镜像，先重新构建并启动原服务，再在同一 Compose 项目开启监控。

```sh
docker compose -f compose.yaml -f compose.monitor.yaml up -d monitor
docker compose -f compose.yaml -f compose.monitor.yaml logs --tail 10 monitor
```

容器每 300 秒检查一次。ERP_DOMAIN 应是容器能解析及访问的 HTTPS 站点域名。首次启动时 Worker 可能尚未写入心跳，建议先查看一轮日志再启用告警。

本机部署请指定已有数据库路径和站点根地址。单次运行可由系统定时器执行。加 `--interval 300` 会持续运行。

```sh
ERP_DB=/data/erp.sqlite3 ERP_URL=https://erp.example.com python3 monitor.py
```

| JSON 检查项 | 失败时的排查方向 |
|---|---|
| disk | 数据库所在卷可用空间不足，默认阈值 1024 MiB，可设 --min-free-mb |
| database、integrity、wal、mode | 文件不可用、SQLite 快检异常、WAL 未启用、数据库与运行模式不一致。先核对挂载和备份 |
| write_lock | 一秒内未取得写锁。监控只探测并立即回滚，持续失败时检查长事务 |
| worker | 心跳超过 180 秒、缺失或系统时钟明显偏移 |
| reports、feed、revisions | 报表生成失败、接入目录存在失败记录、修订出错。检查数据与任务页 |
| deliveries | 日报待确认、平台拒收或报表不可读。先检查目标群再处理 |
| web | 对 /healthz 的请求失败或返回内容异常。核对域名、证书、代理和 Web 进程 |

默认执行 SQLite quick_check。低峰期可单独运行 `--full` 检查索引一致性和外键，耗时取决于库大小。单次退出码 0 为通过，1 为存在异常，2 为参数错误、告警配置错误、投递异常或告警状态不可用。某些检查因数据库不可访问而缺失时，database 会失败。

## 可选飞书运维群

通过密钥管理注入 ERP_MONITOR_WEBHOOK 和 ERP_MONITOR_SECRET，使用专用的飞书签名机器人，再设置 ERP_MONITOR_ENABLED=1。ERP_DEMO=1 时禁止发送。只推送时间、异常项名称及恢复提示，不附客户信息、文件名或业务金额。

默认在主库旁单独保存去重状态，可用 ERP_MONITOR_STATE 设置独立持久路径。相同异常在 1800 秒内只尝试一次，可用 --cooldown 调整。异常集合变化立即提醒，全部恢复后尝试一次恢复通知。发送前写入状态，超时也计入限频，日志中的“待确认”需人工检查。去重存储不可写时会输出错误，不发送未经限频的消息。若要检测整机宕机、磁盘完全写满或监控本身中断，应另设外部独立探活并收集监控日志。

本地测试运行 `python3 -m unittest test_monitor`，使用隔离 SQLite、回环 HTTP 与模拟通知。
