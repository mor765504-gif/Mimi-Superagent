# Clash Verge 客户端 HK 默认出口覆写（2026-09-20）

本次用户授权仅纠正本地客户端：保留现有大陆／私网 DIRECT 和 AI 规则，未匹配流量走 HK；HK 组移除 DIRECT，避免组内故障回退直连。这里不推导或断言防火墙具有“单方向”行为。

脚本：[clients/clash-verge-hk-default.js](../clients/clash-verge-hk-default.js)。将完整 `main(config)` 放入对应订阅的持久化 Clash Verge 脚本覆写，在现有 Monash/Okta 前置规则合并后执行。

应用前必须同时具备：

- 唯一 HK 组，至少一个非 DIRECT 成员。
- `cn_domain`、`cn_ip` 两个 provider 定义，类型为 http/file/inline，且未显式禁用。
- 首个 MATCH/FINAL 之前已有 `RULE-SET,cn_domain,DIRECT` 和 `RULE-SET,cn_ip,DIRECT`（允许 `no-resolve`）。

缺大陆前提时报 `missingCN`，缺可用 HK 组时报 `missingHK`；拒绝时不修改输入。脚本只移除 HK 成员中的 DIRECT、删除 MATCH/FINAL 并追加唯一 `MATCH,HK`；其余规则、provider、AI、DNS、节点身份及 HK 成员顺序不变。可重复执行。脚本检查配置结构，不证明 provider 已成功加载或代理可达。

仓库离线订阅目前没有上述大陆 provider/规则，不能直接套用此脚本。订阅生成器、跨格式策略与历史验收记录均未修改；未来大陆离线规则设计另行处理。

本地验证：`node tests/test_clash_verge_hk_default.cjs`，覆盖 MATCH/FINAL 转换、五条模拟 Monash/Okta 前置规则保留、其他字段保留、幂等和 11 种拒绝情况；`node --check clients/clash-verge-hk-default.js` 通过。未修改 Python，未重跑 Python 全套。

已观察到的本机实测结果（证据由主协调者采集，本执行者未独立复测）：

- 已安装仓库当前脚本并重新激活客户端；核心 API 确认大陆 cn_domain/cn_ip DIRECT 在 MATCH,HK 之前，HK 已移除 DIRECT，AI 仍选择 TW-AI。
- 当前生成配置的原生 Mihomo `-t` 通过。
- Zotero：覆写前 curl 35 / TLS 失败，覆写后证书验证开启下 HTTP 200，并捕获 Match → HK 连接。
- CUHK：前后均为 DomainSuffix hk 路由，当前 HTTP 200；不是本次修复成果。
- Okta：经 HK 返回 HTTP 302；Baidu：HTTP 200。
- 保留路由已获真实连接证明：新建显式本地代理 CONNECT，开启 TLS 证书验证并保持连接，以精确源端口关联核心 connections API。`www.baidu.com` → RuleSet cn_domain → `[DIRECT]`；`api.openai.com` → DomainSuffix openai.com → `[TW-AI, AI]`。

上述验证覆盖当前本机配置的解析、规则与实际代理连接路径；未完成已登录浏览器中的真实业务验收，也未验证一次新的远程订阅刷新后的行为，不扩展为全量验收结论。本次未访问 VPS，未修改订阅生成器；脚本仍要求预先存在大陆 provider 和 DIRECT 规则。

回退时，从私下保存的备份逐字恢复原 profile 脚本，再重新激活客户端配置；不删除或改动其他覆写，包括原有 Monash/Okta 规则。私有备份不入库。
