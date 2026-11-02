# Lark 国际版改走 HK（2026-09-23）

发布时间：2026-09-23 12:13:53 HKT。范围：订阅生成器、VPS 已安装模块、正式订阅、u1 Mac Clash Verge。源码提交 `feea348`。

## 现象与根因

u1 Mac 上 Lark（国际版，open.larksuite.com）很慢，单个页面约 8 秒。核心 connections API 显示 `open.larksuite.com`、`accounts-jp.larksuite.com`、`slardar-bd-sg.larksuite.com` 全部命中 `RuleSet cn_domain → [DIRECT]`，即从大陆直连境外（SG/JP）。

误判链路：u1 的 `cn_domain` provider 来自 `MetaCubeX/meta-rules-dat` 的 `geo/geosite/cn.mrs`，其上游为 v2fly `domain-list-community`：

`cn` → `include:geolocation-cn` → `include:bytedance @-!cn` → `include:lark` → `include:lark-global` → `larksuite.com`

`larksuite.com` 有北京 ICP 备案（京ICP备16045432号-3），上游据此把它归为"大陆有接入点"，且没有 `@!cn` 标记，因此进入 geosite:cn。

基础订阅同样受影响：离线 GFW 快照不含 lark 条目，Lark 落到 `MATCH,DIRECT` / `FINAL,DIRECT`。所以 u2、Shadowrocket 也会直连，不只是 u1。

## 修改

`routing_policy.build_*_rules` 新增 `hk_rules` 参数，放在订阅域名规则之后、GFW 快照之前；`subs.py` 新增 `HK_RULES = ["DOMAIN-KEYWORD,larksuite"]`。基础订阅规则由 7,019 条变为 7,020 条，第 33 条（下标 32）为 `DOMAIN-KEYWORD,larksuite,HK`。

因为客户端覆写追加的 `cn_domain` / `cn_ip` 位于基础规则之后，这条规则对 u1 也先于大陆 provider 生效，无需客户端单独覆写。

故意不整组代理 `lark-global`：其中 `larkoffice.com`、`lark.cn` 等是国内飞书域名；`feishu.cn` 同样保持 DIRECT。

## 验证

| 层 | 结果 |
|---|---|
| 离线回归 | VPS 临时副本（Python 3.12.3、系统 OpenSSL）`unittest discover` 123 项 OK；`git diff --check` 通过；HK-default JS 测试 PASS（Mac node） |
| 冻结基线 | legacy 逐字节基线测试保留，只把 `HK_RULES` 注入冻结渲染器，其余字节仍须一致 |
| 原生解析 | 合成订阅（非真实凭据）经 Mac 上 Clash Verge 自带 Mihomo v1.19.29 `-t` 通过；假 SS 密钥需替换为合法 base64，属夹具问题 |
| 安装前比对 | VPS `/usr/local/lib/runcaihub` 六个模块与仓库 `main`（`ab2ac88`）一致 |
| 安装 | 只替换 `routing_policy.py`（755）、`subs.py`（644），保持原权限；未跑 install.sh，未重启任何服务 |
| 发布 | `runcaihub-subs` → "all users and formats validated; subscription directory atomically published"；8 个文件，目录 caddy:caddy 700 |
| 发布差异 | 与发布前备份逐文件 diff：6 个带规则文件各只新增 `DOMAIN-KEYWORD,larksuite,HK` 一行；2 个 `.txt` 无变化 |
| u1 刷新 | 从原订阅链接拉取新 YAML（第 32 条为 lark 规则）写入缓存；运行配置按合并结果重建，Mihomo `-t` 通过，热重载 204 |
| u1 命中 | 运行规则 7,027 条：lark 在第 37 条，`cn_domain` 第 7024 条，`MATCH,HK` 第 7026 条；连接显示 `DomainKeyword larksuite → [HK-REALITY-V4, HK]`；百度仍 `cn_domain → DIRECT` |
| u1 请求 | open.larksuite.com 连续 8 次 200，0.60–1.37 s（改前 1–8 s 并有超时） |

u1 刷新未通过 Clash Verge 界面完成（界面控制未获授权），而是写入订阅缓存并重建运行配置；下次在客户端手动或自动更新订阅时，Verge 生成的结果应与之相同。u1 此前临时加在订阅级 rules 增强里的同一条规则已删除，避免与订阅重复。

## 未完成与已知问题

- u2 实际设备、Shadowrocket 尚未刷新验证。
- 仅做了 HTTP 可达与命中验证，未做 Lark 客户端完整业务验收（消息、文档、会议）。
- 同一时段 u1 直连的 `www.feishu.cn`、百度偶发 2–8 s 或超时，属本机直连出口表现，与本次改动无关，未处理。
- VPS checkout `/opt/runcaihub-infra` 未同步（仍为旧提交），与已安装模块不一致的情况与此前相同。

## 回滚

VPS 私有备份：`/root/runcaihub-backups/lark-20260923-121330/`（发布前订阅目录及两个旧模块）。按运行手册做受控整目录恢复并回读，不需重启代理。u1 本地备份为 Clash Verge 数据目录下 `*.before-lark-*` 文件。
