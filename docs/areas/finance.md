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

## 生产状态

见 `docs/SERVER_STATE.md` 的日期记录；本文件不代表已部署。
