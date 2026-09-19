# RuncaiHub 维护与迁移方案（待部署审查）

## 已观察到的故障

2026-09-19，本机 Mihomo 1.19.29 的 GFW provider 规则数为零，下载 EOF；AI 内联规则仍命中台湾。u2 下载配置在空缓存下因 GeoSite 下载 EOF 无法通过原生校验。经台湾获取四种订阅均 HTTP 200，而本地直连订阅域名在 TLS 握手阶段失败。上述结果不能推出 IP 已被封或并发是历史故障原因。

u2 隔离测试中，内置 GFW 后 Google 204、GitHub 200、ChatGPT 200/TW；Google/GitHub 命中 HK REALITY IPv4。当前 Mac 经批准加载内置规则后 Google 204、GitHub 200、X 200、ChatGPT 200/TW，TUN 保持启用。朋友 Windows、Mac 和 Shadowrocket 的实际加载状态仍待验收。

## 先恢复配置交付

保留已有凭据、端口和线路。生成完整的离线规则配置：AI 内联优先，私有地址直连，经过校验的 GFW 快照走 HK，其余直连。移除 HK 的 DIRECT 回退，IPv4 REALITY 优先，保留 IPv6/HY2 作为可用性待验证的备用。两种火箭配置各自只引用自身节点。

Clash 不在首次启动时下载 GeoSite 或 rule-provider；节点域名用独立 bootstrap DNS，公网解析使用可验证的加密 DNS 通路，避免依赖尚未建立的自身代理。Shadowrocket 精确参数以目标版本实际导入、导出及日志为准，不能把静态校验当实机验收。

规则快照注明 ACL4SSR 来源、版本/哈希、CC BY-SA 4.0 许可；服务端更新时先下载到临时文件，验证规则类型、数量和关键域名，再替换快照。下载失败保留有效版本。订阅必须可离线导入，以覆盖下载入口暂时不可达的情况。

## 再迁移身份与出口

保留 8445 REALITY 入站，为两人各自配置 HK/AI 独立认证身份，通过服务端 auth_user 路由指定现有香港/台湾出口。不增加额外加密层，不同时改变握手目标。现有 UUID 可保留作 HK，新增 AI UUID 只写服务器私有凭据，严禁进入仓库或报告。

迁移前必须适配生成器，避免其刷新 users 时删除新增身份。保留 8444，直到两人的 Mihomo 与 Shadowrocket 新 AI 路径都验收成功；未完成这些测试时不下线旧入口。撤销订阅不等于撤销已下载凭据，需分别验证用户认证及已有连接的撤销边界。

服务端按版本能力阻止代理访问回环、私网、链路本地和管理端点；规则要兼顾 IPv4/IPv6、TCP/UDP 和解析后的目标地址。先用无敏感测试端点验证，不读取真实内部管理接口。该步骤可能改变代理行为，独立审查、备份和验收。

## 部署与回滚门槛

第一阶段仓库加固独立提交并推送后，才进入 VPS：SSH 优先，失败才 VNC。只读记录实际配置结构、脚本哈希、systemd、sing-box 版本、9090 API、监听与 AssistHub 健康。版本与历史文档不一致时，以实机为准。

仅发布订阅时备份整个订阅目录；全部候选通过静态校验及空缓存 Mihomo 测试后原子交换，不重启 sing-box/Caddy。出错恢复原订阅目录，保留原链接标识。

任何 sing-box 修改先备份配置及凭据；新文件通过该服务器 sing-box check 后才替换。重启前说明中断风险和恢复命令，取得批准。单项改动、单项验收，失败恢复原配置并校验后重启，不叠加下一项修改。

始终不执行 netplan apply，不启用 WireGuard，不改 IPv4，不动 Caddy/AssistHub 443 TCP，不提前关闭 8444。不承诺任何架构不会被封锁。

## 第一手依据

- https://sing-box.sagernet.org/configuration/inbound/vless/
- https://sing-box.sagernet.org/configuration/route/rule/#auth_user
- https://sing-box.sagernet.org/configuration/shared/tls/#reality-fields
- https://wiki.metacubex.one/config/dns/
- https://wiki.metacubex.one/config/rule-providers/
- https://github.com/ACL4SSR/ACL4SSR/blob/master/LICENCE
- https://v2.hysteria.network/docs/advanced/Full-Server-Config/#obfuscation

## 最终验收

逐层记录服务器生成文件、客户端下载文件、实际启用配置、命中规则、最终出口；使用内容哈希和无凭据版本标识关联。两用户分别覆盖 HK/AI、国内直连、Google/X/GitHub、GPT 对话与上传、空缓存启动、更新失败保留旧版。服务端检查 AssistHub、原 8444、REALITY/HY2 及 9090，不把单次 trace 成功当作全部完成。
