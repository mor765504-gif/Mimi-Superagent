# WIRE-MG：离线施工交接

状态：WIRE-MG 原票离线实现 PASS；WIRE-I0 允许范围接线/fake 验证已完成，包级 __init__.py 写权限缺口仍阻塞 Core deploy preflight；生产未部署。详见末尾 WIRE-I0。
施工基线：`a41cc18618b240a782301c71469e1e23a9cf9db7`，测试针对该基线加本 worktree 未提交改动。只读发现本地 `origin/main` 已到 `64a937a2`；本票涉及的 gateway、collector、Core server、school runtime 与 capability contracts 在两头间无差异。没有联网 fetch/rebase/commit/push。

## 缺口与实现

1. 现有 Core registry/contracts 已认识五工具，但 `core_runtime` 没传 factory；Core MCP `ALLOWED_TOOLS` / `_CANDIDATES` / `TOOL_SPECS` 也没发布它们。
2. `ports.service_from_config` 要求绝对的 `ASSISTHUB_MATERIAL_STAGING_DIR` / `MOODLE_GATEWAY_AUTH_STATE_REF`，Node 还需要 `MOODLE_GATEWAY_BASE_URL`。运行时配置须保留独立 `core.host_socket`；普通 socket 不能替代 owner-only socket。
3. Python service 请求与旧 Node CLI 参数/输出不相容，旧 CLI changes 固定 unavailable，原 packager 也固定 unavailable。新增 wire CLI 仅把现有 G1/G2/G3/G5 接到既有 service，不另造 capability 类型。
4. 选择 **学校 → Core MCP proxy → Core 内注入 gateway**。学校不运行独立 `adapters.moodle_gateway.mcp_server`，不获得会话文件。`core_mcp` 复用 Core 的 stdio serve/dispatcher，将 socket timeout 从默认 10 秒改成 125 秒；配置 include 限定五工具。
5. Core 注入不能用普通 `CorePort.read_cached` 回调自身工具，否则递归。StorePort 使用既有只读 reader / source-events，采用 Core 传入的同一个 Store 完成 ingest/adoption，没有第二个 writer。独立 gateway owner 仅用于五工具，旧任务/context 的 legacy owner 不变。
6. collector 每次 full-sync 返回后可选地被动导出当前页面：`bootstrapFromContext`，仅保留 version/origin/userid/sesskey/MoodleSession cookies，0600 原子替换。没有 newPage/goto/context close。失效/未知/异常时删除导出；WIRE-I0 已移除所有 export→login_monitor 通知，登录提醒仅由 collector 原检测负责。默认未设置导出变量时关闭。
7. root timer 每 60 秒把容器用户拥有的 0600 原子文件转成 Core 用户拥有的 0600 原子文件；双方目录 0700。复制保留原始 mtime，不把旧导出伪装成新会话。20 分钟年龄上限、cookie expiry 和固定 userid 在 HTTP 之前校验。全程不打印会话。
8. 原件经既有 adoption 写入 private blobs，导出跨进程可恢复的本地 ZIP，包含 originals、derived/bundle.json、manifest.json；校验实际 SHA/size/预算，文件 0600，响应只有 opaque package_ref/SHA/size。现有 publisher 仅允许 PDF/EPUB，ZIP 保持 unavailable，返回 local_ready + delivery_unavailable，不宣称已发送。

## 改动文件（21，全在授权范围）

- `adapters/moodle_gateway/WIRE-MG.md`
- `adapters/moodle_gateway/core_mcp.py`
- `adapters/moodle_gateway/deployment.py`
- `adapters/moodle_gateway/packager.py`
- `adapters/moodle_gateway/runtime.py`
- `adapters/moodle_gateway/session_relay.py`
- `adapters/moodle_gateway/service.py`
- `adapters/moodle_gateway/tests/test_wire_runtime.py`
- `adapters/secretary_school/core_runtime.py`
- `attendance/moodle/collector.mjs`
- `attendance/moodle/gateway/cli.mjs`
- `attendance/moodle/gateway/transport.mjs`
- `attendance/moodle/gateway/session_export.mjs`
- `attendance/moodle/gateway/wire_cli.mjs`
- `attendance/moodle/gateway/tests/fake_wire_cli.mjs`
- `attendance/moodle/gateway/tests/wire_cli.test.mjs`
- `attendance/moodle/gateway/tests/wire_session.test.mjs`
- `core/assisthub_core/server.py`
- `deploy/gha/mimi-wire-moodle-core.sh`
- `deploy/gha/mimi-wire-moodle-session.sh`
- `deploy/gha/tests/test_mimi_wire_moodle.py`

`core_runtime.py` 只添加可选 factory。`server.py` 只添加独立的 Moodle owner 注入/dispatch，避免改变旧工具身份。未修改 Core store/contracts/registry/MCP/schema、capability_contracts、依赖锁、配置样例、Hermes plugins 或 multimodal。`vps/` 是历史副本，当前 Docker/脚本直接消费 attendance，没有本票同步要求。

## TDD 证据

所有 Python 命令在仓库根使用：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python
```

下列为实际执行的测试 runner 命令与输出尾部。首次 RED 发生在实现文件尚不存在时；后来身份、过期、跨边界和 changes 修正也各自先观察到失败。

```text
RED
node --test attendance/moodle/gateway/tests/wire_session.test.mjs
  tests 3 / pass 0 / fail 3 / skipped 0 (ERR_MODULE_NOT_FOUND session_export)
node --test attendance/moodle/gateway/tests/wire_cli.test.mjs
  tests 3 / pass 0 / fail 3 / skipped 0 (ERR_MODULE_NOT_FOUND wire_cli)
<上述 Python> -m unittest adapters.moodle_gateway.tests.test_wire_runtime
  Ran 5 tests in 0.001s
  FAILED (errors=5; missing runtime)
<上述 Python> -m unittest discover -s deploy/gha/tests -p test_mimi_wire_moodle.py
  Ran 7 tests in 0.016s
  FAILED (errors=8; subtest errors included; missing scripts/helpers)
```

追加 RED：auth age 的 session suite `4 tests / pass 3 / fail 1`；wire stale-session suite `4 / 3 / 1`；assignment read `5 / 4 / 1`；G5 changes `6 / 5 / 1`。Python 单测 `test_gateway_owner_is_separate_from_legacy_tool_context` 为 `Ran 1 / FAILED (errors=1; unexpected keyword)`，`test_core_mcp_bridge_uses_gateway_budget_without_loading_sessions` 为 `Ran 1 / FAILED (errors=1; missing module)`；实际 Node→Core 五工具交叉测试在补 synthetic updates fixture 前为 `Ran 1 / FAILED (failures=1; invalid_updates_batch)`，补 fixture 后 `Ran 1 / OK`。

```text
GREEN
node --test attendance/moodle/gateway/tests/*.test.mjs
  tests 529 / pass 529 / fail 0 / skipped 0 / todo 0
<上述 Python> -m unittest discover -s adapters/moodle_gateway/tests
  Ran 197 tests in 2.388s
  OK
<上述 Python> -m unittest discover -s deploy/gha/tests -p test_mimi_wire_moodle.py
  Ran 7 tests in 0.882s
  OK
<上述 Python> -m unittest core.tests.test_moodle_gateway adapters.secretary_school.tests.test_runtime_cleanup adapters.secretary_school.tests.test_discovery_environment
  Ran 17 tests in 0.575s
  OK
<上述 Python> -m unittest core.tests.test_registry
  Ran 15 tests in 0.024s
  OK
bash -n deploy/gha/mimi-wire-moodle-*.sh
  exit 0

git diff --check
  exit 0
```

Node 测试临时只读复用了本机已有的 `parse5 8.0.1` / node_modules，没有安装或下载依赖；依赖软链接与测试日志已删除，未纳入交付。复跑 Node suite 需准备 package.json 中已有的离线依赖。

有一次真实 AF_UNIX bind 尝试返回 `PermissionError: [Errno 1] Operation not permitted`。最终接线测试明确注入 fake listeners，实际执行 CoreServer construction / handler / StorePort / Node JSONL / adoption / cache / ZIP readback，不 skip；不把这项称为真实 socket 验收。部署测试运行实际 Bash 控制流，容器/systemd/socket 均 fake，helper 另用 synthetic filesystem / state 验证。

## 接口

```text
runtime_factory(config, *, environ=None, node=None)
  -> build(store, *, owner_ref, scope) -> MoodleGatewayService
CoreServer(..., moodle_gateway_factory=None, moodle_gateway_owner_ref=None)
StorePort.read_cached(tool, params, *, owner_ref, account_ref, site_ref) -> dict|None
StorePort.resolve_bundle(bundle_ref, owner_ref) -> dict|None
StorePort.adopt_original(staging_ref, *, media_type, sha256, size) -> dict
OriginalPackager(material_reader, *, max_file_bytes=104857600, max_bundle_bytes=536870912)
OriginalPackager.build(bundle, staging_dir) -> {package_ref, sha256, bytes, manifest}
refreshGatewaySession({context,page,baseUrl,outRef,loginMonitor}) -> Promise<status>
handleWireRequest(input, host={}) -> Promise<GatewayResult>
relay_session(source,target,*,source_uid,target_uid,target_gid,base_url,max_age_s=1200,now=time.time) -> status
verify_core(config, *, query) -> None  (仅输出 status=ok count=N)
```

五个 service 接口保留：`search_moodle(query,scope=None,freshness='cached')`、`read_moodle(object_ref,freshness='cached')`、`get_moodle_assignment_bundle(object_ref=None,query=None,include_personal=False,freshness='cached')`、`get_moodle_changes(scope=None,freshness='cached')`、`export_moodle_materials(bundle_ref,format='original_package')`；均保留原有拒绝 extra 参数的行为。

## 分阶段部署与回滚（C0 执行，未经生产实测的估计）

1. `mimi-wire-moodle-session.sh`：backup → candidate attendance release/image/import/compose 检查 → 私有挂载与 exporter → 一次 collector recreate → timer relay → 必须观察本次 switch 后新 full sync 与新导出。保持 browser transport，保留 extractor/其他现行文件，不迁移 DB。中断估计 30–90 秒，加 full-sync 等待最多约 20 分钟。失败恢复旧 release/image、relay 文件和 timer 原始状态。容器重建是否保留实际交互登录需现场观察；不尝试 headless/Okta 自动续期。
2. `mimi-wire-moodle-core.sh`：新 Core release 包含 attendance gateway；复用容器已有 Node dependencies，不 npm install。service-user Python/Node imports、private auth/config、MCP allowlist/spec、schema=18 必须在 stop 前通过。freeze 后做 SQLite backup，再切 runtime/drop-in/current 并重启 active reverse dependents。Core 中断估计 10–60 秒加 startup；只读验证另可能占约 125 秒。失败恢复旧 release/runtime/drop-in 并重启；schema 始终 18，不用旧 snapshot 抹掉新 receipt，snapshot 保留供恢复。

两脚本均要求 root、审核后的 `SRC_REV` / `SRC_TGZ`、显式 `MOODLE_GATEWAY_BASE_URL=https://learning.example.edu`。Core 阶段还要求宿主已有 Node >=20、production Core venv、第一阶段已生成的 Core-owned private auth；缺少任一项 preflight 失败。真实 query 默认 MGM3782，可由宿主 `MOODLE_VERIFY_QUERY` 配置；仅打印 status/count，不打印课程。

## I0/C0 接线需求

I0 状态（WIRE-I0b 更新）：mcp_server 的候选/spec/动态宿主可见性、Core registry capability flag、冻结测试与学校配置/入口已接。Core-only 模块不导入 adapters，闭合 schema 与 gateway 由冻结测试核对一致。C0 已授权并补齐包级 `core/assisthub_core/tools/__init__.py` 的 ALLOWED_TOOLS / candidates / EXPOSED_TOOLS；既有 `preflight_config` 的包级检查已通过 synthetic 验证。NAMED_TOOLS 已有五工具，不需要 migration 或契约变更。生产 preflight/部署仍未执行。

C0 2026-10-04 生产回读更正（本 worker 未联网复测）：读博秘秘是独立的
`assisthub-school.service`，User/group 为 `assisthub-school`（uid 992），
`HERMES_HOME=/var/lib/assisthub-school/.hermes/profiles/school`。该用户不属于
assisthub-core 组，不能访问 `/run/assisthub-core/core.sock`；只经签名 broker
`/run/assisthub-school-broker/school-broker.sock` 到 Core。本轮不增加学校
`moodle-core` entry；后续 Moodle 接入必须另票实现 broker forwarding。主秘秘已
经无 include filter 的 Core MCP 获得五工具，按 C0 回读无需修改。旧默认 profile
直连建议与上面的旧学校接线描述不再作为部署指令。配置样例不在本票写范围。

## 未覆盖 / 已知限制

- 没有部署、真实 University 查询、真实 Core MCP tools/list、服务 uid/文件权限或生产 full-sync 验收；上面的现场检查由脚本执行，必须保留真实失败。
- ZIP publisher 不能启用：当前 sender MIME policy 不支持 ZIP；没有真实 Lark 外发或 delivery receipt。PDF/EPUB 的既有 DocumentPublisher 接口仍可用，但本票不更改 ZIP policy。
- 本地 ZIP 证明实际原始附件字节、hash/size/manifest；不把 incomplete coverage 变 complete。web_snapshot 暂不通过本票原件 adoption 持久化，Node 的本地 G3 package 保留原始网页，Core ZIP 的 derived/bundle 保留解析内容；不宣称重启后可重打所有原始网页。
- changes 使用现有 G5 receipt-backed source-event checkpoint；失败 surface 不推进。独立外链/文件的全量复核 fetchAsset port 尚未接完，保持显式 coverage gap，不宣称所有 surface 都已覆盖。
- bundle 查询的 cached 模式需要明确 object_ref；仅 query 时可使用 current。超时/大包仍使用有界同步路径，未注册新 background job worker。
- 本票不提供 session age 性能/内存/真实下载完整性数据，不增加依赖，不请求 capability/v1 变更。只做 code/fake verified 交接。

## WIRE-I0 deployment order

I0 source baseline: `fcd7904f` (#186/#187/#188); local synthetic/fake verification
only. No commit, network, provider call or deployment by the worker. Core MCP
now discovers `data.capabilities.moodle_gateway` via Core's existing P0
`get_system_overview`. An injected gateway sets it true; absent/unreachable/old
hosts hide all five tools in both tools/list and tools/call. The reviewed schemas
match the existing gateway; export stays P1 and the existing publisher/destination
binding is unchanged. Legacy calls do not perform optional discovery.

C0 deploys in this order (estimates, not measured downtime):

| Step | Script | Estimated outage / wait |
|---|---|---|
| 1 session | `mimi-wire-moodle-session.sh` | collector recreate 30–90 seconds; new full sync/export may take up to 20 minutes |
| 2 core | `mimi-wire-moodle-core.sh` | Core/reverse dependents 10–60 seconds plus startup; query check up to 125 seconds |
| 3 multimodal | `mimi-wire-multimodal.sh` | only `assisthub-school.service`, 5–30 seconds |
| 4 school-mcp | `mimi-wire-school-mcp.sh` | only the same isolated school unit, another 5–30 seconds |

Multimodal atomically installs its entry and matching `mcp-multimodal` toolset
on the existing feishu/cli surfaces so the real allowlist regression gate can
pass first. School-mcp then idempotently reconciles `mcp-multimodal` only when
the entry exists and is enabled. No dormant toolset is pre-staged. The real
feishu/cli baseline is exactly RESEARCH_TOOLSETS: `mcp-secretary-school, web,
mcp-scholar-raw, mcp-research-export, delegation`; an optional `mcp-multimodal`
is also accepted. School-mcp never creates/enables the multimodal entry and
removes an obsolete moodle-core entry without executing it. Other unexpected
toolsets (including mcp-moodle-core) fail closed; their cleanup is an I0 decision.

Both school scripts resolve User and HERMES_HOME from
`systemctl show assisthub-school.service -p User -p Environment` before any
mutation. Missing, empty or ambiguous values abort without backups/staging.
Existing WIRE_SCHOOL_*/WIRE_MM_* overrides are for synthetic tests only. Restart,
active check and rollback restart target only `assisthub-school.service`; they
never call systemctl for the main secretary gateway. Provider env/host projection
use root:assisthub-school 0640, their directory root:assisthub-school 0750, and
blob/state root assisthub-school:assisthub-school 0700. Multimodal runs tools/list
and host self-check under the school user, and verifies `hermes` cannot read
bailian.env both before and after restart. The unit/group/socket facts here are
C0 readback, not a live observation by this worker.

School-mcp takes `SRC_REV`/`SRC_TGZ`, stages public deploy/adapters/core code
with umask 022, imports as the resolved school user before mutation, backs up
the original config/plugin, atomically patches config preserving owner/mode/
copyable ACL/xattrs, refuses an intervening rewrite, and installs only the
reviewed school_ingress code (authenticated media registration and
`mcp__multimodal__*` allowance). It compares strict nonempty before/after
preflight receipts and verifies toolsets under the school uid before and after
restart. It launches no Moodle/Core MCP proxy. New failures, vanished checks,
unresolved allowlist/plugin mount or failed restart/verification restore
config/plugin and restart only the school unit if needed. `mimi_capabilities`
is unchanged. Linux ACL/systemd/archive staging and real school consumer
behavior still require C0 acceptance. The existing plugin also allows the old
Moodle prefix; without an MCP entry it exposes no Moodle tool. Removing that
legacy prefix or updating preflight/config samples is outside WIRE-TGT scope.

Session export no longer observes false login state under any outcome. An
unauthenticated/indeterminate/error export returns its status and deletes the
stale file (best effort on filesystem errors); reminders belong exclusively to
the collector's existing login detector.

Native school attachments are registered in the authenticated
`pre_gateway_dispatch` hook, using only this event's downloaded `media_urls`.
Images/screenshots, audio and video go to the production MaterialRegistry with
image/audio/video categories, capability/v1 refs and host-derived opaque IDs.
No provider env is read by the ingress loader. Symlinks/FIFOs, oversized uploads,
wrong identity and projection mismatches are denied. The hook clears native media
paths after registration; pre_llm_call presents only MaterialRef dictionaries.
Only `mcp__multimodal__` and `mcp__moodle-core__` are added to the tool gate, both
requiring the exact current authenticated event. Existing research/learning
policy remains. Limit: 16 attachments per event, 100 MiB per media file; formats
outside the explicit extension mapping do not enter multimodal registration.

WIRE-I0b resolves the package-level scope blocker with C0's narrow path grant:
ALLOWED_TOOLS/_CANDIDATES/EXPOSED_TOOLS now include the five reviewed Moodle
tools exactly once. The package has 40 candidates after filtering; MCP lists 40
only when host discovery reports `moodle_gateway is True`, otherwise the legacy
35. Unconfigured/old/unreachable hosts continue rejecting all five calls.
`adapters.moodle_gateway.deployment.preflight_config` now accepts the synthetic
candidate. The unchanged `mimi-expansion-core.sh` still verifies a host without
a gateway; do not use its legacy absence assertion to deploy an enabled gateway.
`mimi-wire-moodle-core.sh` checks both configured/unconfigured candidate lists
before FREEZE, then checks all five (including P1 export) on the real Core list
after restart, before the existing session read. Missing tools fail closed;
post-switch list failures restore the old release/runtime. No export is invoked.

Canonical multimodal record_once → Core UsageSink / Core task linkage is not
implemented. Durable multimodal job/usage state remains local, as in WIRE-MM.
No capability/v1 change or dependency/lock change is requested. Real provider,
University login/download, Core UNIX sockets, Lark attachment consumption and external
ZIP delivery remain unverified; ZIP publisher still reports delivery_unavailable.


### WIRE-I0 offline TDD receipts

All Python commands below run at repository root with
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python`
(referred to as `<PY>`). Logs describe the fixed `fcd7904f` baseline plus this
allowed working diff. No skipped/zero-test suite is counted as GREEN.

```text
Items 1/2/5 (Core visibility, exact preflight/toolsets and sample):
RED <PY> -m unittest core.tests.test_wire_i0.VisibilityTests core.tests.test_wire_i0.OptionalPreflightTests
    Ran 5 tests; FAILED (failures=2, errors=2)
RED <PY> -m unittest core.tests.test_wire_i0.OptionalPreflightTests.test_pre_staged_multimodal_toolset_enables_existing_wire_script
    Ran 1 test; FAILED (failures=1)
RED <PY> -m unittest core.tests.test_wire_i0.VisibilityTests.test_list_discovers_host_once_and_legacy_call_does_not_discover
    Ran 1 test; FAILED (failures=1)
GREEN <PY> -m unittest core.tests.test_wire_i0
    Ran 7 tests; OK

Item 3 (host registration/authenticated prefix gate):
RED <PY> -m unittest discover -s deploy/hermes/plugins/school_ingress/tests
    Ran 3 tests; FAILED (failures=1, errors=1)
Replay RED, same command after recovery tests:
    Ran 6 tests; FAILED (failures=1)
GREEN same command:
    Ran 6 tests; OK

Item 4 (export never drives loginMonitor, stale deletion):
RED node --test --test-reporter=tap attendance/moodle/gateway/tests/wire_session.test.mjs
    tests 5 / pass 3 / fail 2 / skipped 0
GREEN same command:
    tests 5 / pass 5 / fail 0 / skipped 0

Items 6/7 (actual deployment shell/helper, recovery and documented order):
RED <PY> -m unittest discover -s deploy/gha/tests -p test_mimi_wire_school_mcp.py
    Ran 9 tests; FAILED (failures=3, errors=1)
Order/documentation RED, same command after additional tests:
    Ran 11 tests; FAILED (failures=1)
Metadata RED, same command after adding native xattr readback:
    Ran 13 tests; FAILED (errors=1; copied file lost synthetic xattr)
GREEN same command:
    Ran 13 tests; OK
```

Regression observations (full suites retain real baseline failures):

```text
<PY> -m unittest core.tests.test_wire_i0 core.tests.test_tool_allowlist core.tests.test_mcp_server.HandleMessageTest core.tests.test_mcp_server.SubprocessRoundTripFixtureTest core.tests.test_registry core.tests.test_expansion_integration adapters.secretary_school.tests.test_preflight
    Ran 73 tests; OK
<PY> -m unittest discover -s adapters/multimodal/tests -t .
    Ran 177 tests; OK
<PY> -m unittest discover -s deploy/hermes/plugins/mimi_capabilities/tests
    Ran 24 tests; OK
<PY> -m unittest discover -s core/tests -t .
    BEFORE Ran 694; FAILED (failures=1, errors=49)
    AFTER  Ran 701; FAILED (failures=1, errors=49)
    exact ERROR/FAIL test-name set: added=[], removed=[]
cd attendance/moodle && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=../..:../../core node --test gateway/tests/
    BEFORE tests 529 / pass 524 / fail 5 / skipped 0
cd attendance/moodle && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=../..:../../core node --test --test-reporter=tap gateway/tests/
    AFTER tests 530 / pass 525 / fail 5 / skipped 0
    exact failed-test-name set: added=[], removed=[]
bash -n deploy/gha/mimi-wire-school-mcp.sh
    exit 0
git diff --check
    exit 0
```

Core's local baseline is larger than the approximate socket-only count in the
ticket: socket bind denial and missing pypdf cause the recorded unchanged set.
Node's five baseline failures are the existing subprocess MaterialRef mapping
checks; the requested temporary offline node_modules link was removed afterwards.
No final full-suite result is labeled GREEN. At this pre-WIRE-I0b snapshot the
package-level preflight_config export check was BLOCKED: all five Moodle names
were absent from tools.EXPOSED_TOOLS. The current WIRE-I0b receipt below supersedes
that blocker, without changing these earlier baseline/test receipts.

Added/changed interfaces:

```python
CoreDispatcher.moodle_gateway_enabled() -> bool
visible_tools(dispatcher) -> tuple
school_toolsets(servers, *, staged_multimodal=False) -> list
school_mcp_allowlist(config) -> bool
load_ingress_registry(host_file, *, owner, chat) -> MaterialRegistry
```

Existing hook signatures remain `pre_gateway_dispatch(event=None, **kwargs)`,
`pre_llm_call(user_message=None, **kwargs)` and
`pre_tool_call(tool_name='', args=None, **kwargs)`. Session export retains
`refreshGatewaySession({context,page,baseUrl,outRef,loginMonitor})` for caller
compatibility, with no calls to loginMonitor. No new capability contract type.

### WIRE-I0b current status / offline receipt (2026-10-04)

Preserved the incoming uncommitted WIRE-I0 baseline. Only these nine authorized
paths changed in WIRE-I0b (WIRE-MG edits are status updates):

- `core/assisthub_core/tools/__init__.py`
- `core/tests/test_wire_i0.py`
- `core/tests/test_tool_allowlist.py`
- `core/tests/test_expansion_integration.py`
- `core/tests/test_tool_system_overview.py` (all-available frozen fixture)
- `deploy/gha/mimi-wire-moodle-core.sh`
- `deploy/gha/tests/test_mimi_wire_moodle.py`
- `deploy/gha/tests/test_mimi_wire_moodle_tools.py`
- `adapters/moodle_gateway/WIRE-MG.md`

`<PY>` is the repository-root command prefix already defined above. Actual
RED/GREEN output tails, with no skips or missing fixtures counted as success:

```text
<PY> -m unittest core.tests.test_wire_i0 core.tests.test_tool_allowlist core.tests.test_expansion_integration
RED   Ran 24 tests in 0.386s
      FAILED (failures=4, errors=1)
GREEN Ran 24 tests in 0.373s
      OK

<PY> -m unittest discover -s deploy/gha/tests
RED   Ran 79 tests in 65.178s
      FAILED (failures=4, errors=1)
GREEN Ran 79 tests in 62.648s
      OK
      PASS school-mcp verify

<PY> -m unittest core.tests.test_tool_system_overview
RED   Ran 7 tests in 0.001s
      FAILED (failures=1)
GREEN Ran 7 tests in 0.000s
      OK

<PY> -m unittest discover -s core/tests -t .
BEFORE Ran 701 tests in 21.494s
       FAILED (failures=1, errors=49)
FINAL  Ran 704 tests in 21.569s
       FAILED (failures=1, errors=49)
Exact FAIL/ERROR test-name comparison: before=50, after=50, added=[], removed=[]

for script in deploy/gha/*.sh; do bash -n "$script" || exit; done
  exit 0
git diff --check
  exit 0
```

The first post-implementation full suite found one additional failure in the
old system-overview all-available fixture (704 tests, 2 failures/49 errors).
After separately reproducing RED, the explicit frozen fixture gained the five
reviewed names; its existing assertions remain unchanged. The final failure set
exactly matches the incoming local socket/missing-pypdf baseline; the full suite
is not GREEN.

Interface signatures are unchanged: `allowed(names) -> tuple`,
`visible_tools(dispatcher) -> tuple`, `CoreDispatcher.moodle_gateway_enabled()
-> bool`, and `handle_message(msg, dispatcher) -> dict | None`. No new tool
signature or capability/v1 type; export remains P1. The deployment script adds
the embedded `moodle-tools-preflight` and `moodle-tools-verify` assertion blocks.
Tests execute these actual blocks with synthetic clients and execute actual
Bash mutation/rollback flow with fake services. The unchanged expansion gate's
actual verification block is also exercised against a synthetic unconfigured
Core and SQLite schema=18. No network/provider/session/private data access.

Handoff: no additional I0 wiring, contract or dependency change requested for
this ticket. The package-level deployment blocker is cleared; this scope is an
offline-verified deployment candidate for C0 review. Overall production
deploy-ready is not established: C0 still needs a frozen integrated RC/archive,
AUTH-6, host/service-user preflight and real Core socket/tools-list/readback,
session-stage health and authorized University canary. No commit, push or deploy was
performed by this worker. Existing multimodal canonical UsageSink/task linkage,
live provider/attachment consumption and ZIP delivery limitations above remain;
ZIP still reports delivery_unavailable. Roll back this ticket's scoped diff to
the incoming WIRE-I0 baseline; production rollback remains the script's old
release/runtime/drop-in restoration without restoring an older DB.

### CARDS-I0 current status / offline receipt (2026-10-04)

Baseline `5eec2ec2` includes #194/#195. CARDS-I0 only changes
`runtime.py`, injection-related `ports.py`, `tests/test_runtime_publisher.py`,
`deploy/gha/mimi-wire-moodle-publisher.sh`, its
`deploy/gha/tests/test_mimi_wire_moodle_publisher.py`, and this status section.
No commit, push, network, deployment, credential/session inspection or real send
was performed. All data/service/process fixtures are synthetic.

Core runtime now constructs `MoodleLarkFiles` + `DocumentPublisher` when all
three FEISHU variables are nonempty and FEISHU_DOMAIN is exactly `lark`.
Absent/blank credentials leave `UnavailablePublisher`; other nonblank domains
fail closed. Only `moodle_gateway.delivery_binding.chat_ref` chooses the
recipient. The existing private journal/readback semantics remain; credentials
stay in memory, never in journal/package/Node env/tool response. Digest-only
package reads reject tampering, symlinks, foreign/readable files and >5 MiB
(the existing Lark transport ceiling). Packages above that ceiling do not send.

The new script always publishes a reviewed public archive as
`$SRC_REV-wire-moodle-publisher`. A new Core release is required: local Git
inspection of the supplied production revision `3529b0a85411` finds
`DocumentPublisher` but no `MoodleLarkFiles`, and #195 is not its ancestor;
that revision also predates this injection. This is source evidence combined
with C0's supplied production pointer, not a fresh host observation.

The script resolves Core User and active reverse service dependents, checks
credential names only, preserves runtime JSON and credentials unchanged,
backs up config/drop-in/release pointer and SQLite schema 18, stages public
code + existing collector node_modules, and assembles the real publisher as
the service user using synthetic credentials before downtime. It installs
only `[Service]` + `EnvironmentFile=/etc/assisthub-core/lark.env` in
`70-moodle-publisher.conf`; it does not change credentials/groups/permissions
or school/broker isolation. Verification checks Core active, identical full
before/after tools/list (including all six Moodle tools), and the actual
MainPID environment with `publisher_status`, printing only
`publisher=configured`. Discovery calls only the existing P0 overview;
verification never invokes a Moodle read/export, upload, token request or send.
Configuration status establishes assembly/environment, not provider auth or
successful file delivery.

Automatic failure rollback restores the previous release/drop-in, reloads and
restarts the same active dependency set, without restoring an older DB or
losing new receipts. Explicit `bash .../mimi-wire-moodle-publisher.sh rollback`
removes the drop-in, daemon-reloads and restarts that set; it retains the public
release and all journals/receipts. Neither path changes runtime JSON.

`<PY>` below is exactly the repository-root prefix
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python`.
Actual RED/GREEN tails (no skips or zero-test success):

```text
<PY> -m unittest adapters.moodle_gateway.tests.test_runtime_publisher
RED   Ran 7 tests in 0.128s
      FAILED (failures=10, errors=12)
GREEN Ran 7 tests in 0.125s
      OK

<PY> -m unittest deploy.gha.tests.test_mimi_wire_moodle_publisher
RED   Ran 8 tests in 0.002s
      FAILED (errors=9)
      FileNotFoundError: new target script not implemented yet (not a fixture)
GREEN Ran 8 tests in 4.332s
      OK

<PY> -m unittest adapters.moodle_gateway.tests.test_runtime_publisher deploy.gha.tests.test_mimi_wire_moodle_publisher
FINAL Ran 15 tests in 4.416s
      OK

<PY> -m unittest discover -s adapters/moodle_gateway/tests -t .
      Ran 228 tests in 1.614s
      FAILED (failures=1, errors=2)
```

The wider suite is NOT GREEN. Executing HEAD's original ports/runtime in
memory (no copied checkout) with existing tests runs 221 tests in 1.458s,
`FAILED (failures=1, errors=2)`, with exactly the same failure/error names:
Node synthetic E2E lacks installed `parse5`; the old Core runtime fixture
lacks #194's `moodle_gateway_owner_ref`, followed by its duplicate Store-close
cleanup error. No new failure names. No dependencies were installed or locks
changed. Focused regression receipts and syntax/scope checks accompany the
worker report.

Interfaces:
`runtime_factory(config, *, environ=None, node=None)` retains its signature;
`publisher_status(*, environ=None) -> str` returns configured/unavailable
(or rejects a non-Lark domain);
`read_original_package(staging_dir, package_ref) -> dict` is the host-only
verified byte reader;
`MoodleLarkFiles.from_environment(*, chat, state_dir, environ, transport=None)`
is the in-memory constructor. No capability/v1 type, Core interface, dependency
or migration change requested. I0 must include this package and #195 in its
reviewed archive; C0 owns deployment, real service-user/socket/process readback
and any separately authorized provider/file-delivery canary. No production
or real delivery acceptance is claimed.

```text
<PY> -m unittest adapters.moodle_gateway.tests.test_ports adapters.moodle_gateway.tests.test_publisher_cards adapters.moodle_gateway.tests.test_runtime_publisher deploy.gha.tests.test_mimi_wire_moodle_publisher
      Ran 36 tests in 4.707s
      OK
bash -n deploy/gha/mimi-wire-moodle-publisher.sh
      exit 0
git diff --check
      exit 0
```

### CARDS-I0b current status / offline receipt (2026-10-04)

PASS for this ticket's offline acceptance. Preserved all incoming uncommitted
CARDS-I0 work. This section supersedes the preceding CARDS-I0 statements that
deployment/rollback leave runtime JSON unchanged. C0 supplied the production
identity comparison; this worker did not read production env/session files.

Only these three allowed paths changed in CARDS-I0b:

- `deploy/gha/mimi-wire-moodle-publisher.sh`
- `deploy/gha/tests/test_mimi_wire_moodle_publisher.py`
- this status section of `adapters/moodle_gateway/WIRE-MG.md`

Before backups, candidate writes or service stops, root-side embedded Python
reads only the named chat values: `p34.env`'s `DEFAULT_CHAT_ID` must be nonempty,
unique and equal to `lark.env`'s `ASSISTHUB_LARK_STATUS_CHAT_ID`. Missing, blank,
duplicate or mismatching values abort without mutations. No env sourcing;
IDs never enter shell variables/argv or output. Credential-name checks remain.
The drop-in retains `EnvironmentFile=/etc/assisthub-core/lark.env` (the main
app); school/broker permissions and env files are unchanged.

After freeze and backup, the script rechecks the chat equality and changes only
the value of `moodle_gateway.delivery_binding.chat_ref` to `DEFAULT_CHAT_ID`.
Other JSON field values, including both owner and school-chat bindings, remain
unchanged; JSON whitespace is reserialized. A temporary file in the runtime
directory preserves UID/GID/mode, fsyncs content, atomically replaces runtime
and fsyncs the directory. Readback compares the full config against the backup
with only this field changed. No tool invocation sends or uploads anything.

Automatic failure rollback atomically restores the exact backup bytes and
UID/GID/mode, then restores release/drop-in and restarts the same dependents.
It can restore even if the current JSON has become malformed. DB/journals are
not restored. Explicit rollback now requires the selected deployment backup:
`bash deploy/gha/mimi-wire-moodle-publisher.sh rollback <deployment-backup-dir>`.
It validates the backup before any mutation, saves the incoming runtime/drop-in,
restores runtime and removes the publisher drop-in; it retains the current
public release. Failure during explicit rollback restores its incoming state.

Actual TDD evidence (`<PY>` is the exact repository-root prefix defined above):

```text
<PY> -m unittest adapters.moodle_gateway.tests.test_runtime_publisher deploy.gha.tests.test_mimi_wire_moodle_publisher adapters.moodle_gateway.tests.test_ports adapters.moodle_gateway.tests.test_publisher_cards
RED   Ran 41 tests in 8.705s
      FAILED (failures=13)
GREEN Ran 41 tests in 7.156s
      OK

<PY> -m unittest deploy.gha.tests.test_mimi_wire_moodle_publisher.PublisherDeploy.test_corrupted_runtime_after_switch_can_still_be_restored deploy.gha.tests.test_mimi_wire_moodle_publisher.PublisherDeploy.test_atomic_replace_failure_keeps_original_and_restores_service
RED   Ran 2 tests in 1.153s
      FAILED (failures=1)
      Corrupt current JSON prevented backup restoration; replacement-failure
      recovery already passed. Fixed restoration to validate the backup only.

<PY> -m unittest adapters.moodle_gateway.tests.test_runtime_publisher deploy.gha.tests.test_mimi_wire_moodle_publisher adapters.moodle_gateway.tests.test_ports adapters.moodle_gateway.tests.test_publisher_cards
FINAL Ran 43 tests in 8.427s
      OK
bash -n deploy/gha/mimi-wire-moodle-publisher.sh
      exit 0
git diff --check
      exit 0
```

All 43 tests ran without skips. They exercise actual Bash/embedded Python with
synthetic host/services, exact backup/rollback bytes, preserved file metadata,
mismatch/no-write/redacted diagnostics, restart/tools/active/drift failures,
malformed current JSON, failed atomic replacement and temporary-file cleanup.
An initial fault-injection harness attempt had a Bash pattern syntax error;
it was corrected before recording the second genuine product RED above.

Interface added inside Bash: `delivery_binding <check|patch|verify|check_restore|restore> [backup-runtime-path]`.
No public Python interface, capability/v1 contract, dependency or migration
change. I0/C0 must include this updated script in the reviewed archive and pass
the chosen deployment backup directory for explicit rollback. No other wiring
or contract change requested. No commit/push/network/deploy/real send performed.
Real root/service UID ownership, systemd/socket/process readback and successful
main-app file delivery remain C0's production acceptance; no live PASS claimed.
The preceding wider-suite/Node dependency limitations remain uncovered here.
