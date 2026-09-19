# 2026-09-19 实机维护记录

## 第一阶段工具部署

工具基线为 `9ca71915a16cfc9ba760c694c5d508919af4277f`，已推送并核对远端 main。随后通过 SSH 进入 VPS，未使用 VNC。

实机 sing-box 1.14.0、OpenSSL 3.0.13；原 sing-box 配置 check 退出 0。Caddy 与 sing-box active，AssistHub HTTPS 200，8444/8445 和 UDP 443 监听存在，WireGuard disabled/inactive。

9090 Clash API 未配置，连接失败；流量统计进程 active 并不代表有效采样。此项未改动，须后续独立维护。

旧服务器订阅生成器/校验器与仓库 90f359c 的对应脚本哈希一致；不能把本次问题归因于这两个脚本漂移。旧 buildconfig 副本存在差异。u2 服务器四文件哈希与客户端下载内容完全一致，定位证据已覆盖生成文件与下载文件两层。

备份位置为服务器 root 私有目录 `/root/runcaihub-maintenance-20260919-192927/`。备份包含凭据、sing-box、Caddy、订阅及已有维护工具/相关单元；不在 Git。

仅安装已审查的维护工具；安装后 6 个关键脚本与仓库逐字节一致，verify-conf 验证 4 份文件通过。sing-box/Caddy 的 PID 分别保持 23623/895，凭据、sing-box 配置、Caddyfile 哈希未变，AssistHub HTTPS 仍 200。没有执行生成器、重启、netplan apply、WireGuard 或 IPv4 变更。

## u2 临时恢复发布

用户要求使用 URL，已将本机经过空缓存和真实访问测试的完整离线配置，原子替换到 u2 原有 YAML 订阅地址。此前的服务器私有备份保留旧版。未更改订阅标识，未将 URL 或凭据提交。

文件 264066 字节，SHA-256：`e536b00ace1a4bfac118b696fe867bcd00ff57b0df80f3a484e2cba4dd99f334`。服务器 HTTPS 回读与外部经台湾下载均与候选逐字节一致。sing-box/Caddy 的 PID 未变，未修改其配置。u1 与两个 Shadowrocket 变体在此临时发布步骤尚未替换。

此恢复版的规则、DNS、入口选择变化与维护证据中的离线测试一致；必须继续把同样的规则策略集成到仓库生成器，避免旧生成器重新覆盖恢复版。在新生成器部署前，不运行旧版 runcaihub-subs。

首次下载路径与下载后分流不同。直连订阅域名 TLS 失败的客户端仍需借已可用代理完成首次更新；新文件内置订阅域名走 HK 的规则。朋友设备尚未回传新版启用及实际访问结果，不能声明 Windows/朋友 Mac 已验收。

## 回滚

如仅需恢复 u2 YAML，从上述备份的 `srv/runcaihub-subscriptions/` 读取同名文件，先写到同文件系统、服务目录外的私有 staging，再以原权限原子替换。不要回滚整个服务，不需要重启 sing-box 或 Caddy。后续发布各变体前继续独立备份并记录哈希。
