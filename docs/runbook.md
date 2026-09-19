# 运维手册

## 日常体检

```bash
ssh root@23.27.96.243
/usr/local/bin/runcaihub-status
```

输出涵盖：服务状态 / 监听端口 / REALITY 伪装检查 / 证书到期 / UFW / 磁盘 /
每用户流量 / AssistHub 健康 / 异常日志（已排除正常伪装）。

**看重点：**

| 项 | 正常值 |
|---|---|
| 四个服务 | 全部 `active` |
| REALITY 伪装 | 返回 `CN = www.microsoft.com`，`Verify return code: 0` |
| 证书剩余 | > 30 天（Caddy 自动续期，少于 30 天说明续期有问题） |
| 真实异常 | `0 行` |
| AssistHub | `200` |

## 看谁用了多少流量

```bash
/usr/local/bin/runcaihub-traffic report
```

```
总计(自 sing-box 启动): 12.34 GB
按用户归属(轮询捕获):   11.90 GB
  客户端 IP                  用量   占比
  113.84.x.x             8.20 GB  68.9%     ← 某个人
  27.115.x.x             3.70 GB  31.1%
```

**注意**：归属是按**客户端公网 IP** 做的（Clash API 不暴露代理用户身份）。
三人各用自己的网络所以天然可分；但**动态 IP 会分裂成多个桶**，
CGNAT 可能把两人合并。

清零：`/usr/local/bin/runcaihub-traffic reset`
（`grand` 总数来自 sing-box 自己的计数器，有 `cache_file` 持久化，跨重启保留。）

## 加一个用户

1. 编辑 `/root/.runcaihub-cred.json`：在 `users` 数组里加一项
   （`name` / `uuid` / `hy2_password` / `ss2022_key`）。
   生成值：`sing-box generate uuid`、`sing-box generate rand --base64 24`、
   `sing-box generate rand --base64 32`
2. 加一个 IPv6 入口：改 `scripts/addv6.sh` 里的 `ADDRS` 然后跑它
3. 改 `scripts/subs.py` 的 `TAGS`（新增一个订阅 ID，用
   `python3 -c "import secrets;print(secrets.token_hex(20))"` 生成）和 `V6` 映射
4. 跑 `python3 /root/runcaihub-buildconfig2.py && python3 /root/runcaihub-subs.py`
5. `sing-box check -c /etc/sing-box/config.json && systemctl restart sing-box`

## 停掉一个用户

从 `/root/.runcaihub-cred.json` 的 `users` 里删掉那一项，重跑 buildconfig + subs，
重启 sing-box。**他的订阅 URL 会立刻失效**（文件不再生成）。

## 证书

Caddy 自动续期，**不用管**。`23-27-96-243.sslip.io` 走 ACME HTTP-01（80 端口）。

**换 IP 后必须同步改的东西**（sslip 域名把 IP 写死在域名里）：

| 位置 | 改成 |
|---|---|
| `/etc/caddy/Caddyfile` 的站点名 | `新-IP-带横杠.sslip.io` |
| `/etc/sing-box/config.json` 里 hy2 的 `server_name` + 证书路径 | 同上 |
| `scripts/subs.py` 的 `DOMAIN` / `IP` | 同上 |
| GPT Action 的 URL | `https://新-ip.sslip.io/assisthub` |

改完 `systemctl reload caddy`，Caddy 会自动签新证书。

## 排错

### 大陆连不上，境外正常

**先判断是不是 IP 被封**（不是机器问题）：

```bash
# 在大陆侧（手机浏览器即可）打开
https://23-27-96-243.sslip.io/assisthub/health
```

- 能开 → IP 没被封，问题在客户端配置
- 打不开，但 `https://test-ipv6.com` 能开 → 可能是 v6 路径问题
- 都打不开 → **IP 大概率被封了**，走"换 IP"流程

### 某个用户连不上，其他人正常

1. 确认他的订阅 URL 还能打开
2. 看他的客户端是不是选在了 `HK-REALITY-V4`（v4 共享入口，可能被封了而 v6 没事）
3. 服务端验证他的凭据：`python3 /root/runcaihub-v6verify.py`

### Shadowrocket：规则不生效 / 只有手选节点才通

**症状**：全局路由切「代理」+ 手选节点能用；切「配置」就不行，被墙网站打不开。

**原因**：Shadowrocket 的「订阅」**只带节点，不带规则**，规则只存在于「配置」。
这是它的设计，配置内容怎么写都绕不过。

**处置顺序**：

1. 确认走的是 **「配置 / Config」入口**（不是「订阅」），且 **全局路由设为「配置」**
2. 若 `.conf` 导入后仍不生效，改用 **`.conf-safe`**——它去掉了未经实测的
   REALITY 语法，只用确定可用的 `hysteria2` / `ss`
3. 仍不行 → 判断问题在火箭的「配置」机制本身，而不是配置内容。
   建议换 Clash 系客户端（Stash 等）直接用 `.yaml`，与电脑端行为完全一致

**已知坑**：`[Proxy Group]` 引用了 `[Proxy]` 里**不存在**的节点，
会让 Shadowrocket **拒绝整个配置**（表现为导入无效、规则全不生效）。

```bash
python3 scripts/verify-conf.py    # 校验组 → 节点的引用一致性
```

**验证分流是否生效**（在有问题的那台设备上打开）：

```
https://chatgpt.com/cdn-cgi/trace
```

| 结果 | 含义 |
|---|---|
| `loc=TW` | AI 走台湾，分流正确 |
| `loc=HK` | 走了香港 → OpenAI 封香港，GPT 打不开 |
| `loc=CN` / 打不开 | 直连了，规则没生效 |

> 注意别用 `www.cloudflare.com` 做探针——它在白名单里属于「直连」，
> 显示 `loc=CN` 是**正确行为**，说明不了任何问题。

### 网页能开但很慢

- 大概率是**被限速**（封锁的前兆），不是断了
- 看 `/usr/local/bin/runcaihub-status` 的流量：
  如果某个客户端 IP 跑得特别猛，先让那个人降速

### HTTPS 报证书错误

```bash
ls -la /var/lib/caddy/.local/share/caddy/certificates/acme-v02.api.letsencrypt.org-directory/
journalctl -u caddy -n 30 --no-pager | grep -iE "acme|error"
```

Caddy 签证书需要 80 端口开放且域名解析正确（sslip 自动满足）。

### 日志里一堆 `REALITY: processed invalid connection`

**这是正常的。** 见 [decisions.md](decisions.md#7-日志判读)。

## 应急：SSH 都进不去

Evoxt 面板 → VM → **VNC 控制台**（带外通道，不依赖网络可达性）。

## 回滚

改造前的全部原始文件：

```
/root/runcaihub-backup-20260919-170646/
    sing-box-config.json    Caddyfile    subscriptions-old/    wg0.conf
```
