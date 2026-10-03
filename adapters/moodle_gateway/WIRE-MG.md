# WIRE-MG：离线施工交接

状态：票内 repo implementation / deploy fake 验证 PASS；生产未部署，等待 I0/C0 接线与真实验收。
施工基线：`a41cc18618b240a782301c71469e1e23a9cf9db7`，测试针对该基线加本 worktree 未提交改动。只读发现本地 `origin/main` 已到 `64a937a2`；本票涉及的 gateway、collector、Core server、school runtime 与 capability contracts 在两头间无差异。没有联网 fetch/rebase/commit/push。

## 缺口与实现

1. 现有 Core registry/contracts 已认识五工具，但 `core_runtime` 没传 factory；Core MCP `ALLOWED_TOOLS` / `_CANDIDATES` / `TOOL_SPECS` 也没发布它们。
2. `ports.service_from_config` 要求绝对的 `ASSISTHUB_MATERIAL_STAGING_DIR` / `MOODLE_GATEWAY_AUTH_STATE_REF`，Node 还需要 `MOODLE_GATEWAY_BASE_URL`。运行时配置须保留独立 `core.host_socket`；普通 socket 不能替代 owner-only socket。
3. Python service 请求与旧 Node CLI 参数/输出不相容，旧 CLI changes 固定 unavailable，原 packager 也固定 unavailable。新增 wire CLI 仅把现有 G1/G2/G3/G5 接到既有 service，不另造 capability 类型。
4. 选择 **学校 → Core MCP proxy → Core 内注入 gateway**。学校不运行独立 `adapters.moodle_gateway.mcp_server`，不获得会话文件。`core_mcp` 复用 Core 的 stdio serve/dispatcher，将 socket timeout 从默认 10 秒改成 125 秒；配置 include 限定五工具。
5. Core 注入不能用普通 `CorePort.read_cached` 回调自身工具，否则递归。StorePort 使用既有只读 reader / source-events，采用 Core 传入的同一个 Store 完成 ingest/adoption，没有第二个 writer。独立 gateway owner 仅用于五工具，旧任务/context 的 legacy owner 不变。
6. collector 每次 full-sync 返回后可选地被动导出当前页面：`bootstrapFromContext`，仅保留 version/origin/userid/sesskey/MoodleSession cookies，0600 原子替换。没有 newPage/goto/context close。失效时删除导出并通知现有 login_monitor。文件 I/O 异常不误报登录丢失。默认未设置导出变量时关闭。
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

两脚本均要求 root、审核后的 `SRC_REV` / `SRC_TGZ`、显式 `MOODLE_GATEWAY_BASE_URL=https://learning.monash.edu`。Core 阶段还要求宿主已有 Node >=20、production Core venv、第一阶段已生成的 Core-owned private auth；缺少任一项 preflight 失败。真实 query 默认 MGM3782，可由宿主 `MOODLE_VERIFY_QUERY` 配置；仅打印 status/count，不打印课程。

## I0/C0 接线需求

I0：在 `core/assisthub_core/tools/__init__.py` 的 ALLOWED_TOOLS / candidates 中发布五工具；在 Core `mcp_server.py` 添加对应 spec（可复用 `adapters.moodle_gateway.mcp_server.TOOLS` 的现有闭合 schema），同步 `core/tests/test_tool_allowlist.py` 审核基线。NAMED_TOOLS / registry 已有五工具，不需要新 migration 或契约变更。未接通时 Core deploy preflight 明确失败，不停服务。

C0 合并学校默认 profile 的增量 YAML（如既有 Core MCP entry 已覆盖这五个名字，可仅扩大其 include 并采用同一 125 秒 proxy，不创建重复工具来源）：

```yaml
mcp_servers:
  moodle-core:
    command: /opt/assisthub-school/venv/bin/python
    args: ["-B", "-m", "adapters.moodle_gateway.core_mcp"]
    timeout: 180
    env:
      PYTHONPATH: /opt/assisthub-lean/current/core:/opt/assisthub-lean/current
      PYTHONDONTWRITEBYTECODE: "1"
      ASSISTHUB_CORE_SOCKET: /run/assisthub-core/core.sock
    tools:
      include:
        - search_moodle
        - read_moodle
        - get_moodle_assignment_bundle
        - get_moodle_changes
        - export_moodle_materials
```

此 entry 不含 auth state / provider env / host socket。没有修改 WIRE-MM 拥有的配置样例。

## 未覆盖 / 已知限制

- 没有部署、真实 Monash 查询、真实 Core MCP tools/list、服务 uid/文件权限或生产 full-sync 验收；上面的现场检查由脚本执行，必须保留真实失败。
- ZIP publisher 不能启用：当前 sender MIME policy 不支持 ZIP；没有真实 Lark 外发或 delivery receipt。PDF/EPUB 的既有 DocumentPublisher 接口仍可用，但本票不更改 ZIP policy。
- 本地 ZIP 证明实际原始附件字节、hash/size/manifest；不把 incomplete coverage 变 complete。web_snapshot 暂不通过本票原件 adoption 持久化，Node 的本地 G3 package 保留原始网页，Core ZIP 的 derived/bundle 保留解析内容；不宣称重启后可重打所有原始网页。
- changes 使用现有 G5 receipt-backed source-event checkpoint；失败 surface 不推进。独立外链/文件的全量复核 fetchAsset port 尚未接完，保持显式 coverage gap，不宣称所有 surface 都已覆盖。
- bundle 查询的 cached 模式需要明确 object_ref；仅 query 时可使用 current。超时/大包仍使用有界同步路径，未注册新 background job worker。
- 本票不提供 session age 性能/内存/真实下载完整性数据，不增加依赖，不请求 capability/v1 变更。只做 code/fake verified 交接。
