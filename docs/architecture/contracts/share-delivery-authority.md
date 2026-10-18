# Share Intake 交付授权契约（B13）

日期：2026-10-18。状态：新增受控入口；B08/宿主接线待完成。旧入口保留
`c7b67c2b0` 行为，不能据此声称现有生产调用已具备撤权保护。本包不部署、不真实发送。

## 受控入口 API

以下函数的 `binding`、`authority` 是必填 keyword-only 参数。省略参数触发
`TypeError`；显式传 `None` 或无当前许可时，下载返回 403，导出抛 `PermissionError`。

```python
download_response_guarded(store, secret, path_and_query, now, *, binding, authority)
read_adopted_snapshot_guarded(store, file, *, binding, authority, deadline=None)
adopted_subtitles_guarded(store, file, source, *, binding, authority, deadline=None)
assemble_offline_guarded(module, parsed, completeness, provider, candidate_files,
                         positions, store, *, binding, authority,
                         asset_bindings=None, article_node=None)
```

模块分别为 `adapters.share_intake.download_server` 和
`adapters.share_intake.content_export`。

- 下载仍校验签名/期限，并在 `store.payload` 前后分别查询当前授权；拒绝重复的
  `exp`/`sig`，检查快照期限与身份。签名只定位内容，缓存及恢复目录不是许可。
- 原件读取保留 no-follow、大小、摘要、deadline 检查，在读取前和返回字节前查询授权。
  字幕在推导完毕后再查一次；离线包对源正文及每个实际纳入的资源分别授权，组装完后
  再查所有绑定。`asset_bindings` 以 `positions` 映射后的 candidate ID 为键。
  `parsed.source_snapshot_sha256` 必须匹配源绑定；资源许可不替代正文许可。
- `manual_selected` 来源保留非官方标签；原始字节保持不变。下载带非官方响应头和文件名
  前缀，字幕结果及离线包返回 provenance；离线 HTML/ZIP 内也有可读标签。

HTTP 配置入口：

```python
make_http_handler(store, secret, now=..., *, download_context=None)
serve(service, socket_path, http_port, stop=None, *, download_context=None)
```

传入 `download_context(handler) -> (ReleaseBinding, authority)` 后，每次请求进入受控
分支。回调必须从受信宿主认证本次请求，不能从查询串、模型文本或恢复缓存生成授权。
回调异常、结果缺失/格式错误、任一端口缺失都拒绝，不回退旧入口。
未配置回调（`None`）仍为过渡期旧路径，可凭原签名读取；这是兼容保留，不是受控模式。

## 绑定与宿主端口

`delivery_recovery.ReleaseBinding` 是不可变身份，不是 grant：

| 字段 | 约束 |
| --- | --- |
| `material_ref` | 非空 JSON 对象，精确源身份；JSON bool/number 不混同 |
| `principal` | 已认证主体；由宿主提供 |
| `operation` | `download` / `export` / `publish` / `deliver`，互不隐含授权 |
| `epoch` | 当前授权代次；由外部权威校验，缓存恢复不得回退它 |
| `snapshot_id` | `si_` 加 16 位小写十六进制快照 ID |
| `content_sha256` | 64 位小写十六进制，绑定实际释放字节 |
| `destination`、`idempotency_key` | publish/deliver 必填，绑定固定目的地与原请求；download/export 必须为空 |

`authority.authorize(binding)` 必须实时核对完整意图、主体、当前 epoch/撤权及该操作许可。
仅字面值 `True` 放行；异常、缺端口、truthy 值不放行。既有 Core 的读取许可不能当作
export/publish/deliver 许可。本包不缓存许可、不提供默认允许 authority。

`recovery_plan(binding, *, receipts=None, authority=None)` 只查询
`receipts.lookup(binding)`，不发送、不写回执：

- 精确的 `status=absent` + 当前许可才返回 `ready`；ready 不是预约/原子锁。
- `unknown`/accepted/pending、端口错误/缺失、身份不符均为 `reconcile`，不得重发。
- confirmed 必须有非空文本 `receipt_id` 及匹配的完整 binding。仅 epoch 可与旧回执不同，
  可报告已确认效果；不能伪造新回执或把撤权解释为撤销已发生的发送。
- 宿主负责原子幂等发送、发送瞬间再授权、真实 transport 回执/readback 与 UNKNOWN 对账。
  迟到结果必须重新查询，不得复用早前 ready。

## B08/宿主待接线需求

下列行号以 `c7b67c2b0` / B13 起点为定位提示；文件由各自 owner 修改，本包未改。

| 调用点/owner | 所需接线 |
| --- | --- |
| `__main__.py:44`，B08/宿主 | 向 `serve` 传认证后的 `download_context`，接入当前 authority；不得以 URL 签名代替主体认证 |
| `link_host.py:356`，B08/宿主 | 改用 `adopted_subtitles_guarded`，从受信上下文构造原件 export binding |
| `link_host.py:431`，B08/宿主 | 改用 `assemble_offline_guarded`，提供正文 source SHA/export binding 和逐资源 `asset_bindings` |
| `link_host.py:445` 及相邻发送点，B08/宿主 | 衍生物绑定输出 snapshot/digest、源身份及固定 destination/idempotency key，接入 `recovery_plan` 与规范回执库；所有发送（含字幕/原件）同样在 dispatch 前再授权 |
| `cache.py:SnapshotStore.gc`，cache owner | 后续增加受信 `revocation_query` 端口；查询外部当前撤权状态，支持撤权快照清理，不从旧目录恢复许可。查询失败/unknown 不解释为允许；GC 不替代释放边界的实时授权，也不删除规范发送回执 |

## 旧路径移除计划与回退

本轮保留 `download_response`、`read_adopted_snapshot`、`adopted_subtitles`、
`assemble_offline` 的基线签名/行为，以及 HTTP 不配置 context 的旧行为。旧路径没有新增
撤权 gate；受控入口测试的安全结论仅适用于显式受控调用。

B08 完成上述调用迁移后，由后续包盘点所有调用方并移除旧导出/下载入口、禁止 HTTP
缺 context 启动；同期验证真实 authority/receipt/GC 端口及跨边界 smoke，再运行既有
撤权、epoch、读取中撤权、整目录恢复、迟到零发送、UNKNOWN 仅 lookup 和回执校验负例。
在这些验收前不得声明全链路完成。回退本包代码只恢复旧接口，不能回退外部授权代次、
规范回执或已经发生的外部效果。
