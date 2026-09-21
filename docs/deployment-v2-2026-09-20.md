# V2 生产部署检查点 — 2026-09-20

**最新状态（2026-09-21）：V2 正式八文件已按原链接发布，u1 Clash Verge 已实际刷新并验证生效。第二用户/Shadowrocket 实机及 HY2 外部路径保留为未完成观察项，不再阻断本次明确授权的发布。**

以下 2026-09-20 记录保留历史含义；最新发布见文末。

代码基线固定为 `3804d3e4d22172c8d41a8ad9cf04c3003f21d6fa`，分支 `codex/v2-phase1-20260920`。部署记录提交不改变该测试基线。未 merge main、reset 或 force-push。

## 服务端变更与时间

第二次执行于 **2026-09-20 12:55:35 UTC / 20:55:35 中国标准时间**完成服务端即时验收。版本 sing-box **1.14.0**。

- 两个用户分别新增 AI REALITY 与 AI HY2 凭据，旧 HK 身份原样保留。
- 在原入站分别追加两个 AI 用户；路由追加 AI UDP reject、TCP 到既定台湾 outbound、其余 AI reject。机器校验候选还原这几项后与原配置完全相等。
- REALITY 参数、TLS、监听、旧 HY2、旧 8444 和台湾 outbound 本体均未变化。
- 凭据保持 `subscription_policy.ai_mode=legacy`。正式八文件未发布，结束检查时全部 SHA-256 与备份一致。
- 仅重启 sing-box；Caddy 与 AssistHub PID 保持不变。未触碰 WireGuard、netplan、SSH、TCP 443、DNS 或 VPS 网络栈。
- 最小更新已安装的 `identity_model.py`、`infra_validation.py`、`buildconfig.py`、`subs.py`，避免旧生成器丢弃 AI 身份。相同的共享 I/O、规则模块与快照未改；status/traffic 未更新或重启。更新后的构建器内存计算与现配置相等，legacy 八文件渲染通过，未调用生产发布。

## 备份与检查

服务器私有目录 `/root/runcaihub-v2-3804d3e/backup-20260920T125153Z/` 保存 credential、config、完整订阅目录和逐文件 SHA-256；模块旧版本在同级 `backup-tools/`。目录位于 root 私有空间，凭据和候选未提交 Git。私有候选、操作脚本与结果位于 `/root/runcaihub-v2-3804d3e/`。

| 检查 | 结果 | 范围 |
|---|---|---|
| Python 核心回归 | PASS 121/121 | 当前代码基线，本机 |
| compileall / diff --check | PASS | scripts/tests 与工作区 |
| ShellCheck | PASS | install.sh、status.sh |
| Node 语法及客户端覆写回归 | PASS | 含 11 个拒绝场景 |
| 本地原生 sing-box/Mihomo | PASS | legacy/V2 合成配置，两用户空缓存 |
| 真实候选 sing-box check | PASS | VPS staging |
| 生产路径 sing-box check | PASS | 替换后与最终复查 |
| 真实两用户 V2 YAML | PASS | Mihomo 1.19.29 原生解析 |
| 八份候选结构/身份验证 | PASS | YAML/TXT/CONF/CONF-SAFE，私有 staging |
| 服务与应用健康 | PASS | sing-box/Caddy/AssistHub active；可信 HTTPS 下三个健康字段均 ok |

### 一次回滚与恢复

第一次执行中，SSH 管理连接在 sing-box 重启后断开；服务器九条身份探针实际全 PASS，但随后部署器进入异常回滚分支。凭据和配置已恢复、check 后重新启动旧服务。根据执行位置，**疑似向已断开的 SSH stdout 汇报触发异常**；首次异常类型没有持久化，不能当成已捕获的异常栈结论。

随后以 nohup、服务器私有日志及结果文件运行相同候选，隔离 SSH 输出通道。第二次部署与九条探针均通过，重新连接后检查实际文件、服务及结果一致。没有为此修改基础设施。两次部署启动加一次回滚共三次 sing-box restart；不宣称零中断。

## 认证与出口证据

VPS 上的独立 sing-box 客户端从回环连接真实入站，携带各自凭据访问可信 HTTPS trace：

| 路径 | 认证和出口 |
|---|---|
| u1 / u2 旧 HK REALITY | PASS / HK |
| u1 / u2 旧 HK HY2 | PASS / HK |
| u1 / u2 新 AI REALITY | PASS / TW |
| u1 / u2 新 AI HY2 | PASS / TW |
| 旧 8444 TW-AI | PASS / TW |

共九条测试。该证据验证服务端认证、路由和上游，不代替设备到 VPS 的外部入口测试。配置中的 AI 拒绝规则已核对；没有把静态规则断言写成真实 UDP 泄漏测试。

Mac 隔离 Mihomo 探针：两用户 AI REALITY IPv4 均 TW；u1 HK REALITY IPv4 为 HK；旧 8444 为 TW。HY2 外部探针失败，旧 HK 与新 AI 均受影响；本机正式内核的旧 HK-HY2 在切 V2 前也测试失败。观察到本机 TUN/fake-IP，隔离探针受到现有网络路径影响；启用候选 DNS 的复测仍失败，不能确认具体根因，未修改 DNS/TUN/VPS 网络来尝试修复。

## 渐进客户端检查点

当前 Mac 的 HK 身份与 u1 匹配；只对 u1 的本地订阅缓存追加候选 AI 节点/分组并重新激活 Clash Verge。保留原规则、大陆 provider、DNS、学校覆写及 `MATCH,HK` 逻辑。旧 HK 与 TW-AI 节点参数未变。原文件和注册表已在本任务 `work/private-client-backup/` 私下备份。

实际 UI 与核心 API 均确认 `AI → AI-AUTO → AI-REALITY-V4`。通过显式本地代理 CONNECT，以源端口关联核心连接记录，再做目标 TLS 验证与 HTTP 请求：

| 场景 | 当前观察 |
|---|---|
| 百度 | HTTP 200；cn_domain → DIRECT |
| Zotero | HTTP 200；MATCH → HK |
| CUHK | HTTP 200；原 hk 后缀规则 → HK |
| Monash Okta | HTTP 302；原精确规则 → HK |
| OpenAI API | HTTP 401（未带 API 凭据）；openai.com → 新 AI REALITY |
| ChatGPT trace | HTTP 200，loc=TW；chatgpt.com → 新 AI REALITY |
| 合成上传 | HTTP 200，81,920 字节上传 |
| 持续下载 | HTTP 200，1,048,576 字节，约 16 秒连接 |

上传/下载只支持这次基础传输结论，不是长期稳定性或性能收益结论。没有验证已登录 ChatGPT 对话或学校登录业务。

**重要边界：这次是本地缓存试用，正式远程订阅仍为 legacy。没有把“重新激活”当成“订阅更新成功”。刷新原 URL / 自动更新可能恢复旧节点配置，须重新检查 AI 选择；服务器保留旧 8444 可供回退。**

| 用户/客户端 | 状态 |
|---|---|
| u1 Mac Clash Verge | 部分 PASS：上述真实请求、分流与传输；HY2 FAIL；V2 远程订阅更新与已登录业务 UNTESTED |
| u1 Shadowrocket | UNTESTED：没有设备操作或使用反馈 |
| u2 实际设备 | UNTESTED：尚未切换；仅完成其身份的服务器和 Mac 隔离探针 |
| 正式订阅原子发布 | BLOCKED：两用户实际使用验收尚未满足；八文件保持旧代 |

## 下一步与回滚

1. 取得 u1 实际使用及 Shadowrocket 反馈，明确 HY2 设备路径问题；保留旧 8444，不为了本次验收扩大网络改造。
2. u1 验收通过后才在 u2 实际设备试用。不得用同一 Mac 的 u2 凭据探针代替第二用户验收。
3. 两用户通过后才把 mode 切为 v2，使用已安装的仓库原子整目录发布机制，随后核对八文件、HTTPS 正文/hash及实际客户端刷新生效。不需要重启任何服务。
4. u1 若需立即退出试用，可在 AI 组选择 TW-AI；完整退出可恢复其本地备份并重新激活。仍有设备依赖新身份期间不得删除服务端 AI 用户。
5. 服务端故障按本次私有备份恢复 credential + config，生产路径 check 后仅重启 sing-box；已有新身份客户端时先切回旧路径。订阅单独回滚不重启代理。

9090/统计、旧 8444 退役、WireGuard 清理、性能调参、换 IP 或新增 VPS 均未执行。


## 正式发布 — 2026-09-21

用户在获知原链接仍为 legacy、本机只是缓存试用后明确授权“发布 更新没关系的”。此前两用户实机前置门槛由本次指令放宽；未把未测项目标记为通过。

- 发布时间：2026-09-21 **02:02:59 UTC / 10:02:59 CST**。
- 复核现有身份/路由与已安装构建器一致后，备份最新凭据、配置和订阅到服务器私有 `publication-20260921T020259Z/`（位于原 V2 私有目录内）。保存旧代 hash。
- 将 subscription_policy.ai_mode 切为 v2，真实八文件逐格式/身份校验通过，再以仓库 `subs.publish_unlocked` 和共享锁执行原子整目录发布。
- 两用户 × YAML/TXT/CONF/CONF-SAFE 共八文件名称和原 URL 完全不变。Mac 经现有代理、正常 TLS 校验下载全部八文件，SHA-256 均与生产正文一致。
- sing-box config 未变，sing-box/Caddy/AssistHub PID 全部未变；本次无服务重启。旧 HK、HY2、8444 和已部署 AI 身份保留。
- 源码仍是固定测试基线 `3804d3e4d22172c8d41a8ad9cf04c3003f21d6fa`；本次仅发布和记录，无仓库功能修改。

### u1 原链接刷新与本地策略保留

发布前发现 cn_domain/cn_ip 定义与 DIRECT 规则此前仅存在本地缓存，正式订阅不包含它们。已把原两个 provider 定义迁入该订阅持久 merge 覆写，并在其脚本中补回缺失的大陆 DIRECT 规则（位于最终规则之前），再调用原 HK 默认覆写。学校前置规则、全局 DNS/TUN 及其他订阅不变。私有备份在本任务 `work/private-client-publish-backup/`。

实际点击该订阅的“刷新”；UI 更新时间变为当天刚刚更新。本地下载缓存 SHA-256 与原 URL 正式 V2 文件一致，不再是手工试用缓存。运行配置 Mihomo 原生解析通过；三个 AI 节点存在，大陆规则保留，最终 MATCH,HK。

刷新后重新通过源端口关联连接日志与可信 TLS 请求：百度 200 / cn_domain DIRECT；Zotero 200 / MATCH HK；CUHK 200 / hk 后缀 HK；Monash Okta 302 / 原规则 HK；OpenAI API 401（未认证请求）/ 新 AI REALITY；ChatGPT trace 200 / TW，链路 AI → AI-AUTO → AI-REALITY-V4。

### 剩余观察与使用方式

- 两位用户继续使用各自原订阅地址，更新订阅即可获取 V2，不需换链接或重新导入。
- 当前 Mac 已代为更新；另一用户与 Shadowrocket 尚未由本次操作更新或实测。
- 历史 Mac HY2 外部失败仍未定位，本次未复测或宣称修复；REALITY 当前实际通过，旧 TW-AI 保留供手动回退。
- 仅订阅问题可恢复本次备份旧代及 legacy mode，不重启服务；已有设备使用新 AI 身份，回退订阅时仍须保留服务端新身份。
