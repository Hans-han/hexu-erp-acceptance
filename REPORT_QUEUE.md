# 报表任务的 Redis 唤醒队列

默认无需 Redis。Worker 启动时立即扫描数据库，之后每轮任务处理结束再等待最多 60 秒。可选队列用来缩短两轮之间的等待，尤其适用于补录后复核日报、手工处理飞书通知和调整出报计划。手工生成 Excel 仍同步返回原报表编号。

## 开启

1. 为测试和生产环境各分配一个独立 Redis 键。Redis 使用数据库 0，禁止外网公开访问。ACL 仅允许该键上的 `EVAL`、`LLEN`、`RPUSH`、`EXPIRE`、`BLPOP`。跨主机使用 `rediss://` 并让应用容器信任签发证书的 CA。
2. 给 Web 和 Worker 设置同一组环境变量。连接串中的用户名和密码应用 URL 百分号编码。真实凭据只存部署机的密钥配置，禁止纳入版本库。
3. 使用现有 Compose 部署时叠加 `compose.redis.yaml`。该配置引用现有 Redis 实例，不创建 Redis 服务。单机启动时给两个进程导出相同变量即可。

```dotenv
ERP_REDIS_URL=rediss://erp:REPLACE_WITH_SECRET@redis.internal:6379/0
ERP_REDIS_QUEUE=hexu:training:reports:wake
```

```sh
docker compose -f compose.yaml -f compose.redis.yaml up -d --build
```

## 运行和故障恢复

- 成功提交的广告写入、批量导入、定时计划变更、报表重试、财务复核或通知处理会触发唤醒。Web 在数据库事务外执行 Redis Lua 脚本，原子检查队列长度并在空队列中写入 `scan`，键有效期 120 秒。已有等待信号时合并重复请求。Redis 不接收业务数据、金额或凭证。
- Worker 用 `BLPOP` 等待通知。收到信号、超时或重启时，根据数据库内的计划、待修订列表、报表唯一键和重试时间执行任务。队列中的消息本身没有业务状态。若弹出消息后进程终止，重启扫描仍能处理未提交的任务。目录和原生同步等非 Web 写入由定时扫描覆盖。
- 队列连接或命令失败时进程记录警告并在 30 秒内暂停该进程的 Redis 尝试。Worker 继续定时扫描，Web 已提交的业务结果不受影响。恢复后自动尝试重连。移除连接串并重启即可回到纯数据库轮询模式。
- 建议仅运行一个 Worker。该选项不提供多机数据库共享、Redis 持久化业务数据或分布式执行租约。

## 验收

`python3 -m unittest test_report_wakeup test_import_revisions` 在本机 TCP 模拟端验证 RESP2 编解码、等待、重复唤醒、连接失败与恢复，另用 SQLite 验证并发修订保护。测试不连接生产实例。

真实 Redis 联调应在隔离训练环境进行。先暂停训练 Worker，连续提交两次有效导入，使用 Redis 客户端确认对应键的 `LLEN` 为 1，随后启动 Worker，确认信号被消费且同一计划未生成重复报表。再中断训练环境的 Redis 可用性，验证导入仍可提交，Worker 仍按数据库时间处理到期报表。
