# 巨量营销独立授权回调

面向使用方舟的代理商。此服务只接收巨量 Marketing API 授权回调、换取令牌和手动刷新。它与 ERP 网页、采集任务和演示库分开运行。空回调成功只表示入口在线。应用审核、实际账户授权、账户列表查询和历史报表核对各有独立结果。

## 申请范围

1. 用与方舟代理商一致的企业主体进入[巨量营销应用管理](https://open.oceanengine.com/developer/admin/ad_list)。内部自用场景选「自研投放系统 → 我是代理商客户」。
2. 首轮申请「查询代理商下账户列表（110）」和「获取代理商数据（41）」。不要同时选择资金、预算、转账、开户、广告修改、返点或千川权限。后续需要余额时先复核实际权限组中是否包含写操作。
3. 回调必须是受控的 HTTPS 站点和精确路径 `/auth/oceanengine/callback`。不要填写培训或演示应用的业务接口。不要在路径或参数中填写密钥。

## 独立安装与操作

- 使用独立的无登录账号及同名组 `hexu-marketing`，将本目录的服务程序安装到 root 控制的 `/opt/hexu-marketing/current`，并安装同目录 systemd 单元。服务只监听 `127.0.0.1:18767`。仅允许授权服务账号访问其 `/var/lib/hexu-marketing` 状态目录，权限 0700。
- 把 Nginx 片段放在受控 HTTPS 虚拟主机中，保留原站点的 Host 校验。示例限流使用已有的 `hexuread` 区，部署到新站点前先定义按来源 IP 限速的同名区域或换成本站限流区域。HTTP 入口拒绝该授权路径。边缘代理、负载均衡、追踪服务与自定义日志均应排除授权查询串。确认 TLS 自动续期和备份访问权限。
- 配置目录 `/etc/hexu-marketing` 由 root 所有，组为 `hexu-marketing`，权限 0750。应用审核通过后，通过私有运维通道在目录内放置 `app.json`，属主与组同上，权限 0640。文件仅含 `app_id` 和 `secret`。不在仓库、聊天、命令参数、工单或演示库传递真实值。
- 先用 `status` 查看是否已配置。在受控的本地终端执行 `begin`，把刚生成的随机值用于该应用官方授权链接的 `state` 参数，并核对回调和权限。有效期十分钟。再次执行会使前一条失效。只向授权经办人展示链接，不走有命令回执日志的云控制接口。实际勾选账户和授权由有权经办人完成。
- 回调只接受 `state`、`auth_code` 及可选的匹配 `app_id`。校验通过后仅换取一次，失败后重新发起。授权成功后本机 `status` 仅显示状态与时间。手工执行 `refresh` 会同时更换两种令牌。到期时间按 UTC 显示。服务不自动发起刷新，也不向浏览器或其他进程输出令牌。参考巨量官方 SDK 的[授权码换令牌](https://github.com/oceanengine/ad_open_sdk_go/blob/master/examples/oauth2_access_token_example.go)和[刷新](https://github.com/oceanengine/ad_open_sdk_go/blob/master/examples/oauth2_refresh_token_example.go)。

在服务主机查看非敏感状态

```sh
sudo -u hexu-marketing /usr/bin/python3 -B /opt/hexu-marketing/current/marketing_oauth.py status
```

在源码根目录运行离线测试

```sh
(cd ocean_oauth && python3 -B -m unittest -v test_marketing_oauth)
```

## 首次联调边界

授权文件只在独立服务的私有目录中。当前未将令牌自动送往 ERP。需在正式采集实例落实凭证交接、刷新策略和最小访问范围后，才能开启定时采集。首次只核对一个已授权代理商名下的一个投放账户和一个完整北京时间自然日。依据[方舟代理商竞价投放数据](https://open.oceanengine.com/labels/7/docs/1815032517161050)，分别核对竞价消耗 `stat_cost`、全域投放消耗 `roi2_cost`、非赠款消耗 `cash_cost`，单位为分。不要用固定昨日字段回补历史，缺行不当作零，不直接将多个指标相加或作为返点结算依据。当前 ERP 方舟日耗采集器取竞价消耗，其他口径需另行对账。

## 千川 PC 版的独立实例

巨量营销和千川分别创建自研代理商应用。按[千川授权说明](https://open.oceanengine.com/labels/12/docs/1697468161181703)让代理商管理员在千川官方授权页确认目标账户。只读接入的权限是获取代理商账户下千川账户列表（20111100）和代理商数据（200000005），见[千川权限点](https://open.oceanengine.com/labels/12/docs/1699625068225550)。

两个实例均需安装同版本的 `marketing_oauth.py` 与 `oauth_profile.py`。默认沿用上面的巨量营销配置。千川使用单独的 `hexu-qianchuan.service` 和 `hexu-qianchuan.nginx`。沿用上文目录与文件安全要求，系统用户与组均为 `hexu-qianchuan`，程序目录为 `/opt/hexu-qianchuan/current`，配置为 `/etc/hexu-qianchuan/app.json`，状态目录为 `/var/lib/hexu-qianchuan`。千川监听 `127.0.0.1:18768`，HTTPS 精确路径为 `/auth/qianchuan/callback`。HTTP 拒绝整个 `/auth/qianchuan/` 前缀，关闭相关请求日志。勿复用营销应用的凭证和状态。

千川单元已设置 `HEXU_OAUTH_PROFILE=qianchuan`。执行千川维护命令也必须显式设置该值。例如检查状态可执行

```sh
sudo -u hexu-qianchuan env HEXU_OAUTH_PROFILE=qianchuan /usr/bin/python3 -B /opt/hexu-qianchuan/current/marketing_oauth.py status
```

千川按[换码](https://open.oceanengine.com/labels/12/docs/1697468230144003)和[刷新](https://open.oceanengine.com/labels/12/docs/1697468248190020)文档使用固定主机及对应 grant_type。用千川应用详情给出的链接发起授权。核对一次性 state、回调域名和业务主体。服务收到有效回调且查询到正确的代理商后才能验收。测试在源码目录用默认环境执行 `python3 -B -m unittest discover`。

### 千川日采集与核对

完成授权后，按[千川定时采集和月度核对说明](README_QC.md)在独立实例配置目标代理商并启用两个定时器。该实例只读取已授权的账户及报表，令牌、日快照和月报均留在专属状态目录，禁止复制到演示或培训库。正式核算须核实每个消耗日对应的签约客户、激励条款与素材证明。清单外历史流水、公司冲突和未确认的合同均须单独复核。月报中的对客返点与 ERP 的[三项激励利润试算](../广告返点与钱包分摊.md)分别列示，不自动过账。

逐户逐日核对时，商务总额等于竞价加品牌的，单列品牌。商务总额等于竞价且扣除品牌后等于全域消耗的，品牌已含在竞价中，只计一次。其他差额保留待核，不跨户或跨日抵消。
