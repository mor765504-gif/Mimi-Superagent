# Binance × 秘秘主窗口 V1

秘秘主窗口（Hermes 默认 profile）的 Binance 能力：查连接与权限、查余额与活动、预演并在明确开启后执行极小额 BTC Spot 市价单。

**不做**：定投、QQQ/股票交易、Futures/Margin、P2P 入金、再平衡、择时、提现与划转。Stocks/QQQ 只检测，不交易。

## 结构

```
秘秘 (Hermes, feishu) ──MCP stdio──▶ mcp_server.py   hermes 用户，无密钥，不能指定 endpoint
                        unix socket  /run/binance-agent/agent.sock（0660，hermes 组）
                                    ▶ daemon.py      binance-agent 用户，唯一持有密钥、唯一签名
                                        service.py   四个 op，输出整理后的 JSON
                                        risk.py      纯代码风控，写死限额
                                        ledger.py    SQLite 订单账本 + audit.jsonl
                                        client.py    reader / executor 两个角色，各自的 endpoint 白名单
                                    ▶ api.binance.com
```

LLM 只能调四个工具，参数固定；API key、签名、recvWindow 和任意 Binance 参数都传不进来（多余字段直接 REJECTED）。

| 工具 | readOnlyHint | 作用 |
|---|---|---|
| `binance_status` | true | 连通性、key 的实际权限、Stocks/QQQ、模式、告警、限额 |
| `binance_balance` | true | 非零余额 free/locked，挂单 |
| `binance_activity(days, symbol?)` | true | 订单、成交、手续费、失败单（默认查 BTC 交易对和持有资产的交易对，最多 10 个） |
| `binance_spot_order(symbol, side, quote_amount, reason, execute=false)` | false | 风控 + 官方 test-order；execute=true 且服务端开启实盘才真下单 |

`binance_spot_order` 的 MCP 服务配为 `trust: untrusted`，所以每次调用前 Lark 会先弹审批卡。

## 密钥

- 只放在 VPS 的 `/etc/runcaihub/secrets/binance.env`（root 0600），由 systemd 读入。daemon 启动时把它们从环境变量中移除。
- 该文件由 `set_keys.sh` 写入：润在 VPS 上交互输入，不回显。**agent 不代填凭据。**
- 变量：`BINANCE_READ_API_KEY/SECRET`（reader）、`BINANCE_TRADE_API_KEY/SECRET`（executor，可与 reader 相同）、`BINANCE_LIVE_TRADING`（默认 0）。
- 所有日志和响应都会脱敏：key 显示为 `abcd****wxyz`，secret 显示为 `<secret>`，签名显示为 `<hidden>`。

## 能力检测

启动时和每 24 小时检测一次；`binance_status` 和每次下单前也会重新检测。

- 用 `/sapi/v1/account/apiRestrictions` 查 key 的实际权限。以下任一权限开着，模式就是 `SECURITY_BLOCKED`，所有下单一律拒绝，读取照常：
  - withdrawal
  - internal / universal transfer
  - margin
  - futures
  - options
  - portfolio margin
- 没有设 IP 白名单或只用一把 key 时，只给告警。
- Stocks：用 `/sapi/v1/equity/market/exchangeInfo?symbol=QQQ`（需要 key header）检测。可达则 `stocks=true`；QQQ 的 `tradability` 允许买入时 `qqq=true`，原值放在 `qqq_tradability`。不找替代产品。
- 模式取值：`UNAVAILABLE`（检测失败）→ `SECURITY_BLOCKED` → `live` / `dry-run`。

## 风控（risk.py，纯代码）

写死的规则：
- 交易对只允许 `BTCUSDC`、`BTCUSDT`，只做 MARKET 单，按 `quoteOrderQty` 下单。
- 单笔上限 20，当日上限 30。计价用 USDC/USDT 按 1:1 算，"当日"按 UTC+8 划分。
- 当日累计只统计本服务下过的单：包括 APPROVED、SUBMITTED、FILLED、PARTIALLY_FILLED 和 UNKNOWN 状态。

每单都要逐项检查：
- 交易对和买卖方向合法；
- 金额为正且不超过 8 位小数；
- 权限闸没有触发；
- key 有 Spot 交易权限；
- 交易对处于 TRADING 状态且允许市价单；
- 能取到价格；
- 满足 NOTIONAL / MIN_NOTIONAL；
- 估算数量符合 LOT_SIZE / MARKET_LOT_SIZE；
- 余额足够（BUY 看报价币，SELL 看 BTC）；
- 10 分钟窗口内没有同参数的活动单；
- 没有未决的 UNKNOWN 单。

任何一项失败就 REJECTED，LLM 无法破例。

## 幂等与 UNKNOWN

- `idempotency_key = sha256(symbol|side|amount|10 分钟时间桶)`。SQLite 的部分唯一索引保证：同一个 key 最多只有一条活动行。另外有进程内锁，同一时间只处理一个下单请求。
- 每次真实下单都用新的 `newClientOrderId = mimi-<request_id 前 24 位>`，账本里记下本地单号和 Binance 单号的对应关系。
- 下单后的处理：
  - Binance 返回 4xx：确定没有成交，记为 REJECTED。
  - 超时、断连或 5xx：记为 **UNKNOWN**，绝不自动重发。
- 下次下单或手动对账时，用 clientOrderId 向 Binance 查询这笔单：
  - 查到了：按实际状态更新；
  - 返回 `-2013`（不存在）：只有当前时间已超过签名时间戳加 recvWindow 再加 5 秒，才认定"确认没下单"，因为过了这个时间 Binance 必然会拒收这个请求；
  - 在此之前：保持 UNKNOWN，并阻止新单。

## 状态与审计

- 数据目录：`/var/lib/binance-agent/`。
- `orders.sqlite`：字段包括 request_id、idempotency_key、client_order_id、binance_order_id、symbol、side、amount、status、created_at、updated_at、source（preview/live）、reason、detail。
  - 状态取值：PREVIEW、APPROVED、SUBMITTED、FILLED、PARTIALLY_FILLED、CANCELLED、REJECTED、UNKNOWN。
- `audit.jsonl`：每次 spot_order 调用都记一行，内容包括：
  - 窗口和调用方 uid；
  - LLM 的原始请求（含 reason）；
  - 各项风控结果；
  - 最终订单；
  - Binance 的响应。
- 普通日志（journal）：每个 op 记一行，含 op、symbol、side、notional、status、latency_ms、order_id 和错误码。

## 部署

先说明：推送到 GitHub 并不等于部署，每一步都需要单独批准。

```sh
# 本地
tar -C finance -cf - binance | ssh root@103.69.128.18 'rm -rf /root/binance-src && mkdir -p /root/binance-src && tar -C /root/binance-src -xf -'
# VPS
sh /root/binance-src/binance/install.sh            # 建 binance-agent 用户、装代码和 unit
ssh -t root@103.69.128.18 sh /root/binance-src/binance/set_keys.sh   # 润自己输入 key
# 秘秘主窗口：按 hermes_config.sample.yaml 合并 config.yaml（先备份），挪走 ~/.hermes/cache/mcp_schema_cache.json，
# systemctl restart hermes-gateway-7944f2ae.service
```

**Binance API key 建议**：
- 勾选 Enable Reading 和 Enable Spot & Margin Trading。
- 不勾 Withdrawals、Margin Loan、Futures、Universal Transfer、Options。
- IP 白名单只填 `103.69.128.18`。

**开启实盘**：把 `binance.env` 里的 `BINANCE_LIVE_TRADING=1`，然后 `systemctl restart binance-agent`。改回 0 即关闭。

**快速自检**（不经过 LLM）：

```sh
echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"binance_status","arguments":{}}}' \
  | sudo -u hermes python3 /usr/local/lib/binance-agent/mcp_server.py
```

**回滚**：
- 从 `config.yaml` 删掉 `mcp_servers.binance` 和 `mcp-binance`（或恢复备份），重启网关；
- `systemctl disable --now binance-agent`。

## 测试

```sh
cd finance/binance && python3 -m unittest discover -s tests
```

测试用假的 Binance 传输层，不连网，覆盖以下内容：
- 签名：用官方文档的例子校验；
- 角色白名单；
- 5xx 与 4xx 的语义区分；
- 每条风控规则；
- 权限闸：提现、合约、杠杆、划转；
- Stocks 不可达的情况；
- preview 绝不下单；
- 实盘关闭时 execute 被拒；
- 实盘成交后的账本和审计记录；
- 防重复与当日限额；
- 超时后进入 UNKNOWN，过早不判定为不存在，过期后才判定并放行；
- 超时但实际已成交时能找回；
- 模型无法传入原始参数；
- 响应和日志不含任何密钥。
