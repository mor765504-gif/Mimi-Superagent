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

## 宿主持久端口（VN18-C0-023，2026-10-19）

`adapters.share_intake.release_authority` 实现冻结的宿主端口，公开签名如下：

```python
class ShareAuthorityState:
    def __init__(self, root: pathlib.Path, *, principal: str): ...
    def current_epoch(self) -> str: ...
    def rotate_epoch(self, *, reason: str) -> str: ...
    def revoke(self, snapshot_id: str, *, reason: str) -> None: ...
    def revocation(self, snapshot_id: str, material_ref: dict | None = None) -> bool | None: ...

class ShareReleaseAuthority:
    def __init__(self, state: ShareAuthorityState, *, store: SnapshotStore,
                 channels: Mapping[str, str], clock: Callable[[], float] = time.time): ...
    def authorize(self, binding: ReleaseBinding) -> bool: ...
    def binding_for(self, snapshot_id: str, *, operation: str,
                    content_sha256: str | None = None, destination: str | None = None,
                    idempotency_key: str | None = None) -> ReleaseBinding: ...

class ShareReceiptJournal:
    def __init__(self, root: pathlib.Path): ...
    def lookup(self, binding: ReleaseBinding) -> dict: ...
    def begin(self, binding: ReleaseBinding) -> None: ...
    def confirm(self, binding: ReleaseBinding, receipt_id: str, **transport) -> None: ...
    def mark_unknown(self, binding: ReleaseBinding, *, reason: str) -> None: ...

def make_download_context(store: SnapshotStore, authority: ShareReleaseAuthority) \
        -> Callable[[http.server.BaseHTTPRequestHandler], tuple[ReleaseBinding, ShareReleaseAuthority]]: ...
```

- 宿主把 `<share_root>/authority` 和 `<share_root>/receipts` 分别交给状态与回执端口。
  目录 0700、文件 0600；逐级 no-follow 目录描述符、进程间 flock、独占临时文件、
  文件 fsync、原子 replace/link 与目录 fsync。`cache._write` 缺少这些完整保障，未复用，
  `cache.py` 保持原样。读取既有状态、初始化标记、回执、快照 meta 和锁时，必须是
  当前有效 UID 所有的普通 0600 文件，否则拒绝，不自动接受 0644 或替换宽权限文件。
  初始化标记先持久化，状态缺失/损坏不得静默清空撤权。
- `current_epoch` 首次创建 UUID hex；`rotate_epoch` 保留已使用 epoch、产生新 UUID，
  revoke 幂等且跨 epoch 保留。`revocation` 读失败返回 `None`，不是 `False`。
  恢复完成必须调用 `rotate_epoch(reason='restore')`；不要把恢复目录当成新 store 启动。
- 旧 URL 格式不携带 epoch。签发记录存于 `authority/state.json`（schema version 2）
  的 `locator_epochs[snapshot_id][str(exp)] = epoch`，与 epoch/撤权共用锁及耐久写入；
  不写快照 meta，不改 `cache.py`。轮换保留尚不满足下述清理条件的旧记录，旧 URL 的记录 epoch 与当前 epoch
  不同，HTTP 回调拒绝。记录缺失/损坏同样拒绝，接收 URL 不自动补登记。
  本轮早期 version 1 时间屏障状态不自动升级或清空；构造端口时显式报错，需宿主受控
  迁移并保留 epoch 历史/撤权，不能删除状态重建。初始化标记继续用 version 1。
- 签发记录保留宽限固定为 `_LOCATOR_RETENTION_SECONDS = 24 * 60 * 60`（24 小时）。
  签发登记（含重复登记）、轮换和 revoke（含幂等重复调用）在同一 flock 内执行清理及
  原子状态写入：仅删除 `exp < now - 86400` 的记录，等于边界、宽限内已过期及未过期
  的记录保留；空的 snapshot 映射一并移除，不清理 epoch 历史、撤权或规范回执。
  `now` 在签发时取本次固定的 `authority.clock()`，轮换和 revoke 时取 `time.time()`；
  宿主应提供一致的可信时钟基准。只读查询及下载回调不触发清理。
  schema version 2 新增 `max_observed_time`，记录上述状态写入观察到的最大 Unix 秒数，
  以 `max(历史最大值, now)` 持久化；初始值为 0。既有 version 2 缺此字段时按 0 读取，
  下一次状态写入补存，不清空记录；显式非法值（非有限、负数、bool 或非数值）拒绝。
  当 `now < max_observed_time` 时不清理任何条目，最大值不回退；时钟恢复到最大值或更大
  后才允许再次清理。为防止清理后大幅回退重新签发同一 locator，缺失记录的
  `exp < max_observed_time - 86400` 同样抛 `PermissionError('locator_exp_already_used')`，
  不补登记。保留的记录仍禁止跨 epoch 同 sid/exp 重用。
  已清理旧 URL 在正常时钟下由签名期限检查先行拒绝；现有下载入口的过期状态码是
  **410**，不进入授权回调。回退后即使签名期限重新满足，缺少当前 epoch 登记仍为 403。
  同 sid 可登记新的 exp；能否下载仍须满足快照本身的有效期限及实时授权。
- `authorize` 每次实时核对主体/epoch、no-follow 快照元数据、24 小时及声明期限、
  `revocation(...) is False`、精确 JSON material 身份；download 摘要必须等于元数据摘要，
  export 摘要由调用方绑定输出。操作仅限四种 release；publish/deliver 还必须匹配
  `channels` 的固定 target 值（不是 channel 名称），并具有非空幂等键。没有缓存或默认允许。
- `binding_for` 只从可信元数据构造身份：`snapshot_material(meta)`、配置主体、当前 epoch；
  默认使用快照摘要，衍生导出由调用方传输出摘要。构造 binding 不是授权。
  `operation='download'` 还承担宿主签发/重签的持久登记：宿主先创建快照（或选择仍有效
  旧快照），用可信、固定的签发时刻配置 `authority.clock`，调用 `binding_for`，成功后
  用**同一时刻**及原 `signer.LINK_TTL` 调用 `signer.download_url`；两步跨秒或自定义 TTL
  的 URL 没有匹配记录会拒绝。其他 operation 不登记 URL。宿主需串行保护签发时刻；
  失败后不发送 URL，轮换交错后旧 binding 仍失效，重新在当前 epoch 签发。
  无新增公开方法、无签名格式变化。`exp` 只有秒精度，同 sid/exp 的签名必然相同；
  重签若碰到历史 epoch 已登记的 exp，抛 `PermissionError('locator_exp_already_used')`，
  不覆盖旧记录。宿主等待下一秒或选定新的可信签发时刻后再登记/签名，不把同一 URL
  称为新 URL。轮换后仍有效的旧快照可获新的 exp/当前 epoch 记录并下载，旧 URL 继续
  403；同微秒创建的新快照也可立即登记并下载。`authorize` 不比较任何轮换时间屏障，
  仅按上述四条主体/epoch、有效快照/撤权、material/digest、操作/目标语义判定。
- journal 文件名为去掉 `epoch` 的 `ReleaseBinding.to_dict()` canonical JSON 的 SHA-256。
  `lookup` 只在记录确实不存在时返回精确 absent；损坏/不可读抛异常。`begin` 原子
  absent→pending，重复必抛 `FileExistsError`。`confirm` 需非空 receipt_id，
  transport 字段不得覆盖规范身份/状态；`mark_unknown` 不降级已 confirmed 的事实。
  跨 epoch 的 confirmed 仍由 `recovery_plan` 返回 `report_confirmed`、零重发；unknown
  进入 `reconcile`，不得 inline 重试。
- HTTP 受控分支先按原规则检查路径、唯一 exp/sig 和签名，再仅在回调期间提供
  `handler.snapshot_id` 和整数 `handler.snapshot_exp`（均已验签）。`make_download_context`
  只读核对持久签发记录属于当前 epoch，再从元数据构造 download binding；不调用具有
  登记副作用的公开 `binding_for`，不从未验签查询串推导身份。受控响应仍独立校验签名/期限与实时许可；回调失败
  不回退旧路径。未配置 context 的兼容路径保持原样。签名本身不是许可。

宿主接线 ownership 不变：T1-Ingest 在 `__main__.py` 注入 state/authority/journal 和
`make_download_context(service.store, authority)`；在 `link_host.py` 接入受控 export、
逐资源 binding 与 `recovery_plan → begin → require_current → send → confirm`，不确定结果
调用 `mark_unknown`。fetch/adopt 的 `_InvocationAuthority` 不替代释放授权。GC 的
`service.store.gc(..., revocation_query=state.revocation)` 及对应 cache 签名由 T1-Ingest
同一提交接线；本包未改动上述三个宿主文件或 `cache.py`。本地内存 HTTP/持久端口测试
不证明真实宿主已接线、生产已部署或真实 transport 已发送。
