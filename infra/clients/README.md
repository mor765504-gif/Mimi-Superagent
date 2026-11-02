# 客户端策略与覆写

最后已记录设备验证：u1 Mac Clash Verge，2026-09-21 10:02 发布后的原链接刷新。依据：[V2 部署记录](../docs/deployment-v2-2026-09-20.md) 的“u1 原链接刷新与本地策略保留”。本次没有读取或修改 Mac 私有文件。

## 最终配置如何形成

远程 V2 基础订阅 + 订阅级持久 merge/script 覆写 + 原有全局配置 → 最终运行配置。不能只阅读 `subs.py` 推断设备行为，也不能将 u1 覆写写成所有订阅的共同默认值。

基础订阅含离线 GFW 快照，末尾 DIRECT；u1 持久覆写保留学校前置规则，并提供 `cn_domain` / `cn_ip` 定义及最终规则之前的大陆 DIRECT 规则，再调用 [HK-default 脚本](clash-verge-hk-default.js)，使末尾为 `MATCH,HK`。原有 DNS/TUN 与其他订阅未因该次发布改变。

## HK-default 脚本的实际职责

脚本要求唯一且含非 DIRECT 节点的 HK 组，以及启用的 `cn_domain`、`cn_ip` provider 定义和末尾规则之前的对应 DIRECT 规则。先完成校验，再移除 HK 组中的 DIRECT、删除 MATCH/FINAL、追加唯一 `MATCH,HK`；保持其他规则与成员顺序。

它不会创建大陆 provider，不会自行补齐学校规则，也不证明 provider 已成功加载或节点可用。缺前提时报 `missingCN` 或 `missingHK`。禁止将此脚本不经检查直接套到没有大陆 provider 的基础订阅。

## 可复现边界

仓库包含 HK-default 脚本及其回归测试。测试中的五条 Monash/Okta 规则是 fixture，不能冒充本机私有覆写的完整导出。

部署记录确认学校规则被保留、Monash Okta 经 HK 返回 302、CUHK 经 hk 后缀 HK。记录还确认大陆 provider 由缓存迁入持久 merge，并经过真实刷新验证；本机完整 merge 内容、provider 来源和其他覆写仍需后续获准读取后才能完整复现。

不得用猜测的 provider URL 或测试规则重建私有配置。本次仅记录差异，不调整分流、不重新导入或刷新客户端。

## 被大陆列表误判的境外服务

u1 的 `cn_domain` 来自 geosite:cn，会把有 ICP 备案的境外服务（如 Lark 国际版 larksuite.com）判为大陆。这类修正放进订阅生成器的 `HK_RULES`，而不是各设备的覆写：基础规则位于客户端追加的大陆 provider 之前，所有设备刷新订阅即可同步。见 [Lark 分流记录](../docs/lark-routing-2026-09-23.md)；2026-09-23 晚补充字节海外 CDN，见 [韩国上游与 Lark CDN 记录](../docs/kr-upstream-lark-cdn-2026-09-23.md)。

旧 `TW-AI` 节点已更名 `KR-AI`。客户端里若有按节点名写的覆写或手动选择，需要改成新名称。

## 其他设备

u2、Shadowrocket 继续使用各自已有链接，但是否更新、实际启用配置及覆写仍待设备验证。V2 文件可下载不表示已具备 u1 的 HK-default 逻辑。Shadowrocket 的 select 组与 Mihomo fallback 分开验收；HY2 外部失败未确认修复。

## 订阅级 AI 持久覆写模板（2026-11-02）

[AI override 脚本](clash-verge-ai-override.js)用于需要临时固定韩国 SOCKS 路径的单个订阅。私有覆写必须先提供唯一的 `KR-SOCKS` socks5 节点；公共模板本身不创建或携带凭据。私有 script wrapper 可从已验证节点提供配置，再调用此模板；部署时核对节点注入机制没有意外改变组成员。脚本应作为该订阅持久脚本链的最后一个规则处理步骤，不能仅写入下载缓存。

脚本将 `claude.com`、`claude.ai`、`claudeusercontent.com`、`anthropic.com`、`openai.com`、`chatgpt.com` 的 DOMAIN-SUFFIX 规则置前，替换这六个域名原有的同类规则，使其不被前置 GeoSite、关键词或末尾规则遮蔽。其他规则的原文和相对次序、节点、组名、DNS/TUN均保持；缺失/重复/同名组歧义的目标节点或无效规则数组会先报错，不留下半修改结果。重复执行结果不变。

该模板不是所有用户的新默认策略，也不表示已在本机安装或已验证真实上游。部署者须将它与既有脚本组合，读取最终配置后验证实际命中，并在刷新订阅后重新验证。回滚恢复该订阅的原持久脚本与私有覆写，不修改其他订阅。离线回归入口：`node infra/tests/test_clash_verge_ai_override.cjs`；真实认证、出口、流式完成由设备验收记录证明。
