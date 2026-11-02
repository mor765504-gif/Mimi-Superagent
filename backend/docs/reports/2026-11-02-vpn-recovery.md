# VPN 修复与现场验收记录

记录日期：2026-11-02，北京时间。范围：u1 Mac、VPS 订阅生产链与网络观测。用户已授权施工，并确认暂停其他 VPN 修改者，由本聊天接管发布。

## 已完成的修复与验证

| 对象 | 实际结果 | 证据 / 边界 |
|---|---|---|
| 仓库规则与客户端工具 | `AI_DOMAINS` 补 `claude.com`；新增不含凭据的六域持久覆写工具与定向回归 | 源码基线 `c6950e73ecd874e0e2695d5550629d07254b9782`，见 [PR452](https://github.com/mor765504-gif/assisthub/pull/452)。该通用工具不是本机最终私有脚本，不以其测试冒充部署 |
| 本机接管 | 保留接管时另一执行者已写入的 KR-FAST / KR-WIDE 分流；没有用旧 KR-SOCKS 方案覆盖新配置 | 私有脚本 SHA256 `44322eef3e8d7b5b31bb0e944d3233e5aaf3d895027616015f7ae7bf8192002b`；Claude 首条规则到 AI-CLAUDE，OpenAI 到 AI-OTHER；节点认证不进入 Git |
| 持久刷新 | 执行了两次真实订阅刷新；第二次取得刚发布的新订阅 | 2026-11-02 22:59:45 回读：缓存 7,037 条规则，含 `DOMAIN-SUFFIX,claude.com,KR`；运行时该域第一条规则索引 0 → AI-CLAUDE；私有脚本 hash 未变 |
| Codex 真实请求 | 本机独立 CLI 请求正常结束，返回 `VPN-CANARY-OK` | ephemeral、无工具调用、无外部任务副作用；不是以主页/trace/401替代模型请求 |
| VPS 正式订阅 | 修复真正的两份区域模板并原子发布 u1 产物；TXT 不变，五种含规则格式新增该域；其余 36 个文件及权限属主保持 | [dry-run 41463548568](https://github.com/mor765504-gif/assisthub/actions/runs/41463548568)、[发布 41465426709](https://github.com/mor765504-gif/assisthub/actions/runs/41465426709)；结果 APPLIED，没有重启代理或修改身份 |
| VPS 观测 | 新 netlog 已替换实际 `/usr/local/bin/runcaihub-netlog`，区分 CONNECT、目标 HTTP、TLS/连接错误，并保留旧统计口径 | [部署与采样 41457530852](https://github.com/mor765504-gif/assisthub/actions/runs/41457530852)；部署 SHA256 `7f482dab92b5cc58844a3ec7c233b4bacaa0790132c222bf4501a98fdfea6f0c`；采样 exit 0，韩国上游 CONNECT/目标均 200，香港对照 200。该探针不是 VPS 模型业务验收 |

## 实际生产链与未触碰的旧链

现场订阅由 `/opt/runcaihub-share/provisioner.py` 调用 `provision_model.render`，u1 使用 `canary_policy.render_canary`。权威输入为 `/var/lib/runcaihub-provision/templates/clash.json` 与 `rocket.conf`；每次生产读取文件，仅文件缺失时初始化，因此本次无需重启服务加载模板。

固定 renderer：`provision_model.py` SHA256 `f8c99d0548caea46961099c64abc372aff4076e9257214b7b294597ebb46b826`；`canary_policy.py` SHA256 `11af6703d6eb3695b9465f75342afcb8e6c44a5e08cfa44e1f48d20a4136517a`。

旧 `/usr/local/lib/runcaihub/subs.py` 的完整生成链只认识 `roles={'ai'}`，与现场 `hk/kr` 身份不兼容。旧链 dry-run 在任何写入前拒绝；本次没有放宽身份校验、改凭据或用 main 的旧生成器覆盖现场。仓库旧生成器的域名补丁作为兼容修复保留，不能当作当前生产入口。未来重建部署应先对齐此生产链差异。

本次在相同凭据锁内验证旧模板渲染的 u1 六份产物逐字节等于现服，再验证新旧差异仅为指定域规则，最后替换两份模板和整代订阅目录。模板是共享来源：当前只更新 u1 在服文件，未来其他用户重新生成会继承新域名；这不等于其他设备本轮已经刷新或验收。

## 测试与持续集成

源码基线 c6950e7：63 项受影响 Python 测试通过；新旧两套客户端 JavaScript 回归、语法和差异检查通过；独立源码审查未发现必须修改项。使用隔离 Python 3.13 / cryptography 环境，安装测试进程的 PATH 同时固定，保留此前系统环境失败与随后复验的区别。完整 `native_v2_check.py` 未运行，不把单独 Mihomo 合成配置解析通过外推成全脚本通过。

真实区域发布器另有六个合成场景，覆盖 dry-run、仅 u1 发布、漂移拒绝和两个模板/目录各阶段回滚；这些不替代上面的实际发布回读。

c6950e7 的 Linux/macOS engineering 与两项 public-extract 检查通过；required 与 installed Student 曾因 Linux runner ENOSPC 中断，没有完整测试结果。最终集成状态与当前提交检查以 [PR452](https://github.com/mor765504-gif/assisthub/pull/452) 为准，不用本地通过绕过必需检查，不将文档提交改标为此前测试基线。

## 仍受限制的范围

- Claude 网页已到达登录后的账户限制页面，显示账户关闭且不恢复访问；这属于账户状态，未完成 Claude 对话验收。未尝试改变账户状态或绕过限制。
- 供应商支持对话确认过公平使用限制，但临时配额值、实际周期用量和恢复时刻没有核实；不把十条连接写成套餐常量，也不宣称 FUP 已解除。
- 已接管的两个上游分流与真实请求通过，不等于全局容量、所有设备、所有 VPS 模型消费者或长期稳定性验收。跨机器统一队列/动态配额租约未实施；Gatus/GOST 未安装。

## 恢复点

Mac 私有备份保留在本任务 `work/vpn-live/mac-takeover-20261102T123744Z`，优先使用接管后的基线，禁止覆盖回更早的单上游临时方案。VPS 区域模板/在服文件恢复点为 `/root/runcaihub-backups/vpn-regional-20261102T144851Z-cfv7ilyr`，包含精确 manifest 与 journal；netlog 恢复点为 `/root/runcaihub-backups/vpn-netlog-20261102T140218Z`。恢复前比较当前代次，避免覆盖后续有效变更。模板、订阅目录和客户端之间不是跨资源事务。

运维脚本与回执在独立 [ops/vpn-repair-20261102](https://github.com/mor765504-gif/assisthub/tree/ops/vpn-repair-20261102) 分支；没有接管另一任务的 `ops/mimi-deploy`。私有模板、订阅、凭据、浏览器会话和原始数据库不随报告上传。
