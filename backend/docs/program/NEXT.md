> Private release source snapshot from assisthub `8225a72744ce1d6a79a55505433ec2a887a04544`. Statements below retain their source scope and date. This copy is not a live release ledger. Stable release rules are in [root AGENTS](../../../AGENTS.md). Root-owned live-parent/A→C evidence belongs to c3, with report-model stream UNKNOWN, and is not a fresh test of this source.

# Mimi 当前状态与工作入口

核对日期：2026-11-25（保留下方 2026-11-14 及更早历史章节）。此处是唯一动态项目状态入口；稳定工程规则见根 AGENTS。下方旧章节保留各自日期、原验收范围与失败，不把历史记录自动升级为当前实现或部署。当前全量目标仍在执行。

## 2026-11-25 VNext15 · Mimi D0 收敛检查点

- **施工指引与集成分支**：固定指引 `bbd4bcb0a2f470188dfeec007a1e01d05762b46e`（`docs-vnext15-release-convergence-20261124`），集成分支 `integration/vnext15-rc-20261124`（已快进同步至 `origin/integration/vnext15-rc-20261124`；`main` 未改动，未建立 Tag/Release，未推送/修改 `Mimi-Superagent`）。
- **代码收敛候选 SHA**：`5025d3a3d05d9886a3f150b580111e229fc7c810`（12/12 工作包全部集成并完成 I0 接缝串联，相对基线 RC `f92a12d02`）：
  - 包合并与 I0 提交：`W06`（`9817c8614` + `dc6c656ec`）、`W01`（`9c7bb976d` + I0 `e41eeb8ef`）、`W03`（`36b17a609`）、`W05`（`6527cd03a` + `e10ce657d` + I0 `1ce88850f`）、`W08`（`00dc19c5e` + I0 `1ce88850f`）、`W02`（`8efe6c9f4`）、`W10`（`724a0b8b3` + I0 `b2833cbb8`）、`S01`（`eb3a6c6b4` + I0 `b2833cbb8`）、`S02`（`8a83b8ac7` + I0 `b2833cbb8`）、`W07`（`3eda8af0d` + I0 `de5c28e33`）、`W09`（`819453881` + I0 `de5c28e33`）、`W04`（`20f06d812` + I0 `5025d3a3d`）。
  - 单一权威账本：`.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（`W01`–`W10`、`S01`、`S02` 全部 `INTEGRATION_READY`，`active_claims=0`，`V15-I0-R2` 保持原状未伪造尝试）。
- **严格分层结论（严禁混为一谈）**：
  - `CODE_INTEGRATED`：**12/12 完成**（`SEAM-01`..`SEAM-05` 接缝串联、提取门禁 `--cli-gate` 578 源 / 585 编译文件与包内单测/组件测试全部通过）。
  - `RC_ACCEPTED`：**`UNVERIFIED`**（不声明整包 RC 已验收通过；零 `PRODUCT_DEFECT`，但受外部前置条件与实时消费限制存在明确缺口）。
  - `PRODUCTION_ACCEPTED`：**`NOT_RUN`**（未触发任何生产部署或切换）。
- **Terra Fast（`gpt-6.1-terra` / `service_tier="priority"`）只读独立验收与 C0 非沙盒闭包（`5025d3a3d`）**：
  - 四席只读回执均已入账（结论均为诚实 `UNVERIFIED`，零 `PRODUCT_DEFECT`）：`T01`（`ev:v15-t01-final-5025d3a3`，`A01/A02/A05`）、`T02`（`ev:v15-t02-final-5025d3a3`，`A03/A04`）、`T03`（`ev:v15-t03-final-5025d3a3`，`A06/A07/A08` 83/83 单元通过 + 宿主机 `node v26.13.0` 与 `/Applications/ego lite.app` `0.6.3.17` 真实发现）、`T04`（`ev:v15-t04-final-5025d3a3`，`A09` Swift `typecheck` 0 + Python 24/24 + `bun test` 25/25；`A10` 7/7；`A11` 合成提取 578 文件，`check_public_extract` 维持 `RC=UNACCEPTED`）。
  - **C0 非沙盒复验关闭全部环境误报**：在允许本地 Socket 绑定且依赖齐全（`venv-py312` + `venv-w05`、`HERMES_SOURCE`/`MIMI_HERMES_SOURCE`/`MIMI_TEST_HERMES_SOURCE` 指向 `hermes-c07501ec`、`MIMI_TEST_HERMES_PYTHON` 指向 `venv-py312`）的非沙盒宿主机上重跑全部受 Terra 沙盒阻塞套件：`test_backend_ops`、`test_mimi_kernel_heartbeat`（7/7）、`test_seam03`、`test_transport`、`test_evidence`、`test_native_http`（17/17）、`test_public_extract`、`test_school_input_closure`（以上 8 个非 `installed` 套件共 96 项，含 48 subtests）及完整 `test_installed.py`（6/6，含 `InstalledNotificationPayloadTests` 2/2 与 `InstalledConsumerTests` 4/4），合计 102/102 全 PASS；`venv-w05` 隐私网关与独立 CLI 18+6=24/24 PASS；目录外合成提取（578 文件）+ `python -m deploy.mimi_cli chat --help` PASS。
- **诚实未关闭项（待单独授权/凭证/外部环境后补齐）**：
  - `BLOCKED_BUDGET`：未配置 `DEEPSEEK_API_KEY`，`A01` 真实付费模型端到端对话、`A03` 真实付费模型自然度对照、`A05` 真实外部 provider wire 脱敏抓包均未发起真实计费请求。
  - `NOT_RUN` / `UNVERIFIED`：宿主机缺少 `@botiverse/oar` 可执行档与真实登录态（`A07` 真实外部 OAR 委托未运行）；未执行真实交互式 Mac `WKWebView` 窗口、真实 EgoLite 登录会话及真实第三方 OAuth/MCP/付费调用闭环（`A06`/`A08`/`A09`/`A10`/`A11`）。
- **配对发布仓 `Mimi-Superagent` 晋级就绪状态（未执行）**：
  - 已只读核对 `sources.lock.json` 仍锁定历史提交 `71662538bc6368b42fa486ea05ffdc983f2e9d60`（12 条 `excluded_source_paths`、6 条 `documentation_overlays`、`visibility="private"`、`layout="paired"`）；待正式授权后方可按此锁定规则从本集成分支发起独立小 PR 晋级，本收敛轮次严禁改动 `Mimi-Superagent`。
- **回滚命令（不触碰 `main`）**：
  - 整分支回退至本轮基线 RC：`git branch -f integration/vnext15-rc-20261124 f92a12d02`（远端如需回退须单独授权，禁止未经授权 force-push）。

<a id="current-20261111"></a>

## 2026-11-14 接续检查点

实验仓[PR467](https://github.com/mor765504-gif/assisthub/pull/467)于2026-11-13 20:13:30 UTC正常合并为`71662538bc6368b42fa486ea05ffdc983f2e9d60`。Root核对文件树`0f9d845eff37e395636633573ca1b81d6aeee988`与已测`6a42da662629246f970f92e7c3d36df2f52506c1`完全一致；固定6a的required、两平台engineering、两平台extract、installed Student、product均PASS。clean main镜像已快进；本次合并没有部署生产。产品仓已于北京时间 11 月 14 日 14:55 合并 [PR #23](https://github.com/mor765504-gif/Mimi-Superagent/pull/23)，`main` 为 `b6d3fcaafb90ea9840ebd4ebe3394a8c81bdade4`。[来源锁](https://github.com/mor765504-gif/Mimi-Superagent/blob/b6d3fcaafb90ea9840ebd4ebe3394a8c81bdade4/sources.lock.json)指向 `71662538`，产品文件树与五项 PR 检查通过的 `176dd86e` 一致。产品主线推送检查及源仓主线推送检查的独立结果见[当日记录](../reports/2026-11-11-audit/continuation-20261114.md#product-source-promotion)。

本次晋级的生产切换为 `NOT_RUN`，尚待生产停稳备份、切换和真实写入后的恢复核验。GenUI 完整前台流程为 `UNVERIFIED`，上次官方模型调用返回 HTTP 402，未到达 U14；M6 实机六场景为 `NOT_RUN`。

本仓库既有`CI_RUNNER_MODE`已由self-hosted临时改为github-hosted并回读确认，用于自托管连续基础设施失败期间的备用路由；不改变测试或保护规则。此前ENOSPC有原日志；6a自动installed失败只观察到checkout阶段中断且日志不可取得，具体原因仍UNKNOWN。恢复self-hosted前需实际核对其容量与checkout运行状况，原值已保留。没有用历史环境失败覆盖托管检查结果。

[当日固定证据](../reports/2026-11-11-audit/continuation-20261114.md)：PR465正常合入main22d（树等于全套CI已通过的305），生产未切换。新e19实际UID994迁移18→42/48blobs/School/旧socket通过，旧18直读42仍不兼容。

新e19真实模型场景的主请求及标题辅助请求均返回官方HTTP402，未生成控件或提交U14，已封存used2/4；余额/另一官方凭据位置已询问，其他施工继续。旧profile例外选择及90秒前台窗口仍待答复。

next分支`c4e319c60bdc1493aef7808ca33051d58031acb4`已集成后续审计修复。第三次成功后A→B→A缓存复用缺口已修：保留原attempts及运行记录，按当前来源、字节和解释上下文重验已存输出，不新增provider读取。Root真实PG六组复用场景及13套件测试通过，独立复审通过；原四组consumer及原失败保留。DOCX交界fixture修正后Root20项通过。组装回归Python466PASS/12既有PG跳过、Node219PASS，55份生产源前后字节一致；12项PG跳过不改写，真实PG证据单列。随后Root实际Node22.18/pg8.13.1→PG16.15 LISTEN→产品consumer七组通过，原两次harness失败及精确DB清理通过保留；浏览器page仍是double，生产listener集成不因此通过。

[PR467](https://github.com/mor765504-gif/assisthub/pull/467)固定9cc版本的product、两平台extract及engineering通过，hosted installed为3PASS/2FAIL：实际安装缺少新增gateway依赖的5个源文件。已复现并以`cea12991`补齐显式打包清单；原成功/拒绝断言保留，本机五项、gateway144项、安装/inventory24项通过，修复后Linux仍待CI。持久runner另一自动job的ENOSPC单列，未归为相同故障。`694c54ab`修复最终WK夹具历史App身份，Root实际Core回归通过；只修测试输入，真实性能尚未采样。

发布仓[PR21](https://github.com/mor765504-gif/Mimi-Superagent/pull/21)已正常合入`f9f2dca524b29c16dc68713faa12d9e7c49ff27d`，树与已测`7d031f7534b1fa15b2c6a797ea25dd17d5d2c0b2`相同，配对源22d；5547映射叶子/6文档overlay及五项CI通过，Root实际安装后Lark恢复10项断言通过。生产未切换。最新M6性能只做准备；用户授权的替代Ego空间已创建，原15秒ready超时保留，完整功能竞态或性能均未记为PASS。

Ego历史App初始化已通过补齐fixture的native_message_identity恢复，产品未改。稳定观察后可形成原生0→12选区。原origin的合成open-SSE未知回执保留；独立origin的新尝试仍未证明同一pending-job内输入及后续提交。Native6在同100k内使用7139个合法Text节点和原生CDP，仍因输入落在提交后/初始caret检查失败而UNVERIFIED；该局部输入时序验收停止重复尝试，等待具体可验证的输入绑定或前台时段。五个自有测试服务已按PID/命令核对停止，无残留listener；用户标签页及原UNKNOWN不变。修正后的WK包冻结877输入，manifest `99ecbbc330c052b1b02100cfec4a7048e326d191eccafc477fce91591672cadf`，编译及25Node/1collector/2Python通过，真实六场景未运行。

`2c0544a0`仅对齐当前打包消费者的显式清单及恢复夹具：School固定542基线+原24closure；恢复走真实trusted_host_setup/HostAuthority binding，未绑定仍拒绝。执行端16项全通过；Root主目录15PASS/1FAIL为解释器site-packages位于被禁止的源码树，换既有外部Python3.12.16后该School用例通过，原失败保留。508的Linux installed和product已通过；extract的旧561/实际566失败保留，新固定头仍需CI。[MGRS PR7](https://github.com/mor765504-gif/MGRS/pull/7)已合入`4bbaacebbeedda05cff02d3c3388e081ec782b7c`，保留外部新增文章和原日期证据；402本地链接/锚点通过。

700的installed、两平台extract、product及两平台engineering已通过；required在adapters/tests报2FAIL/52ERROR。共同原因已复现为共享HTTP连接double缺少settimeout；`928aaf17`仅补齐测试接口并断言配置的超时。完整两模块在依赖齐全的Python3.12中76PASS，下载/权限边界68PASS。独立Python3.11.18按原requirements安装、Node22.23.3按两个原lock构建真实fs-ext、CI的frontend/backend配对及LINK12_NATIVE_CORE补齐后，Root通过原runner执行932项全部PASS，零skip。原缺依赖、缺配对和直接调用漏PYTHONPATH的失败均保留。生产下载上界、权限及627份生产源字节未改，固定头CI仍需完成。

Root另完成e19→cf8兼容Core42的实际隔离新写入/重开预检：真实record_task仅增加1task/1event，幂等、socket及MCP读回通过；旧版本重开后新写入仍在，旧行/48blobs/Memory authority与epoch完整保全，原stage和生产指针/进程身份不变。这只关闭合成副本上的兼容读回，最终停稳备份、切换、真实生产post-write恢复及School配对验收仍待执行。


## 2026-11-13 接续检查点

[本轮固定范围记录](../reports/2026-11-11-audit/continuation-20261113.md)保留原失败。PR465 的7c固定required媒体回归已修并经Root107项通过，Chrome仍保留10秒上限并补有界诊断（Root39项通过）；broker/research按保存hash恢复集成，Root36项通过。固定e19 hosted required、两平台engineering、extract和installed均PASS；product仍为真实Chrome启动门禁FAIL，补阶段诊断继续查因，不报全CI通过。

923固定产物2721文件共享代码复制与17服务UID导入通过，未切换生产；原零推理clone因context authority路径绑定冲突失败；后续私有同路径923读回已实际PASS：Core/原生range值30、标签30 小时、revision1、完整状态及10秒稳定读回一致，零新增推理/重发。原状态/源码/旧失败/计数/UNKNOWN保全。收尾聚合FAIL保留，限定原因是两个正常再生成的runtime binding/socket ledger改变；其余静态authority、setup和凭据不变，详见记录。旧profile选择与90秒前台窗口仍待实际答复。其他已恢复写集继续独立审阅，不报告全量完成。


## 最新检查点补充（2026-11-11，固定源与线上分开）

- PR464 已正常合并，main `230b2758c0e6d42e73619f7cf5141ee555b5594e` 的树等于已测提交 `774bb96f4f88b5219413d757854b4b78aeec5ffb`。该 head required、Linux/macOS engineering/extract、installed/product 均PASS；本地main镜像clean快进。产品精确晋级5533映射/6overlay/12排除已推送并核对远端1c353eda，三平台及paired CI通过；Context and approved skills一项旧启动fixture缺setup marker失败，单列修复中，最终发布仍另计。
- 新64a [真实流式→下一轮观察](../reports/2026-11-11-audit/genui-stream-turn-observations.md)：流式原生25→30、零预览副作用、Core ACK revision1已观察。U14阶段有出站请求缺可信UI能力提示，被测试守卫拦截并保留unknown；独立source/installed native闭包随后证明原产品hook已接，标题辅助请求也会呈现同样文本/无能力块，原现场请求归属因无调用栈仍UNVERIFIED。验收器需按真实调用来源区分，未改产品注入。刷新后文字30但range值25已由父subtree完成stamp延后发布修复；Root4项及独立48种中断/重试、29Node检查通过，真实浏览器修复读回仍待执行。仅一次官方HTTP200，原始观察器URL错误及后续失败均保留，不报完整链路PASS。
- 新[适配器恢复批次](../reports/2026-11-11-audit/adapter-recovery-batch-observations.md)17文件已独立审阅并组装，Root关键反例7项PASS，Lark新增19项PASS；安装及线上接受另计。新增132份生产源文件全文审阅已完成，p2–p8合计215份/45663行已按[固定hash与区间](../reports/2026-11-11-audit/production-packets-64a.json)核验；原c3覆盖不改写。新19条SOURCE_INFERRED及1条参考观察进入七个独立复现/修复写集，未触碰停止的原tests-audit路径。
- 最新生产只读观察确认两处缺失mail配置引用来自UID988的CI遗留进程，生产mail-state/spool/share根已确定；生产仍旧Core18，未切换。五个旧profile路由的显式例外决定已单独询问，Core切换准备不等待该决定。

- 实验仓[PR463](https://github.com/mor765504-gif/assisthub/pull/463)已正常合并，远端main为 `c50c425d28c2f12d3de526fc66666c631666229f`，树与固定已测源 `64a7b420c869405ac4e57c51d04b1aa654862ca5` 相同，本地主镜像已clean快进。64a required及两平台engineering（42932130106）、两平台extract（42932136040）、installed（42932142560）均PASS；product42932092893同SHA第二次PASS。第一次Chrome启动超时失败保留，未改变10秒边界或声称找到冷启动根因。旧5e socket失败已由efaacbe4修复，原数值/反例另见[代次证据](../reports/2026-11-11-audit/socket-generation-observations.md)。合并不触发生产部署。
- GenUI7bf 已本地合入；新安装三开关默认开启。4521168a修复历史选择节点重复替换，Root正常入口浏览器复验选区、底部、历史锚点、会话切换、晚到布局、输入框高度变化及来流期间位置保持通过；特定pending-patch竞态的cursor证据不足仍UNVERIFIED；[固定观察与早期采样失败](../reports/2026-11-11-audit/genui-selection-observations.md)分开保留。实际shell/U01/scroll性能harness已提交并推送 `fa80b49d4a5ca202ac3d1a4bc41ed4563fed2fb4`，876文件冻结预检通过；最终六组原生性能等待新前台窗口，旧acfb结果仍仅限旧版。
- Linux清理修复5e98561a保持内核正向分类及其他资源检查；实际UID0和UID988各18项wrapper+30项helper通过，F7独立Linux7项通过。原失败保留。
- 发布仓[PR21](https://github.com/mor765504-gif/Mimi-Superagent/pull/21)已推送并远端核对 `2ae868d6fe23e3c45fef60b9202113860f92ab4a`，配对固定64a源码：5531映射、5525逐字节源文件及6文档overlay，149新增/修改、零删除。12项范围清理和既有历史资产保留。实际source/installed native与GenUI入口检查通过；三处测试helper直接paired路径问题已在canonical修复并复验，待小PR/精确晋级。四项saved-caller用既有59b4a96bda207155源码复验零skip通过。仍未声明最终RC或生产接受。
- Root重新执行适配器局部回归：冻结正文/请求identity与MCP/FX/calendar读回21项、runtime状态/目录fsync15项、OAuth/calendar恢复与既有projection128项通过。独立审阅退回的OAuth新增限制和恢复问题已修，最终138项通过并提交a8c81d7e；GitHub凭据选择及同一凭据绑定经Root26项通过，提交cf8ed2d3。WeCom失败确认为测试缺少Core/fence依赖，补齐后239项双顺序通过且Root目标断言复验通过（4b0034c9）；原失败保留。生产只读回读仍为School Core18/UID994，school UID992，Moodle启用，Memory continuity尚不存在；隔离UID994迁移随后在固定cf8完成，最终切换未执行。
- 新配对检查证实正常群聊创建在保留SID后因缺少profile route返回403；Core/host协同修复201249c0已合入，保留原接口、规范化key/SID、原fork来源及当前授权；Root独立11项source与42项installed通过。Feed/交付意图恢复41785a55已合入，Root27项独立反例复验通过；满配额旧UNKNOWN只复用已经持久化的同一意图，完成保存失败仍保留原记录。最新候选导出frontend sanitizer已适配（a2eb731e），52 exporter+8闭包及产物滚动/选区回归通过；真实UID994隔离迁移已在固定cf8产物通过，细节见下一项；未以隔离结果替代部署。
- [服务UID迁移实测](../reports/2026-11-11-audit/service-uid-migration-observations.md)：固定cf8的2714文件产物，实际在线DB18及48引用blob，UID994/Python3.12.14/独立Linux网络namespace；18→42旧数据摘要保全、integrity/FK、实际School构造启停、旧socket ping/tools通过。旧18直读42明确SchemaError，不能只换旧代码指针当回滚。生产复读仍原PID/active/schema18，未创建生产Memorycontrols。首次/var/tmp祖先信任拒绝保留，改用受信任祖先新目录后通过。
- Ops健康连续性修复2f123e39通过111项，4项真实PG测试保持未执行；未来时间不再误报healthy，间断观察重新debounce，父恢复后解除子incident抑制。网络辅助工具51b2f6d5经60项本地及真实Linux[隔离生命周期/进程验证](../reports/2026-11-11-audit/infra-helper-observations.md)通过，未修改生产VPN/路由；既有连接策略10bd17d5通过真实Linux[旧/新内核流量对照](../reports/2026-11-11-audit/strict-egress-flow-observations.md)：旧56通过12失败，新68全通过，无残余资源；不是生产启用证明。
- 固定cf8的[真实provider GenUI子场景](../reports/2026-11-11-audit/genui-real-provider-observations.md)通过生成、同App控件操作、保存42与刷新读回；两次官方HTTP200，报告model/usage/cost仍UNKNOWN。原bootstrap403及证据writer错误保留并修正测试宿主；零新推理读回、原证据/配置/源码保全及进程清理通过。真实流式操作与准确下一轮仍需独立场景，不能用该子场景替代完整矩阵。
- MGRS [PR2](https://github.com/mor765504-gif/MGRS/pull/2)已正常合入公开main `d64702c9071e3160b75b7e9c730083f1c170ea30`；8主题文档、2新增图实际渲染并总控目视检查、419本地链接/锚点通过。公开材料继续分开candidate、scoped PASS及生产状态。
- 交付链固定c3的658份文本审阅关闭，6PNG与后续变更另计。新增58适配器、56残余源、66前端文件已按固定hash/实际读取区间并入覆盖；静态推断仍待复现，不升级成已证实生产故障。全部全量审计和有效方案施工仍未完成。

## 累积施工证据（仅限各行列出的版本）

| 事项/依据 | 实现和权威位置 | 验证范围及结果 | 部署/剩余/负责人 |
|---|---|---|---|
| canonical 回流与指导收敛 | 开发根后端、frontend、mac、发布工具已随 PR463 合入c50；旧四份重复指导已物理删除，六份逐字原文归档 | 三方保全、目录映射、源/安装检查已执行；全仓内容审计不因迁入而完成 | assisthub main 已合入；发布仓最终晋级、历史消费者与生产切换继续处理；C0 |
| 官方默认及迁移 | 55ad58d4→a332f47a→4966d628：新装/默认派生两profile、显式迁移、BYOK例外、原生pool重启/轮换、目录/alias边界 | 原独立审查1个P1和2个P2保留；P1/目录复审通过；最终alias77项+真实native对照通过，C0另验9个名字及3种声明拒绝 | c3新候选VPS认证HTTP→原生官方端点实际2次HTTP200、回复持久化和重启读回通过；原两次检查时机错误保留。响应元数据解析未完成，provider回传model/usage/cost UNKNOWN，整份harness仍UNVERIFIED；新Worker A→C亦获功能PASS：6次官方HTTP200、A/C各1次按原生session绑定，C在A验证后启动，关闭后读回一致；子任务reported model仍UNKNOWN |
| Core CORE01—08 | 8afff3a0、b2d78bc5、ccaa961c：备份/锁/FD/metadata/finance/usage，以及课表身份保留与MCP帧校验 | 分别有源码和安装态回归，原反例保留。结果按静态报告原候选读取，不累加为全产品数 | 源码已推验证分支；CORE07/08源码81项/安装73项及C0公共命令重开复验通过；八项旧片段依赖的安装测试仍未覆盖，全产品另计 |
| 调度R1—R4 | fa162fe9、2f43328c：非法priority、process输入准入/旧预留对账、first-launch lease fence、根路径证据重验 | orchestration C0实跑80通过/1既有skip；engineering全包232通过，C0定向31通过/29subtests | 同进程库合同已修；当前host dispatch是否采用该库仍按ADVISORY，不报vNext全上线 |
| 完整安装路径 | 观察器21b86af3与安装marker/独立cwd修复8eb692d9 | 真实prepared kernel四项全部执行并通过；模型transport是受控fixture | 当前最新整合物的官方模型和正常界面路径继续接受 |
| VPS磁盘/CI长尾 | 7b762aa2：已结束job克隆导致空间耗尽；root清理三个完整克隆，增加有界owned checkout回收 | 原Linux UID探测失败已保留；修复后实机UID988的20项通过。实际Linux extraction12/12和installed5/5通过，两个checkout回读已不存在 | runner已恢复online；Core/gateway保持active；服务UID文件fsync/读回与DBquick_check通过，未称生产业务请求已全部复验 |
| 真实Git产物 | 固定2f43328c及后续c3e05628各自默认政策导出2686文件，不使用policy覆盖 | c3产物外116模块、schema42/30features、HTTP鉴权/任务目标幂等/撤权/重开通过；旧561文件11步离线CLI仍只属2f候选 | 私有候选SEALED_UNAPPROVED，未部署；VPS c3源文件字节不变，子进程生成11个pycache保留后转为只读安装树验证 |
| GenUI v1.1已采用四包 | 独立分支02963441及后续closure；A/B/C/D单写，尚未整体接受 | D新固定App负载6组event→DOM p95为14.3–18.1ms、active-job p95为1.1–3.5ms；各102事件齐全，预览键盘/拖动及App持续实例有实际证据 | 6组原生rAF间隔均多次patch；实际main.js→ProductRuntime完成模型fixture回合但Core确认409身份冲突；另队列dispose未结算。A/B/C继续修，用户已选当前M6/12核16GiB为交付基准；M2仅为未验证兼容目标，物理IME/触摸仍未验 |
| 全量审计/提案处置 | [Core](../reports/2026-11-11-audit/core-audit.md)、[runtime](../reports/2026-11-11-audit/runtime-audit.md)、[提案](../reports/2026-11-11-audit/proposals-audit.md) | 固定源码子范围按coverage列明全文/结构/未查；不是对整个仓库或所有当前修复版本的自动验收 | adapters、CLI其余实现/测试、部署/依赖及其他有效方案继续分包；未知部署不补为已上线 |

独立后续证据（2026-11-11 04:45+08）：CI修复 `a7e65f0b` 已在固定验证分支通过 hosted Linux/macOS extraction各12项和Linux installed5项，零skip，目录回收明确记为供应商VM teardown待执行；自托管清理边界未改。c3产品CI与两平台engineering各231项通过；完整required已结束FAIL：Core缺旧UI pin中的ProfilesHost、School旧metadata假设各1项；School实际receipt边界已修，CI canonical配对修复继续独立验证，不报全CI通过。

实际生产Core数据库的只读SQLite快照在VPS隔离目录由c3迁移18→42通过：64张原表旧列/行内容摘要全部保留，结果120表、quick_check=ok、foreign_key_check=0。生产库和服务未变；这不是service UID、blob恢复或当前所有消费者接受。当前真实生产入口是School Core runtime，不能用普通CoreServer启动成功替代它。

新审计材料继续区分覆盖：适配器1070文件仅64审阅/955扫描/51排除，交付链664文件121新全文+101精确继承，前端固定快照审阅不完整。已复现spool/bridge八项、交付恢复六项及前端队列dispose，按写集分包修复；[后续范围报告](../reports/2026-11-11-audit/README.md)保留旧反例与剩余未查。测试审计执行服务返回内容风控错误并终止，62精确继承/19全文/255未审，该执行路径停止，未冒充审计通过。发布仓从main+RC正常合并到本地5d06e86后按canonical c3映射施工，保留维护测试；尚未推送或接受最终发布树。

后续源码修复已推验证分支（尚未合入main/部署）：桥接 `e8819612`、release guard `e4b0e9b6`、ACL/Mac setup `baefdc92`、发布测试配对 `350fb5ce`、安装update snapshot `9a77ba45`、School receipt `c3473e95`、金融重启/DB dry-run `8546b799`、嵌套指导 `c90a99c9`。各有定向实际测试；Root重跑release guard55项、School25项、发布布局60项，实际installed update CLI通过，真实Linux UID994 ACL读取通过。金融仅mock交易、SQLite恢复与fake DB，未执行真实交易或PG写入。

嵌套指导本包物理移除13路径、保留17份逐字原文与47项约束，180个更改链接/锚点通过；全指导清理仍按审计范围，不概括未审路径。Spool第一版A06新增类型限制/人工unknown gate被Root退回，第二版恢复callable与Core幂等重放：同源最多一项在途callback，超时返回但不声称取消，实际丢ACK后新进程重复回执只产生一次业务提交；永久卡住callback仍占一份资源、join不报完成。新审计A09—12（browser关闭取消、Google stdio形状、Gmail拒收ACK游标、Moodle FIFO）继续按写集修复。

目标设备性能新实测：用户确认此前焦点变化来自自己的电脑操作，并提供约30秒前台窗口。Root于05:19:53—05:20:13+08在同一冻结WKWebView负载完成6组，全foreground=true、102事件齐全、200历史/App1、原生帧≤1patch、文档连续性/沙箱均通过；event→DOM p95为18/14/15/13/15/12ms，active-job均2ms。[固定范围数据](../reports/2026-11-11-audit/genui-wkwebview-foreground.json)。这关闭该冻结集成回放的M6性能节点，不覆盖正常产品App主题/新消息重建；B仍在修复，完整GenUI整体接受未完成。原Ego帧停顿与两次失焦记录保留，M2仅为未验证兼容目标。

CI两项根因已修：`788db234`用canonical frontend配对Core，同时保持无UI依赖的engineering可独立运行；Root9个runner夹具通过，实际fresh环境engineering231/231。A09—12分别为`03cda067`、`7d6de9bc`、`c291b6be`；Root另跑browser cleanup11、Google edge9、Moodle真实FIFO2项通过。固定c291完整convergence run42904611343仍执行。普通source update/全域生产恢复保持其原实际边界，不由synthetic Core成功提升。

生产只读回读（2026-11-11 02:12+08）：旧Core仍schema18；主网关沿原安装模块运行，不能将源码schema42或RC合并当作生产已切换。当前源修复、验收候选、MGRS公开说明和生产分别记账。

## 历史检查点 · 2026-11-11 01:50—02:03

用户本轮明确授权审计、实现、正常合并、测试与部署；旧报告中的本轮“不部署”限制仅属于原历史工作范围。稳定规则留在AGENTS，当前事实与下一步以此入口维护。原证据按原版本保留；本轮完整目标尚未完成。

| 事项与采用依据 | 权威源码/实现状态 | 本轮验证 | 部署状态 | 剩余/依赖/负责人 |
|---|---|---|---|---|
| 仓库职责与全量审计：依本轮用户目标及REPOSITORY-MODEL | assisthub为开发源、Mimi为发布仓、MGRS为公开治理说明；vNext原型在research/research-os | [完整Git库存及逐文件覆盖](../reports/2026-11-11-audit/README.md)已生成；大量文件尚未内容审阅 | 不适用；库存不是上线证明 | C0继续分包审阅/方案处置，禁止宣称已完成全量审计 |
| 记忆/Skill/结果消费及审批安装修复：采用PR17/19既有有效实现 | PR20已合入RC为533c2fc2；canonical后端已回流3ad76227、前端21ec5945；尚未进入发布main | 修复后组合386 passed/89 subtests/4 skipped，安装6通过；canonical后端420 passed/251 subtests/4 skipped；完整内核实际执行2过2失败 | 新组合未部署；现有线上三个模块匹配PR19，整套版本UNKNOWN | observer-repair owner修复真实ExecutorRouter接线；源码fixture安装标记另需修；完整恢复继续 |
| 单一开发源回流：采用已定两仓方向 | 共同基线90d1adc2；后端270路径已回流提交，前端2124文件按原Git树迁入，源独有差量保留 | 三方冲突已逐项处理；后端组合420通过；前端基础12 Node/10 Python通过，扩展329/333及App/Core33/36，失败保留并修复 | 尚未部署 | 前端owner修复旧schema/重复DDL/权限夹具；release-tooling owner迁移构建导出路径；C0负责Git集成 |
| 官方API：依据既有官方首版DeepSeek Flash决定 | 候选首次配置仍空，旧derived profile保留；默认VPS主控/Worker现为官方 | [安装模块真实A→C通过](../reports/2026-11-11-audit/installed-official-canary.json)，非mock | 2026-11-11 01:41+08实际读回官方endpoint；其余profile仍第三方 | 新安装默认与派生迁移待施工，保留明确BYOK；C0串行生产变更 |
| MGRS技术说明：依本轮文档授权 | 002—005及来源索引已更新，MGRS PR1正常合入main 6e9d634 | 实现与目标分层；7图实际渲染，406链接/锚点通过 | 已公开合并文档；不是产品部署 | 本包完成；后续源码/部署变化再同步对应证据 |

当前并行写集：provider-implementation负责canonical配置/迁移与mac导入；observer-repair负责组织观察器及其专项测试；frontend-repair负责前端夹具；guidance-delete负责旧指导归档/引用/物理删除；release-tooling负责原发布工具路径迁移。C0独占Git、NEXT和生产操作。指导首轮只换导航、删除0文件，未达到用户要求，已明确返工；不报“清理完成”。

完整内核独立验收已实际准备固定Hermes，并执行4项：patch漂移与已安装首次setup通过；源码HTTP用例缺安装marker、安装tool-loop复现ExecutorRouter无bridge，均失败。另6项审批原生源码和5项Persona原生压缩在隔离进程通过；不把此前skip自动升级为通过。原失败、配置/fixture边界和源码版本均保留。

完整固定时点证据见[核查报告](../reports/2026-11-11-audit/README.md)。当前没有需要用户补充的全局权限阻塞：直接SSH可用。旧Mac workflow runner离线单列；不因此停止其他工作。

## 私有仓库归并与统一执行网关（2026-11-08）

两个目标为 `assisthub` 实验仓与 `Mimi-Superagent` 发布仓，两个公开仓保持原状。九个私有来源的命名空间目录及非 Git 备份由 [PR462](https://github.com/mor765504-gif/assisthub/pull/462) 集成，合并结果以该 PR 为准。原 434 个归档引用的普通推送被 Actions 令牌缺少 workflow 写权限阻塞，不能据此宣布完整历史发布成功或删除旧仓。完整恢复包和九个来源包均已验证并续存至北京时间 2027-02-06 21:41:32，见 [迁移回执](../../tools/repository_consolidation/receipts/private-only-20261107.json)。

[Mimi PR15](https://github.com/mor765504-gif/Mimi-Superagent/pull/15) 最终 head `dcda9e11` 已合入原 `release/mimi-rc-20261105` 为 `1dd86db6`。当前 paired-source（42416426062）及三平台 execution gateway（42416426070）通过，MCP 九阶段含 join 和 HTTP boundary 均通过；原 join 失败根因仍未确证。相同最终产品树 `b1ac3d61` 已回收到 `incoming/mimi-product`。这表示候选代码集成，不表示 main 发布、供应商账号验收或生产部署。

非 Git 备份已纳入 [历史目录](../history/private-import-20261108/SUMMARY.md)：187 个 PR、3 个 Issue、31 条评论，保留原文及来源。[补录](../history/private-import-20261108/ACTIONS-SUPPLEMENT.md)覆盖八个拟退役源的全部 273 次 Actions 运行；仅有的八个工件均为已续存来源包。全历史扫描未发现标准 LFS pointer，唯一 attendance gitlink 的目标已证明为原 main 祖先。五个源仓 Wiki、历史 job 日志和外部消费者仍有缺口。后端与前端的三方产品对齐是后续独立工作，`incoming/` 目录不自动成为运行入口。原一次性传输工作流已移入历史，权限缺口与恢复证据见 [恢复记录](../history/private-import-20261108/RECOVERY.md)。

## D0.3 总控执行入口（2026-10-29 指引发布）

D0.3 的 C0 在派工或接班前必须读 [C0-RUNBOOK](../plans/2026-10-28-d03-enterprise/C0-RUNBOOK.md) 和 [DISPATCH](../plans/2026-10-28-d03-enterprise/DISPATCH.md)。指引已从聊天整理为仓库文件：36条责任线、最多40个总活跃Agent的候选上限、事件驱动连续调度、唯一桌面C0、其他角色无头CLI、约300k当前上下文开始准备同一控制worktree的桌面接续；没有固定时间阶段门禁。

详细CONTROL/PARALLEL/RUNTIME使用指南内的固定来源 `31faf9811b587fe1fd071bf1ed585d097fb32fa6`，不能因main已有指南就认定原PR #416全部合入或已施工。本次只发布文档入口，没有修改现场派工器、启动worker、确认40路实跑或桌面自动接班，也不认定现场没有正在运行的D0.3。C0核对原run/owner/工件与后续相关差量，继承原deadline、预算和有效证据，不重启或重计时，不建立第二本账。

D0.3 先前有界进展见 [C0 V55](https://github.com/mor765504-gif/assisthub/blob/c337c9b6735d244d455edb3e6b2ab736e1019ffd/docs/reports/d03-20261029/C0-E7-ACTIVE-CONTINUATION-V55.md) 和 [C0 V56](https://github.com/mor765504-gif/assisthub/blob/aa3fb194346f58bc462a9ac214a8a9abad1689f9/docs/reports/d03-20261029/C0-E7-RESCHEDULE-V56.md)：原 run、T0、累计历史与预算继续，不设截止时间，不重建总控或另立账本。完整 D0.3 尚未验收完成。

**源码集成与受控验收分开。** 财报后端 [PR446](https://github.com/mor765504-gif/assisthub/pull/446) 和前端 [PR37](https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/37) 已合入，各自当前 main 已核对；runtime 32–35 与 [gate 36](https://github.com/mor765504-gif/research-agent-v2/pull/36) 按各自证据范围接受。已通过有界的同槽自动收集与续派；全局 SDK 覆盖、实际总数及 36 路利用率仍为 UNVERIFIED。财报合入和受控结果不等于客户、完整 RC 或生产验收。

后续[单条当前回执接续验收](https://github.com/mor765504-gif/assisthub/blob/c4b945d3bb8d8feaeadc05a2bfbb9c8c5b6ffebe/docs/reports/d03-20261029/C0-E7-ACTIVE-CONTINUATION-V57.md)记录调度仓库 [PR37](https://github.com/mor765504-gif/research-agent-v2/pull/37) 已合并并安装：FIFO 阻塞修正经定向验证，原权限下仅一条 S01 已收取记录完成当前取证，旧字段与回执保持，原会话派工及退出收取通过。这不证明历史原件字节、包语义验收或批量历史释放。

**本轮调度原型已跑通（2026-11-02）。** 用户明确只推进 vNext 调度全链，不新增专门验收目标；[C0 V58](../reports/d03-20261029/C0-E7-VNEXT-PROTOTYPE-V58.md)记录 [调度 PR38](https://github.com/mor765504-gif/research-agent-v2/pull/38) 已正常合入：原 run 清单、准入/写集、真实派工、自动收取补派及同清单恢复返回 COMPLETE，两个原生任务 EXITED 0 并收取，未重复启动。36 线图与运行指南已交付；40 是总预约上限，不把 36 条线或保守占位称为 36 个实际活跃 worker。全机器 SDK 清点不作为独立就绪施工前置，其他业务/provider/客户/生产本轮延期；不重开已完成工作。

历史证据继续有效，旧快照用于追溯，不覆盖上面的当前源码集成状态。Host439、UI35、Mac440 和 Native issuer442 的原有合入范围不变。

[Schema41](../reports/d03-20261029/SCHEMA41-363.md)已通过 C0 实际111项 Core、3项完整源码提取/离线生命周期和1项安装清单检查；PR443 六项检查成功，正常合入 de00e8b，当时 Git 主线为41，生产迁移另计。[后续消费证据](../reports/d03-20261029/FINANCE-UID-POST-V33.md)记录财报六个控制场景分别通过（包括同进程重开恢复）及 Linux Core0/School995 八场景通过；全 Gateway、硬进程崩溃和最终版本组合属于后续范围，本轮未继续扩大业务验收。豆包 App 对照由用户暂缓，保持未执行，不宣称胜出；其余原调度、客户、资源与生产边界保留。真实 provider、客户质量和生产边界继续暂缓或另行验收。

[Core18 隔离迁移演练（2026-11-04）](../reports/2026-11-04-core18-migration-rehearsal.md)补齐 populated18→当前41、晚期失败回滚、独立快照恢复及旧18契约拒绝新版库；迁移模块7项通过，包含原5项和新增2项。仅合成临时数据、真实 Store/迁移/备份实现；未读取或升级生产库，旧运行时兼容仍是契约模拟。不得扩为生产迁移验收。

[网页路由与受信回合服务（2026-11-04）](../reports/2026-11-04-ui26-core-routes.md)在候选源码 `c619120` 增加 schema42：持久预留、当前会话别名、请求绑定、单次接纳和即时权限复查。总控实际50项服务/迁移/安装检查通过，包括18→42和安装包独立导入；原18→41报告保留原基线。该包尚未接入网页、原生执行器或生产服务，不把源码能力算作网页派工验收。

## 网关 / Harness 调度 v1（已合入及网关部署）

用户冻结的 v1 架构已进入产品实现候选，见[实现与验收记录](../reports/2026-11-02-mimi-orchestration-v1.md)。接单/状态推进、原生执行、输入版本控制与网关装配在独立 feature 分支交付；原生代码的隔离 provider-fixture 检查与真实模型验收分开。用户已纠正模型范围：Astra 仅用于工程角色，原型沿用现有 DS；Codex/Astra 探测不再作为前置。真实 DS 最小 A→C 链已通过；随后差量实跑观察到并行、排队、修改实际消费、自动续派及在途 writer 接续。B 回执有效收取且无重复，但回复未满足声明的精确条件，原四任务断言仍 FAIL；详见报告及只读回执。**不扩大为全部结果/六场景通过**。该记录不改变上方原 D0.3 的已接受范围。[PR451已合入并部署网关](../reports/mimi-orchestration-v1-deployment.md)，已安装模块真实DS小scope验证通过；生产网页/API真实收单仍未验证。

## 网页接线 S0（2026-11-04 新观察）

[只读现场记录](../reports/2026-11-04-s0-readback.md)固定检查器 `a2b443b` 与 Actions `41754215665`：生产 Core 代码/DB 均为 schema18，Core 与 gateway running，全局 health200；default 搜索/调度插件文件及启用配置存在。候选原生安装树未见 UI26 identity/approval/memory/connections/routine 标记，三个 profile 的现有 bridge key 文件不能由 Core UID 读取。源码/配置证据不等于运行加载或真实请求；网页搜索及 API 收单仍 UNVERIFIED。未执行模型、写请求、生产迁移、配置/权限修改或服务重启。首次检查的 YAML 列表解析缺陷与失效字段保留在报告中；不覆盖此前已接受的工程范围。

## 当前结论

- **UI26 已按原有范围完成工程验收，前后端已合入 main。** 后续分析继承已接受的结果，不把它重新描述成“前后端未接通”“功能尚未验收”。
- **Persona runtime 已有专项验收与部署记录。** 人物内容 v2 则存在“PR 尚未合并，但有部署记录”的明确差异，不能把 main 的卡直接当作线上人物。
- **上下文与记忆不是待建系统。** 现有 `mimi_tavern`、`mimi_memory` 和 UI26 U05 的实现与证据分别读取；优化假设不等于已确认故障。
- **零访问网关目前是设计归档。** 不得把 Issue #411 当成已经实施、测试或部署的安全能力。

这些结论各有范围；“工程验收已完成”不扩大为未记录的生产行为，“未读取生产现场”也不倒推成“功能没有实现”。

## 状态标识

| 标识 | 含义 |
|---|---|
| `MERGED` | GitHub 确认已合入相应主分支；不等于部署。 |
| `ACCEPTED_SCOPE` | 在链接报告写明的版本、环境、断言范围内已验收；保留原报告边界。 |
| `DEPLOYMENT_RECORDED` | 有具名版本、时间和环境的部署记录；不是本次现场探测。 |
| `REPO_LIVE_DRIFT` | 仓库集成版本与部署记录中的版本有差异，必须分别说明。 |
| `DESIGN_ONLY` | 设想或方案，不构成实现、验收或部署证据。 |
| `HISTORICAL` | 固定旧版本或旧阶段的记录，仅用于追溯，不能直接描述当前状态。 |
| `UNVERIFIED` | 当前问题所需证据未核实。不得替换成“未实现”“失败”或“没有”。 |

标识可以并存，不是互斥的进度阶梯。例如 Persona v2 可以同时是“未合并 + DEPLOYMENT_RECORDED + REPO_LIVE_DRIFT”。

## 核对基线

以下是本次文档修改前读取到的 Git 对象，不是给未来的 main 设定固定版本。以后主分支前进时，先确认改动范围；纯文档更新不使未变产品路径的原有验收失效。

| 对象 | 固定版本 | 用途 |
|---|---|---|
| 后端集成主线 `mor765504-gif/assisthub` | `12f1e29d93054e84f0dbc9b4ae8993281874e6ff` | 本次源码与文档查询基线；包含 UI26 后端合并。 |
| 前端集成主线 `mor765504-gif/mimi-ui-integration-lab` | `e55cd2704579ea0fc8ccf09e17b01066ed33d6f8` | 本次前端 main 指针；不把它改称所有历史测试的执行版本。 |
| UI26 已接受候选 | 后端 `12b54a99ec10a4ccd15f0545275ab23cf363b66e`；前端 `7940c2f9d33e015b8a185b3d144cde2ddb51de57` | 候选与继承证据的版本身份。 |
| UI26 证据分支 `control/ui26` | `a65ac10efce1c0e2d7f2316666d7db52c550378d` | 固定本次读取的最终证据索引；后续动态状态仍读该分支原账本。 |
| Persona v2 PR #380 | `dfc23130694e13ba531989583f3205d4a564e94e` | 未合并 PR 及其部署/盲测报告的查询版本；不冒充 main。 |

## 当前状态表

| 工作面 | 状态 | 认可的事实与主要依据 | 不应混淆的边界 |
|---|---|---|---|
| UI26 前后端与 36 项功能、U26 注入 | `MERGED` + `ACCEPTED_SCOPE` | 后端 [#407](https://github.com/mor765504-gif/assisthub/pull/407) 合并为 `8363054ddbdcca889264399f775988e0b91abfee`；前端 [#27](https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/27) 合并为 `96e803eac693da467010a30038c474feacac3bf1`；[最终证据表的 Final C0 outcome][ui26-final] 记录候选接受及六项候选 CI 通过。 | 保留原报告对真实模型、隔离运行、fixture、外部效果和生产的区分。不因报告前文的历史 pending 或保留的失败记录否定最终接受结论，也不把失败改成 PASS。 |
| Persona runtime / `mimi_tavern` | 已有实现 + `ACCEPTED_SCOPE` + `DEPLOYMENT_RECORDED` | [2026-09-25 专项验收][persona-runtime] 记录 runtime 不变量、请求装配、临时 home/回滚及三窗口只读冒烟；记录部署版本 `fc4967a`。 | 这是具名旧版本的有效专项证据，不是对 2026-10-28 所有线上场景的重新测试。人物运行机制与人物内容版本分开。 |
| Persona 内容 v2 | PR 未合并 + `DEPLOYMENT_RECORDED` + `REPO_LIVE_DRIFT` | [#380](https://github.com/mor765504-gif/assisthub/pull/380) 当前 open；[v2 报告][persona-v2] 记录 2026-10-25 18:21 +08 在四个 profile 加载 `mimi-persona-v2-20261025`，并记录六题盲测。 | main 的 card 含尚未上线段落，线上含仓库没有的示例/选用差异。不得从 main 重建后直接覆盖线上；本次未登录 VPS 复读。手机端品味验收与加载成功不是同一结论。 |
| 上下文装配与 Core 记忆 | 已有实现；U05 为 UI26 `ACCEPTED_SCOPE` 的一部分 | [mimi_tavern 源码][context-engine]、[mimi_memory 接口与行为][memory-readme]；[UI26 U05][ui26-final] 记录记忆恢复、撤回后下一次请求不注入等断言。 | 源码能力、主机启用配置、实际请求载荷、体验评估分别取证。2,000 字符是记忆提示块预算，不是总上下文窗口。未实现的可选 hook 不等于整个上下文系统缺失。 |
| Hermes 搜索策略 v1 | 代码集成见 [PR #453](https://github.com/mor765504-gif/assisthub/pull/453)；`DEPLOYMENT_RECORDED` + 桌面后台单题 `ACCEPTED_SCOPE` | 实现 `c6f79ed` 已装 VPS default；[接入核对](../../deploy/hermes/plugins/mimi_search_strategy/README.md#2026-11-03-接入核对与生产进程后续记录)保留原生桌面策略输入、2 次搜索及 2 次提取成功证据，并关联 2026-11-03 01:03 +08 生产新 PID `1787235`、启用列表仍含该插件的原始读回。 | 后续 gateway 已重启，不重复安装/刷新。生产 gateway 搜索请求尚未单独取证；首次 CLI 7 次拒绝及 4 引用仅 2 正文提取的边界保留。此轮只读后续记录并集成代码，不改模型/provider/人物/记忆/权限，不宣称全面搜索质量提升。 |
| 零访问隐私网关 | `DESIGN_ONLY` | [Issue #411](https://github.com/mor765504-gif/assisthub/issues/411)：客户自付 Token，Harness 统一隐私路径，中心网关运营方不可读的目标。 | 不宣称已实现 TEE、端到端零访问或生产部署；普通 API 脱敏与全链路零访问不混同。 |
| D0.3 supervisor 测试夹具 | `ACCEPTED_SCOPE`（本地候选） | [Mac fixture 263](../reports/d03-20261029/MAC-SUPERVISOR-FIXTURE-263.md)：同 token 调和并拒绝 UNKNOWN 发布；C0 定向 22 项通过，exit 0。 | 只修改测试夹具；生产 supervisor、CI 延迟根因、远端检查和合并状态分别核对。 |
| 代理/VPN 修复与容量调度 | `DEPLOYMENT_RECORDED` + 部分验收（2026-11-02） | [现场记录](../reports/2026-11-02-vpn-recovery.md)：真实区域模板与u1订阅补域名、netlog部署；Mac刷新保留分流，Codex真实请求通过。 | Claude账户限制未解除；全局容量/其他设备/VPS完整模型业务未验收；GitHub集成与部署分别核对。 |
| VPS 当前整体状态 | 本次现场状态 `UNVERIFIED` | 具名部署报告、[SERVER_STATE](../SERVER_STATE.md) 和 `state/vps` 是各自带日期的证据源。 | 本页没有执行现场探测。不能从 main、PR 状态或文档日期推断现在运行的所有服务版本。 |

### 已验收结果如何延续

读取 UI26 最终证据表时，必须读到 **Final C0 outcome**，不能只摘“at reconciliation time ... pending”。后端/前端 PR 正文里保留的 “main integration remains pending” 也不能覆盖 GitHub `merged=true` 的实际状态。

最终证据仍保留整轮 live browser 超时、Mac 全套 host-context 问题等原始结果。应报告“已接受的候选 + 明确保留的原始边界”，而非将局部失败扩大成整个产品未验收。个人账户/库/registry 绑定与数值阈值是报告列明的后续配置，不据此重新判定工程未完成。

本页不复制 36 项的第二份验收清单，也不新增一轮全产品门禁。需要重新测试时，必须指出改变的代码、配置、接口、环境或新的反例，以及它具体使哪一项既有证据失效；只处理受影响范围。

## 本轮关注点，不是新的施工授权

2026-10-28 用户明确将注意力放在 **persona 与上下文管理**，并要求先统一仓库状态。讨论从已经验收的基线开始，不退回“重新建立 Agent 基础功能”。

- Persona：使用正确的人物内容版本，区分 runtime 验收、用户盲测、部署加载与现场体验。先确认 v2 的 repo/live 差异，不自动合并 #380，不自动部署。
- 上下文：区分人格装配、对话压缩、Core 长期记忆注入和显式回读。关于相关性排序、示例触发、人格漂移的推论是**待核实的优化假设**，没有复现证据前不登记成已确认故障或必做重构。
- 隐私：按 #411 保留中心化隐私服务与 BYOK 方向；实验和实现需单独明确范围，不因记录设想而声称安全已经实现。

## 后续读仓库的固定方法

1. 先读本页并查看相关主分支/PR 当前指针。先确定用户问的是集成代码、已验收候选、部署版本，还是体验；不要混成一个“现在”。
2. 沿本页指向的源码、最终结论与部署记录读取，使用明确的 `repo + ref/commit + path`。搜索只负责定位，片段不能替代完整结论；文件名日期不替代 Git 状态。
3. 对“功能不存在/尚未验收”的判断，先排查已合并 PR、最终证据和既有运行链。没有找到只能写“本次未找到”；不据此要求重做。
4. 不把本次阅读旧报告说成新跑测试；不把主分支内容当现场文件；不把用户提的担心或助手的优化建议自动变成缺陷。
5. 冲突按事实种类回到权威源：合并查 GitHub，验收查固定版本最终结论，部署查具名环境/时间回执，用户偏好查其决定与对应版本。冲突未解时分别保留，不挑最乐观或最悲观的一条拼起来。
6. 结论至少写清“对象/版本、已知状态、证据、未核实范围”。旧证据有新适用理由时说明继承范围，不改标成当前版本重测。

## 更新规则

相关变更的 owner/C0 在原交付记录上更新证据，并同步本页受影响行：记录对象版本、状态、来源和观测日期。运行期间的计数、进程状态及任务尝试仍写原账本，不复制到本页。新分析不能无证据降级已接受状态，也不能凭“代码存在”升级成生产验收。

文档索引更新只需检查差异、链接、锚点与写入范围，不运行未受影响的产品测试，不更新历史全仓校验和，不触发部署。

## 既有工程入口与历史兼容

### D0.2 disposition (2026-10-18)

原 D0.2 R1–R7/I0 队列于 2026-10-12 退役；vNext18 自 2026-10-18 承接尚未完成的能力，保留已合入成果，不机械重开旧 PR。稳定范围见 [vNext18 CONTROL](../plans/2026-10-18-vnext18/CONTROL.md)，原运行账本位于 `codex/vnext18-c0-20261018:work/vnext18/STATE.json`。本次不重判该 run 的阶段，不用旧 CANDIDATE / PRODUCT CODE NOT STARTED 文案覆盖后续成果。

### vNext18 (2026-10-18 起)

上面的稳定计划与原账本继续承担各自职责。本页不另建运行账本，不启动或停止现有任务。工程模型、推理强度、服务档位与接续按 [AGENTS 工程路由](../../AGENTS.md#routing-recovery-and-continuity) 的动态指定规则，不沿用历史固定角色型号。

### 9. Carried over from the 2026-09-29 programme

[原有常设决定与当时验收项的完整固定版本][legacy-carried] 保留在原提交和原相对路径。仍适用的单写入者、授权、回执、数据保护和产品约束不因这次整理失效；旧模型指派服从上面的现行规则。旧条目中的“待验收”只描述原日期，必须与后续结果对照，不能自动转成今天的待办。

### 历史正文与其他入口

[整理前 NEXT 完整正文][legacy-next] 原样保存在固定 Git 提交中，相对链接仍按原位置解析。旧架构、Lark 卡、日历、Frugal、School、收敛工程等历史细节从这里追溯；不再把混合多个日期的旧正文直接当作当前状态。未列入本页不代表删除产品需求或取消已有授权。

长期约束见 [AGENTS](../../AGENTS.md)、[AGENTS 写集与集成](../../AGENTS.md#ownership-implementation-and-integration)、[LEAN_CORE](../architecture/LEAN_CORE.md)；完整需求仍见 [CAPABILITY_COVERAGE](../architecture/CAPABILITY_COVERAGE.md)。尚未落地方案见 [plans 索引](../plans/README.md)。

方向类研究（工具清单、方向复盘、竞品对照、架构线）归档在 [reports 索引](../reports/README.md)：只放分析，不构成状态结论，与 `docs/architecture/` 冲突时以后者为准。

## 本次文档归一的验证与回滚

写入范围：`README.md`、`AGENTS.md`、本页。只统一状态入口、版本标识和读取规则；不改代码、人物、配置、原始验收报告或任何运行账本。历史正文通过固定版本保留。验证范围为文档差异/链接/锚点及 GitHub 回读；不声称执行新产品测试或生产检查。

回滚只撤销本次文档提交，不回滚产品版本，不恢复任何旧生产配置。

[ui26-final]: https://github.com/mor765504-gif/mimi-ui-integration-lab/blob/a65ac10efce1c0e2d7f2316666d7db52c550378d/work/ui26/evidence/final-candidate-acceptance-20261027.md
[persona-runtime]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/persona/evals/REPORT-2026-09-25.md
[persona-v2]: https://github.com/mor765504-gif/assisthub/blob/dfc23130694e13ba531989583f3205d4a564e94e/deploy/hermes/persona/evals/REPORT-2026-10-25-v2.md
[context-engine]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/plugins/mimi_tavern/engine.py
[memory-readme]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/plugins/mimi_memory/README.md
[legacy-next]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/docs/program/NEXT.md
[legacy-carried]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/docs/program/NEXT.md#9-carried-over-from-the-2026-09-29-programme

