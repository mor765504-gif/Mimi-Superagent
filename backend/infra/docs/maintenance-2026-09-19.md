# 2026-09-19 维护证据

## 范围与基线

仓库审计基线：`90f359c86d5d24aa287a88447c8795cf3c5b4dc8`。第一阶段仅加固维护脚本与文档；本报告不是 VPS 已部署证明。所有凭据、订阅标识、生成配置和私有备份均排除在仓库之外。

第一阶段复验：OpenSSL 3.6.2 环境下 35 项测试通过，包含真实 X25519 公私配对验证、根目录别名阻断、校验失败保留旧文件及并发写入。Shell 语法与 `git diff --check` 通过；Gitleaks 8.30.1 扫描无泄漏，已知实机凭据/订阅标识与仓库内容比对零匹配。原生 Mihomo 已验证 JSON 表达的 YAML 可解析；此前生成器输出与 u2 下载 YAML 的语义一致。

## 客户端故障证据

- 当前 Mac Mihomo 1.19.29：原 GFW provider 为 0 条、更新时间为零，日志显示下载 EOF。AI 内联规则仍命中 TW-AI。
- 同机原 GFW 规则缺失时，Google 请求落入 DIRECT；ChatGPT trace 为 TW。
- u2 原四份文件经台湾 HTTPS 下载均 200。本机直连订阅域名在 TLS 握手阶段失败。通过香港 REALITY IPv4 访问相同 HTTPS 服务成功。因此“文件不存在”和“节点凭据全部失效”不符合这些测试，仍不能断言具体网络封锁原因。
- 原 u2 YAML 在空数据目录的原生 Mihomo 校验因 GeoSite 下载 EOF 失败；已有 GeoSite 缓存时可解析。
- u2 隔离配置内置 GFW 后：Google 204，GitHub 200，GPT 200/TW，日志确认 Google/GitHub 走 HK REALITY IPv4。
- 当前 Mac 经用户批准修复管理员服务与 TUN，并加载内置 GFW 后：Google 204、GitHub 200、X 200、GPT 200/TW。内核为规则模式、TUN 开启，命中记录确认 HK/AI 分流。
- u2 完整离线恢复配置移除所有远程 rule-provider 与 GeoSite 依赖，DNS 通过 HK 加密解析并有独立节点 bootstrap DNS。空缓存原生校验成功；独立进程测试 Google 204、GitHub/X/GPT/订阅 HTTPS 服务均 200，GPT trace 为 TW。该配置含凭据，私下交付，未进入 Git。

## 验收边界

朋友 Windows 仅有订阅下载失败截图；其 Mac 报告仅 GPT 可用。离线配置已经提供，但朋友设备的实际导入、启用和访问结果尚未回传。不能以本机隔离测试代替朋友端最终验收。

Shadowrocket 的服务器下载文件已取得，包含 AI 规则和两个远程规则依赖；实际启用配置、规则命中及出口仍未确认。不得将问题直接归咎 Shadowrocket，也不称 `.conf-safe` 已通过实机验收。

VPS 第一阶段未连接或修改。未执行 netplan apply，未启用 WireGuard，未改 IPv4、Caddy、8444 或 sing-box 服务。后续须在第一阶段提交推送后先只读核实实机；任何可能影响代理的发布/重启另行说明回滚并等待批准。
