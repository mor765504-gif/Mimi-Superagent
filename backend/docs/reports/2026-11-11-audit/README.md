# 2026-11-11 当前状态核查证据

动态工作状态只维护于 [NEXT](../../program/NEXT.md)。本目录保存本轮固定时点的库存与验证证据，不建立第二份任务总账。

## 基线与库存

- assisthub main：`e077d0644d9f2799acceea949af7212e897ad87c`；Mimi 发布 main：`98a9891f5f13b29a059440ec1187698775dd95d2`；原 RC：`1dd86db66894ecabcd518be1e5cb1aac8d9fc462`；MGRS main：`d51d793`。
- 本轮局部组合：`77c853f1431313cc2ff2ce30682c0c1eb82b896f`，组合 PR17 context/skills 与 PR19 approval runtime。仍需修复下列验收失败，不是已发布版本。
- [仓库索引](repository-index.json)完整枚举所检查克隆登记的工作树、本地引用、远端分支与开放 PR。远端分支分别259/19/1；工作树9/76/1。未在本机登记的远程工作目录不在已核实范围。旧工作区路径不存在；本轮在当前用户实际目录内创建隔离工作树，没有覆盖旧目录。
- [文件覆盖](coverage.json)分别列出12211/5504/30个Git受控文件及blob。库存枚举不是内容审阅；未检查的文件明确保留。历史快照、导入项目、原生测试夹具的分类只是初步来源标签，需继续核查许可证和实际归属。生成文件与第三方源不能因目录名自动视为已审阅。

## 实际组合验证，未通过

Python3.12.16，Hermes固定`c07501ec411b5364e5b12b7258c25a6a4c758545`，隔离环境。

- context workflow18文件：256 passed、85 subtests、无skip。
- execution workflow13文件（启用实际源码接缝）：129 passed、1 failed、4 skipped、4 subtests。
- 两组在同一pytest进程：385 passed、1 failed、4 skipped、89 subtests；范围重叠，不累计为全产品覆盖。
- 安装6项：4 passed、2 failed。
- 失败原因：本轮冲突合并将实际561 app + 7 profile =568误写为569；安装独立白名单遗漏5个app叶及1个profile副本；基线已有`enterprise_cases`但安装原生流仍断言3项操作。已分配修复，保留精确集合校验及失败记录。
- 4项skip需要prepared kernel fixture；另6项旧approval源夹具缺失、5项persona缺requests的环境分类独立保留，未算通过。短TMPDIR解决的Unix socket长度问题已有重跑，不是产品性能改善。

## 线上只读核查与实际官方调用

2026-11-10 17:41 UTC（北京时间11月11日01:41），既有SSH凭据及严格host校验成功。gateway为active/running，进程自11月10日16:34:55+08启动。实际源码目录无可读Git HEAD，不伪造整套部署提交号。

默认主模型与delegation均为`deepseek-official/deepseek-flash`，端点`https://api.deepseek.com/v1`，既有`DEEPSEEK_API_KEY`非空，值未写入证据。三个具名安装文件与PR19一致：approval_runtime、native_bridge及旧runtime；新PR17结果消费runtime尚不匹配。文件相等不单独证明进程加载状态。

[实际安装模块官方API A→C](installed-official-canary.json)：隔离home运行既有deploy-check脚本，真实DeepSeek主控提交A/C，两任务SATISFIED且verified，C在A后自动运行，driver exit0，provider_mocked=false。该结果不覆盖生产网页/API收单、新组合部署、完整内核恢复或其他profile。未重启生产gateway，未改生产配置。

ai-daily/link-intake/maint仍使用dsh-free，frugal使用workbuddy-local，wecom-office使用mimi-router；来源/显式例外尚需核实。不能把默认主控通过升级成全部profile迁移完成。Mac工作流runner离线，但直接既有SSH可用；Linux runner online。

## 调度与协调

当前主机没有`~/.control-plane/VNEXT_RULES.md`或默认dispatch入口；仓内已发现vNext原型与保全调度实现。复用此前工作区已有dispatch.sh进行本轮无头Sol派工，实际进程、日志和结果均回读；没有新建调度框架。旧D03回执和旧deadline不充当本轮执行证明。Grok Bot应用进程存在不证明协调链已接通；另有用户授权的定期协调会话通过桌面对话渠道发来询问，本总控已回报真实进展。二者身份尚未等同。

## 尚未完成

全量内容审阅、全部未上线方案处置、canonical源码回流、发布布局收敛、旧指导替换、全部provider迁移、目标候选部署和生产用户路径均继续执行。没有完成声明；无需要用户解除的全局阻塞。原始日志/私有运行态保留在Git外，公开MGRS仅同步可公开摘要。

## 同日后续实际集成与验证

- 产品窄修复`31fd6f7567b20a69a03cfb9bbbd600b3f8d6f311`通过本地386测试、89 subtests、4 prepared-kernel skips，以及完整安装6项。远端[PR20](https://github.com/mor765504-gif/Mimi-Superagent/pull/20)的context、paired-source和Linux3.11/3.13、macOS3.13五项检查全部通过，正常合入原RC为`533c2fc2d19db8306e46e74630c7fda428327ee3`。PR17/19已被该集成包含并在GitHub显示MERGED；发布main及生产新组合未更新。
- canonical后端270文件集成提交`3ad762278e002662c77991df3c0da4df1316bda8`。8处双方变化保留schema42、source-only逻辑与原子授权操作；其余1739个后端叶不变。最初7项extract失败明确由漏回流的AST清单解析/公共builder例外引起，实际补入原脚本后13项通过，再跑组合420 passed、251 subtests、4 skipped。supplemental80 passed、9 subtests、6缺C3组合夹具的skip按原范围保留。
- 前端2124文件迁入提交`21ec5945`，原独立前端main等于原导入base，未丢其main独有差量。模式/字节映射保全；20个路径适配变化按真实source/paired布局检查。基础12 Node/10 Python通过，扩展329/333、App/Core33/36，旧schema、重复DDL、权限类型与固定producer缺口仍处理。源码路径启动Core+App通过不等于这些失败关闭。原历史patch文件的空白字节保留，新增适配相对原前端树diff check通过；没有篡改历史补丁以制造全新增树空白检查通过。
- 完整prepared-kernel验收在固定产品31fd源上实跑4项、零skip：2通过、2失败。源码HTTPfixture漏private setup marker；安装后组织观察器误用ExecutorRouter.bridge，是真实装配缺陷。此发现不被前述单元/CI绿灯覆盖。修复已分包进行，尚未称完整内核通过。
- 补充原生审批6项与Persona5项在真实固定源码和完整依赖下以独立进程全部通过；最初同进程模块double污染保留为夹具问题。真实provider只由前述隔离官方A→C回执支持，受控模型夹具不计官方调用。
- [MGRS PR1](https://github.com/mor765504-gif/MGRS/pull/1)已合入公开main为`6e9d634e55b00dba2bcef4a2055d775a3ccb069b`：9文档变更，7图渲染/406链接检查通过，公开内容语义核查不含私有配置/原始会话。本文仍为私有工程证据。

上述源码集成提交已推送到实验仓`integration/mimi-source-20261111`，尚未合入其main。官方新安装默认迁移、目标候选完整安装/生产关键路径、发布工具与全部指导清理继续执行。原完整目标保持，未标记完成。

## 后续审计与真实产物检查

当前完整动态事实以 [NEXT](../../program/NEXT.md#current-20261111) 为准；下面固定报告按各自源SHA、内容范围及保留的失败解释。

- [Core审阅与八项反例](core-audit.md)、[逐文件覆盖](core-audit.json)：182个限定生产文件关闭，机场数据使用完整结构/出处检查；不是全部Core测试内容或当前修复物的自动验收。
- [运行时/工坊审阅](runtime-audit.md)、[逐文件覆盖](runtime-audit.json)：原native父仓SHA误认已明确撤回；按实际Git对象/官方archive更正。不要把旧错误段当最新identity。
- [计划处置](proposals-audit.md)、[逐文件覆盖](proposals-audit.json)：103份计划及登记架构材料全文核对，保留112项原始要求，GenUI被确认为已采用而非可选优化。
- 真实Git固定2f43328c无policy override导出2686文件，源验证2683；Root在产物外实际执行116模块导入、HTTP边界、任务/目标幂等、撤权、DB重开，以及561文件11步离线CLI，均通过。全产品/新部署/真实provider仍分开，不提升其SEALED_UNAPPROVED范围。
- VPS磁盘事件：仅删除3个具名已结束job的可重建克隆，保留主checkout/生产数据/备份与失败证据；实际空间回升，两个服务UID文件写入/fsync/读回/删除通过，Core quick_check=ok。新的Linux CI工作流已实际留下removed_owned_source回执，两个目录回读不存在。
- GenUI当前D反例：六组完整流负载性能未通过（含一次事件覆盖等待超时），另生成期Slider缺定位导致DOM变值而draft不变。均继续修复，相关功能/速度不报已接受或上线。

CORE07/08 后续修复 `ccaa961c` 已推送：保留课表 event_id、request_key 和 tracking/history，显式重建提升版本使旧处理标记失效；MCP 非对象 JSON 返回结构化错误并继续处理下一请求。源码81项、安装73项及C0公共命令/FK/重开读回通过；八项旧SQL片段依赖的安装测试未覆盖，未冒充全部安装测试通过。上述修复晚于2f43328c产物，不将旧产物结果归给新提交。

## 04:45 后续固定范围

[适配器](adapters-audit.md)、[交付链](delivery-audit.md)、[前端](frontend-audit.md)及对应JSON保留不完整覆盖与实际新反例。它们是各自固定源码的审阅报告，不是最新施工树的整体验收。[c3实际产物、VPS快照迁移及hosted CI](candidate-c3-observations.json)分开记录。GenUI旧六组性能失败已由更后精确快照的延迟PASS继承替代该性能子结论；新帧内重复patch与正常入口409仍FAIL，整体未完成。
