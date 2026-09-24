# 运维板块（area/sre）

负责 VPS 的"看得见、查得到、修得了"。代码在 `sre/`，分支 `area/sre`，worktree `.worktrees/sre`。

## 已上线：VPS 状态镜像（2026-09-24）

- VPS 上 `sre-state.timer` 每分钟运行 `/usr/local/lib/sre/state/publish.py`，把状态写进本仓库分支 **`state/vps`**（只有 VPS 写，推送用 VPS 专用 deploy key，本地 pre-push 钩子只放行这个分支）。
- 配置类（`state/`：主机、防火墙、端口、systemd 单元、部署版本、Hermes/sing-box/Caddy 配置）一有变化 1 分钟内提交；运行指标（`live/`：服务状态、Core 健康、VPN 连接与握手失败、节点自测、证书）每 5 分钟或健康状况变化时提交。
- `drift.md`：服务器上来自仓库的文件与 `main` 逐个比对（runcaihub 模块、systemd 单元、Caddyfile、各 SOUL.md、sre 自身）。
- 密钥：值一律不出服务器。按键名打码（带盐 HMAC 前缀，值变了 diff 看得出来）；推送前用服务器上全部密钥值和常见密钥格式做全文比对，命中即拒推（`/var/lib/sre-state/guard-refused.txt` 只记文件名）。
- 节点自测是 VPS 回环（sing-box 作客户端，按 u1 的火箭订阅 `.txt` 建连），验证服务端配置和订阅链接；看不到大陆到香港这段路。

安装/更新：把 `sre/` 拷到 VPS 后 `sh sre/install.sh`。回滚：`systemctl disable --now sre-state.timer`，删 `/usr/local/lib/sre`、`/etc/systemd/system/sre-state.*`；分支和 deploy key 在 GitHub 上删除。

## 下一步

「维修利亚的秘秘」：Hermes 新 profile（Agent 形态，和秘书小姐同一方式扫码创建），读这份镜像和实时状态做诊断，分级权限执行修复。
