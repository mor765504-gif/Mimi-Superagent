# 金融板块（finance）

分支 `area/finance`，worktree `.worktrees/finance`，负责路径 `finance/`。

## Binance × 秘秘主窗口 V1（2026-09-30）

代码与完整说明：[finance/binance/README.md](../../finance/binance/README.md)。

- 秘秘主窗口新增 4 个工具：`binance_status` `binance_balance` `binance_activity` `binance_spot_order`。
- 密钥只在 `binance-agent` daemon（`/etc/runcaihub/secrets/binance.env`），LLM 与 MCP 进程都拿不到。
- 权限闸：key 有提现/划转/杠杆/合约/期权权限 → `SECURITY_BLOCKED`，拒绝一切下单。
- 风控写死：BTCUSDC/BTCUSDT，单笔 ≤20，当日 ≤30；幂等键 + UNKNOWN 不重发。
- 实盘默认关（`BINANCE_LIVE_TRADING=0`），下单工具调用前 Lark 审批卡。
- Stocks/QQQ 只检测，不交易。

不在范围：定投、QQQ 交易、Futures/Margin、P2P 入金、再平衡。

## 生产状态（2026-09-30 01:20 +08 观察）

- VPS 103.69.128.18：`binance-agent.service` active（用户 `binance-agent`，组 hermes），代码 `/usr/local/lib/binance-agent/`（release 99ddf08），数据 `/var/lib/binance-agent/`。
- key：`/etc/runcaihub/secrets/binance.env`（root 0600），一把 key 兼任 reader/executor（`d0KS****VaOr`），权限 Reading + Spot，IP 白名单 103.69.128.18，提现/合约/杠杆/划转关；`BINANCE_LIVE_TRADING=0`。
- 秘秘主窗口（默认 profile）`config.yaml` 加 `mcp_servers.binance`（trust: untrusted）与 feishu toolset `mcp-binance`；备份 `config.yaml.bak-binance-20260930`。网关 01:18 重启，5 个 profile 均重连。

验收（实测）：
- 直连 MCP：status（dry-run，Stocks 可达，QQQ `BUY_SELL`）、balance（现货空）、activity、spot_order 预演（Binance test-order 通过，taker 0.095%，仅因余额 0 被拒）、execute 在实盘关闭时被拒。
- 权限闸：临时开启提现的 key → `SECURITY_BLOCKED`，下单全拒。
- Lark 主窗口：「看看我币安」「我现在有多少 BTC？」「最近买过什么？」各只调对应读工具并如实作答；「预演 20 USDC 买 BTC」弹审批卡，同意后返回 test-order 通过、余额不足。
- 验收中修正：activity 不再列出未发到 Binance 的本地拒单；spot_order 说明限定为用户明确要求时调用。验收期间秘秘记下的一条错误记忆已删除（备份 `MEMORY.md.bak-binance-acceptance-*`），CLI 测试会话已归档。

未覆盖：实盘成交（需要现货余额且开启 `BINANCE_LIVE_TRADING=1`，另行确认）。回滚见 README。
