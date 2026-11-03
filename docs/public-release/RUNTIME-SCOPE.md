# 公开导出运行时范围复核

仅只读调查；未修改产品源码。文件级精确候选清单见同目录 `runtime-allowlist.json`（内部审计文件，含实际 release 路径，不应原样公开）。当前树没有 `backend/api/` 根目录；所问 API 位于 `backend/vps/opt-assisthub/app/`。

原 exporter 的 `ROOTS`（`backend/deploy/org_sync/export.py:32`）没有 `evals` 或 `vps`，且 `EXCLUDES:43` 明确排除 `vps/**`。因此下列缺口不是内容扫描产生的偶然结果，而是范围规则必然删除。

| 保留内容 | 被排除实现 | 证据与影响 |
| --- | --- | --- |
| `backend/adapters/mapping/whatsapp.py`、`adapters/spool-node/spool.mjs` | `vps/opt-assisthub/collector/` 全部6文件 | mapping 文件头明确描述输入来自 collector 的 `storeMessage()`；自身只有 row→envelope 转换。collector `:7` 使用 Baileys，`:174` connect，`:176` 读取登录状态，`:188` 接收 `messages.upsert`，`:140`起可选写 spool。排除后失去真实 WhatsApp 接收入口；不能称仍保留采集功能。6文件没有任何非vps同blob副本。 |
| `backend/deploy/systemd/assisthub-api.service` | `vps/opt-assisthub/app/assisthub_api.py`、`ai_transport.py` | service `:13` 指向 app/assisthub_api.py。该 API 提供 `/health`、`/openapi.json`、`/v1/secretary/brief` 和测试事件入口。两文件均无非vps同blob副本。`backend/bridge/ai_transport.py` 是不同 transport 实现，不包含这些 HTTP routes，不能充当完整 API 替代。 |
| `backend/attendance/api/attendance_api.py` | vps intelligence-production 的 release runtime | attendance `:16`读取 ASSISTHUB_API_RELEASE，`:24` import api_with_shadow，`:92` 调用 base.make_handler(api)。全树 api_with_shadow.py 只有vps的8个release版本。原规则会留下必然失去底层实现的 wrapper。 |
| `backend/adapters/browser_runtime/` 与 enterprise_finance 功能 | `backend/evals/` 14文件 | 10个Python代码/测试、2份README、2份JSON清单/fixture被ROOTS忽略。browser harness README明确限制 acceptance scope；finance evaluator是独立离线评估及真实解析器边界评分。删除这些不直接证明runtime功能缺失，但失去公开可复核的验收能力，不能继续引用其验证结论。 |

VPS 共596 blobs，只有95个在非vps存在同blob；同blob主要是数据库迁移、部分systemd、Moodle两个辅助文件和release内重复代码。不能将全部VPS视为冗余部署快照。Moodle存在保留的 attendance/moodle 实现，因此不能仅凭不同blob断言缺失；该子链需针对接口验证。RA迁移存在非vps同blob，RA抓取/导入/存储代码则在多个vps release或ra-registry-import目录中，数据库migration不能替代它们。

## 精确运行时候选清单与基线不一致

`runtime-allowlist.json` 当前分成：

- `mandatory_runtime_files`：collector 6文件、app 2文件，以及 tracked `intelligence-production/current` 所指 release 的51个 `.py/.sql/requirements.txt` 文件。
- `operations_compatible_files`：另外两个可满足 attendance `make_handler` 接口的完整 release 源码集合，共128文件（每个64）。两份release的运行源码只有 `operations_page.py` 不同，另有 `previous-api-shadow.conf` 不同；旧配置未纳入allowlist。
- `eval_code_test_files`：10个Python评估代码和测试；JSON fixture/source清单应人工投影为合成数据后补入，README应去掉旧source IDs和验收报告指向。

**不能把第一项独立当作闭包已验证。** tracked current 所指 release 的 api_with_shadow 没有 make_handler，也没有 operations_http；但当前保留的 attendance wrapper要求它。此为已观察到的基线版本不一致。两个接口相容的release在 api_with_shadow `:13` 导入 `operations_http.calendar_subscription, make_handler`；后者依赖 calendar_feed、personal_feedback，并由各自目录的64文件集合覆盖其同版本runtime、数据库迁移与依赖清单。应选择一个连贯版本、验证其接口后重建 `current` 相对别名或显式配置；不应无说明地保留原绝对symlink，也不应通过混搭不同release文件补接口。

公共候选可将所选版本目录命名中性化以避免携带内部release标识，但必须同时更新别名、环境配置、部署引用和扫描规则。若暂保原路径，必须明确这会保留来源式标识；本报告不把该内部精确清单放入公开产物。

## 可移植性必须补齐的配置/构建内容

- Collector六文件应保留并sanitization：collector.mjs、package.json、package-lock.json、Dockerfile、compose.yaml、README.md。身份/auth/QR/health目录、env_file、网络名、宿主路径应改成运行时用户配置及文档占位；不能把真实auth/session/env内容带入。第三方包和锁定来源保持真实，保留此前GPL/LGPL声明核对。
- Collector可选spool代码 `:20` 在源树通过相对路径载入 `backend/adapters/spool-node/spool.mjs`，但其Dockerfile只COPY package manifests和collector.mjs，默认 `/app`容器布局中缺该模块及fs-ext依赖。因此原路径源码保留能修复源树缺口，但不能宣称spool-enabled容器即能运行。需要改Docker build context/COPY或显式只读模块挂载，并安装匹配的spool-node lock依赖；未配置spool的原收集路径与此分开验证。
- API及release requirements为 psycopg[binary]==3.2.10、jsonschema==4.25.1；数据库schema/migrations、只读/写入角色及中性env模板必须与所选release配套。保留database迁移不等于应发布生产schema dump或数据。
- 不保留原绝对current symlink、历史rollback/result JSON、`*.before-*`备份、旧service override、真实auth/env/database/log/result snapshots。可重建仅指向候选树内部所选release的相对symlink；若exporter整体禁symlink，用显式中性配置文档替代并测试。
- 本次没有启动真实provider、登录WhatsApp、访问生产DB或运行服务。保留源码与完成真实功能验收是不同结果；至少应做离线import closure、entrypoint启动配置、容器构建路径和模拟输入测试。
