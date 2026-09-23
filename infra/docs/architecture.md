# 当前架构

适用范围与最后验证时间见 [生产状态](production-state.md)。本页依据 2026-09-21 正式发布记录及 V2 源码，分别描述基础订阅、u1 客户端运行配置和服务器。历史版本见 [历史索引](history/README.md)。

## 流量路径

```text
u1 Mac：V2 订阅 + 持久客户端覆写 + 原有全局配置
  ├─ 私网 / 大陆规则命中 → DIRECT → 设备当前网络
  ├─ 学校既有规则 / 其他未匹配 → HK
  │    └─ 香港 VPS 的 HK 身份 → 香港出站 → 目标服务
  └─ AI 规则 → AI → AI-AUTO
       └─ 香港 VPS 的 AI 身份 → 韩国上游 → AI 服务
            旧 KR-AI 8444 仍可手动回退

只有基础订阅、没有 u1 覆写的客户端：
  私网 DIRECT；AI 走 AI 组；订阅域名 / GFW 命中 HK；未匹配 DIRECT
  u2 与 Shadowrocket 的最终设备状态仍需单独确认
```

上述为路径概览，具体优先级取决于实际规则顺序。客户端 DIRECT 从设备网络发起；服务器的直连出站从 VPS 发起。两者在不同位置执行，不能把客户端 DIRECT 画成香港出口。

## 香港单机入口与出口

| 入口 | 协议与身份 | 用途 |
|---|---|---|
| 8445/TCP | VLESS + Vision + REALITY，HK/AI 独立认证身份 | HK 身份用原出口；AI 身份经 auth_user 路由到韩国上游 |
| 443/UDP | Hysteria2，HK/AI 独立认证身份 | 异构备用入口；外部路径失败仍待定位 |
| 8444/TCP | 原 SS2022 KR-AI（原 TW-AI） | 同一韩国上游的旧入口，尚未关闭 |
| 443/TCP、80/TCP | Caddy | AssistHub、订阅 HTTPS、证书签发路径 |

u1/u2 的 IPv6 入口分别为 `2400:8d60:6::a1`、`2400:8d60:6::b2`，共享同一 VPS 与上游。独立地址不构成独立主机、前缀或供应商故障域，也没有“封一个必定只影响一人”的保证。

REALITY 的已配置握手目标为 `www.microsoft.com`。未认证 TLS 目标响应与合法用户代理认证是不同检查；前者不能证明不可识别或端到端健康。HY2 备用的价值是提供不同传输路径，不能仅由 REALITY 外层使用 TCP 推断它不能转发用户 UDP；当前 AI 出站另有显式 UDP 拒绝策略。

## 节点与分组

V2 Mihomo 包含七个节点：HK-REALITY-V4、HK-REALITY-V6、HK-HY2；AI-REALITY-V4、AI-REALITY-V6、AI-HY2；旧 KR-AI。

HK 是 fallback，顺序为 REALITY IPv4 → IPv6 → HY2。AI 是 select，可选 AI-AUTO 或 KR-AI；AI-AUTO 是 fallback，顺序为 AI REALITY IPv4 → IPv6 → HY2。不能把节点数量等同于服务器数量，也不能把 fallback 描述为已经完成测速择优。

Shadowrocket `.conf` 使用 select 组；`.conf-safe` 仅保留 HY2 和旧 KR-AI 相关选择。生成和结构校验通过不等于设备已经导入、启用或自动切换。

## 分流与 DNS 的边界

`routing_policy.py` 统一生成基础订阅的 7,022 条内联规则（2026-09-23 起含强制 HK 层，放在 GFW 快照和客户端大陆 provider 之前，用于被大陆列表误判的境外服务，目前只有 Lark 国际版），最后仍为 DIRECT。V2 身份迁移没有将通用订阅切换为“大陆直连、其余香港”。u1 的这一效果来自 [客户端覆写](../clients/README.md)。

基础 Mihomo DNS 配置包括 fake-ip、DNS IPv6 关闭、经 HK 的 DoH，以及独立的节点域名 bootstrap DNS。u1 的原有全局 DNS/TUN 继续参与最终配置；本页不以生成器字段冒充实机全部配置。基础订阅无远程 GFW/GeoSite/GeoIP 启动依赖，u1 另有大陆 provider，运行依赖需要分别核对。

## 配置生成与发布

```text
GitHub 版本化代码、测试、规则快照
                 ↓ 审查后的工具安装（独立操作）
服务器本地凭据 + 当前服务配置 + 规则快照
                 ↓ 读取输入基线、共享锁、候选生成与校验
  服务配置候选                 全用户、全格式订阅候选
       ↓ 目标版本 check              ↓ 结构 / 身份校验
  单文件原子替换               订阅目录整代原子交换
       ↓ 服务加载另行控制            ↓ 客户端下载
                               持久覆写 → 启用 → 路由验证
```

代码与本地凭据共同作为生成输入；GitHub 不负责产生或承载真实私钥。单文件替换、订阅目录交换各有原子边界，凭据、配置、运行进程与所有客户端之间没有跨资源事务。GitHub 合并不表示服务自动加载，也不表示订阅或设备自动更新。

当前仅四个 V2 模块已记录安装，status/traffic 尚未更新，9090 未恢复。具体维护边界见 [运维手册](runbook.md)。
