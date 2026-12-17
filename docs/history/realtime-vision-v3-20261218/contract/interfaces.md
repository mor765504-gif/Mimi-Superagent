# 135 项受控接口核对

[合同与原签名](../../../plans/Mimi-V3-f6b5b5d-Agent-Prompt.md)按原表顺序编号，旧行号指 f6b5b5d。候选行号链接到实际实现。状态按声明和函数体文本对照，包含调用方接线调整，不能代替运行验证。调用关系保留合同给出的主链，新增调用见下方。

| 序 | 基准位置 | 候选 | 处理 | 当前声明 | 调用关系 | 检查 |
|---|---|---|---|---|---|---|
| 1 | Controls.swift L61 `sessionEnvironment` | [L61](../../../../mac/Realtime/Controls.swift#L61) | 原样保留 | 签名不变 | begin→RTProduct | F04 |
| 2 | Controls.swift L389 `begin` | [L389](../../../../mac/Realtime/Controls.swift#L389) | 原样保留 | 签名不变 | startText/startVoice→RTProduct、audit.record | F01、F13 |
| 3 | Controls.swift L50 `exportAudit` | [L50](../../../../mac/Realtime/Controls.swift#L50) | 原样保留 | 签名不变 | 导出按钮→audit.data | F13 |
| 4 | Product.swift L26 `init` | [L26](../../../../mac/Realtime/Product.swift#L26) | 实现调整 | 签名不变 | Controls.begin→RTIngress、RTSurface、RTModel、RTRuntime | F04、F09 |
| 5 | Product.swift L73 `start` | [L73](../../../../mac/Realtime/Product.swift#L73) | 原样保留 | 签名不变 | Controls.begin→runtime.start | F14 |
| 6 | Product.swift L83 `intent` | [L83](../../../../mac/Realtime/Product.swift#L83) | 原样保留 | 签名不变 | RTVoice.update→runtime.updateIntent | F12 |
| 7 | Model.swift L656 `init` | [L672](../../../../mac/Realtime/Model.swift#L672) | 实现调整 | 签名不变 | Product.init→RTIngress、RTWire | F01、F04 |
| 8 | Model.swift L860 `recurring` | — | 移除 | — | highBody、decide→正则 | F01 |
| 9 | Model.swift L864 `highBody` | [L882](../../../../mac/Realtime/Model.swift#L882) | 实现调整 | 签名不变 | makeRequest→RTToolStream.tools、planTool | F01 |
| 10 | Model.swift L717 `makeRequest` | [L734](../../../../mac/Realtime/Model.swift#L734) | 原样保留 | 签名不变 | decide、另一重载→highBody | F01、F03 |
| 11 | Model.swift L798 `flow` | [L815](../../../../mac/Realtime/Model.swift#L815) | 原样保留 | 签名不变 | HighLoop.launch→decide、sink | F03、F11 |
| 12 | Model.swift L969 `decide` | [L986](../../../../mac/Realtime/Model.swift#L986) | 实现调整 | 签名不变 | flow、旧调度器→ingress.prepare、mapped、RTResponse | F01、F03、F04 |
| 13 | Model.swift L996 `mapped` | [L1013](../../../../mac/Realtime/Model.swift#L1013) | 实现调整 | 签名不变 | items.deliver、decide 终包→sourcePoint | F02、F06 |
| 14 | Model.swift L78 `decode` | [L77](../../../../mac/Realtime/Model.swift#L77) | 实现调整 | 签名不变 | receive、finish→plan、RTToolStream.decode | F01、F02 |
| 15 | Model.swift L99 `receive` | [L96](../../../../mac/Realtime/Model.swift#L96) | 原样保留 | 签名不变 | RTActionStream.feed→decode、deliver | F03 |
| 16 | Model.swift L126 `finish` | [L123](../../../../mac/Realtime/Model.swift#L123) | 原样保留 | 签名不变 | RTActionStream.feed→decode、序列化 | F03 |
| 17 | Model.swift L210 `feed` | [L207](../../../../mac/Realtime/Model.swift#L207) | 实现调整 | 签名不变 | RTResponse.urlSession→items.receive/finish | F03、F14 |
| 18 | Model.swift L522 `urlSession` | [L524](../../../../mac/Realtime/Model.swift#L524) | 实现调整 | 签名不变 | URLSession→stream.feed、resolve/fail | F03、F14 |
| 19 | Model.swift L571 `urlSession` | [L574](../../../../mac/Realtime/Model.swift#L574) | 原样保留 | 签名不变 | URLSession→stream.finish、report.finish | F03、F14 |
| 20 | Model.swift L621 `noteReceipt` | [L637](../../../../mac/Realtime/Model.swift#L637) | 实现调整 | 签名不变 | HighLoop.receipt→pendingEffects | F03、F12 |
| 21 | Model.swift L821 `commit` | [L838](../../../../mac/Realtime/Model.swift#L838) | 实现调整 | 签名不变 | HighLoop.reconcile→pendingEffects、turns | F03 |
| 22 | Model.swift L687 `cancel` | [L703](../../../../mac/Realtime/Model.swift#L703) | 实现调整 | 签名不变 | finishDrain、deinit→session、ingress | F14 |
| 23 | ToolCalls.swift L22 `init` | [L27](../../../../mac/Realtime/ToolCalls.swift#L27) | 原样保留 | 签名不变 | 普通工具、plan→RTCommand | F02 |
| 24 | ToolCalls.swift L159 `planTool` | [L164](../../../../mac/Realtime/ToolCalls.swift#L164) | 实现调整 | 签名不变 | highBody→predicateSchema、原 expected schema | F01、F02 |
| 25 | ToolCalls.swift L178 `plan` | [L192](../../../../mac/Realtime/ToolCalls.swift#L192) | 实现调整 | 签名不变 | RTResponseItems.decode→parsePredicate、parse、拓扑验证 | F02 |
| 26 | ToolCalls.swift L312 `command` | [L368](../../../../mac/Realtime/ToolCalls.swift#L368) | 原样保留 | 签名不变 | finish→RTCommand | F02、F12 |
| 27 | ToolCalls.swift L338 `decode` | [L394](../../../../mac/Realtime/ToolCalls.swift#L394) | 原样保留 | 签名不变 | RTResponseItems.decode→finish | F01、F02 |
| 28 | ToolCalls.swift L378 `feed` | [L434](../../../../mac/Realtime/ToolCalls.swift#L434) | 原样保留 | 签名不变 | 旧协议流→finish | F12 |
| 29 | Intent.swift L44 `parse` | [L65](../../../../mac/Realtime/Intent.swift#L65) | 原样保留 | 签名不变 | plan、parsePredicate→JSONDecoder、interval | F02 |
| 30 | Ingress.swift L52 `init` | [L53](../../../../mac/Realtime/Ingress.swift#L53) | 迁移 | `init(environment: [String: String], exactFullFrameReuse: Bool = false)` | Product.init、Model.init→配置 | F04 |
| 31 | Ingress.swift L63 `offer` | [L65](../../../../mac/Realtime/Ingress.swift#L65) | 原样保留 | 签名不变 | PersistentVisionState.accept→consume | F04 |
| 32 | Ingress.swift L90 `prepare` | [L92](../../../../mac/Realtime/Ingress.swift#L92) | 原样保留 | 签名不变 | RTModel.decide→process | F04 |
| 33 | Ingress.swift L116 `process` | [L118](../../../../mac/Realtime/Ingress.swift#L118) | 实现调整 | 签名不变 | consume、prepare→exactlyMatches、encode | F04 |
| 34 | Ingress.swift L23 `sourcePoint` | [L23](../../../../mac/Realtime/Ingress.swift#L23) | 原样保留 | 签名不变 | decide.mapped→编码首图 rect | F04、F06 |
| 35 | TaskContext.swift L44 `offer` | [L156](../../../../mac/Realtime/TaskContext.swift#L156) | 原样保留 | 签名不变 | track、prepareCandidates、prepareSpatial→compute、consume | F08、F09 |
| 36 | TaskContext.swift L91 `parents` | [L204](../../../../mac/Realtime/TaskContext.swift#L204) | 原样保留 | 签名不变 | ready、submit→after | F02、F11 |
| 37 | TaskContext.swift L92 `ready` | [L205](../../../../mac/Realtime/TaskContext.swift#L205) | 实现调整 | 签名不变 | progress、prepareCandidates→parents | F08、F11 |
| 38 | TaskContext.swift L130 `compute` | [L246](../../../../mac/Realtime/TaskContext.swift#L246) | 迁移 | `func compute() -> RTDetection` | track、prepareCandidates→adapter.detect | F05 |
| 39 | TaskContext.swift L167 `update` | [L327](../../../../mac/Realtime/TaskContext.swift#L327) | 迁移 | `func update(_ detection:RTDetection, on frame:RTFrame, instanceID:Int?, adapterToken:UUID)` | tracked、progress→registry 快照 | F05、F07、F09 |
| 40 | TaskContext.swift L180 `reset` | [L337](../../../../mac/Realtime/TaskContext.swift#L337) | 实现调整 | 签名不变 | releaseStep、accept、clearPlan→epoch | F07、F08 |
| 41 | TaskContext.swift L213 `accept` | [L372](../../../../mac/Realtime/TaskContext.swift#L372) | 原样保留 | 签名不变 | Runtime.observe→registry.reset、encoding.offer | F04、F09 |
| 42 | TaskContext.swift L226 `stop` | [L385](../../../../mac/Realtime/TaskContext.swift#L385) | 原样保留 | 签名不变 | Runtime.stop→encoding.cancel、tracking.close、spatial.close | F14 |
| 43 | TaskContext.swift L279 `resetCandidates` | [L460](../../../../mac/Realtime/TaskContext.swift#L460) | 原样保留 | 签名不变 | clearPlan→candidate.work.close | F11 |
| 44 | TaskContext.swift L285 `clearPlan` | [L466](../../../../mac/Realtime/TaskContext.swift#L466) | 实现调整 | 签名不变 | intent、geometryChanged、stop→resetCandidates、registry.reset | F11、F14 |
| 45 | TaskContext.swift L297 `ledger` | [L479](../../../../mac/Realtime/TaskContext.swift#L479) | 实现调整 | 签名不变 | HighLoop.launch→history | F11、F13 |
| 46 | RegionBinding.swift L62 `init` | [L62](../../../../mac/Realtime/RegionBinding.swift#L62) | 原样保留 | 签名不变 | Product.bindRule→windowAt、scope | F02、F05 |
| 47 | RegionBinding.swift L85 `adapter` | [L85](../../../../mac/Realtime/RegionBinding.swift#L85) | 实现调整 | 签名不变 | Product.bindRule→detect、observesLayers、clickScope | F05、F09 |
| 48 | RegionBinding.swift L100 `update` | [L99](../../../../mac/Realtime/RegionBinding.swift#L99) | 原样保留 | 签名不变 | detect→withBGRA、memcmp | F05 |
| 49 | RegionBinding.swift L152 `components` | [L151](../../../../mac/Realtime/RegionBinding.swift#L151) | 实现调整 | 签名不变 | detect→add、qualifies | F05、F06 |
| 50 | RegionBinding.swift L25 `qualifies` | [L25](../../../../mac/Realtime/RegionBinding.swift#L25) | 原样保留 | 签名不变 | components→inside | F05 |
| 51 | RegionBinding.swift L34 `hasHole` | [L34](../../../../mac/Realtime/RegionBinding.swift#L34) | 原样保留 | 签名不变 | detect 双区→背景遍历 | F06 |
| 52 | RegionBinding.swift L185 `detect` | [L184](../../../../mac/Realtime/RegionBinding.swift#L184) | 实现调整 | 签名不变 | adapter.detect→update、components、Mask、Pair | F05、F06 |
| 53 | VisualBinding.swift L8 `make` | [L8](../../../../mac/Realtime/VisualBinding.swift#L8) | 实现调整 | 签名不变 | Product.bindVisual→withBGRA、windowAt、clickScope | F05、F06 |
| 54 | NamedButton.swift L13 `attr` | [L13](../../../../mac/Realtime/NamedButton.swift#L13) | 原样保留 | 签名不变 | rect、validate 等→AXUIElementCopyAttributeValue | F05 |
| 55 | NamedButton.swift L33 `matches` | [L38](../../../../mac/Realtime/NamedButton.swift#L38) | 实现调整 | 签名不变 | validate→attr | F05 |
| 56 | NamedButton.swift L43 `focused` | [L46](../../../../mac/Realtime/NamedButton.swift#L46) | 原样保留 | 签名不变 | unique、validate→rect | F05 |
| 57 | NamedButton.swift L50 `unique` | [L126](../../../../mac/Realtime/NamedButton.swift#L126) | 迁移 | `private func unique(_ frame: RTFrame) -> Match` | adapter.detect、validate→focused、readAttr、rect | F05 |
| 58 | NamedButton.swift L71 `validate` | [L150](../../../../mac/Realtime/NamedButton.swift#L150) | 实现调整 | 签名不变 | drive、verify、postBound→unique、AX 命中 | F05、F09 |
| 59 | NamedButton.swift L85 `adapter` | [L166](../../../../mac/Realtime/NamedButton.swift#L166) | 实现调整 | 签名不变 | Product.bind、Controls.begin→unique、validate | F05、F06 |
| 60 | SpatialSolver.swift L22 `init` | [L22](../../../../mac/Realtime/SpatialSolver.swift#L22) | 原样保留 | 签名不变 | RTSpatialJob.compute→Grid | F06 |
| 61 | SpatialSolver.swift L31 `project` | [L31](../../../../mac/Realtime/SpatialSolver.swift#L31) | 原样保留 | 签名不变 | solve→axis | F06 |
| 62 | SpatialSolver.swift L47 `contains` | [L47](../../../../mac/Realtime/SpatialSolver.swift#L47) | 原样保留 | 签名不变 | solve、RTSpatialJob.compute→pixels | F06 |
| 63 | SpatialSolver.swift L70 `solve` | [L70](../../../../mac/Realtime/SpatialSolver.swift#L70) | 原样保留 | 签名不变 | RTSpatialJob.compute、SpatialProbe→verticalEDT、Grid.project | F06 |
| 64 | SpatialSolver.swift L169 `verticalEDT` | [L169](../../../../mac/Realtime/SpatialSolver.swift#L169) | 原样保留 | 签名不变 | solve→列距离变换 | F06 |
| 65 | HighLoop.swift L21 `revokeLocal` | [L23](../../../../mac/Realtime/HighLoop.swift#L23) | 原样保留 | 签名不变 | intent、tracked、releaseStep→approval.cancel | F09 |
| 66 | HighLoop.swift L101 `changed` | [L118](../../../../mac/Realtime/HighLoop.swift#L118) | 实现调整 | 签名不变 | observe、advance、observeFeedback→agrees、changed | F10、F12 |
| 67 | HighLoop.swift L143 `init` | [L161](../../../../mac/Realtime/HighLoop.swift#L161) | 迁移 | `init( model: RTModel, task: PersistentTaskContext, emit: @escaping ([String: Any]) -> Void, current: @escaping (RTFrame) -> Bool, currentEvidence: @escaping (RTFrame, CGRect) -> Bool, drain: @escaping () -> Void, watch: @escaping (RTFrame?) -> Void, claim: @escaping (RTFrame) -> Bool, register: @escaping (Int, Int, Int) -> Void, settled: @escaping () -> Void, end: @escaping (String) -> Void )` | Runtime.live→现有回调 | F09 |
| 68 | HighLoop.swift L179 `dispatch` | [L201](../../../../mac/Realtime/HighLoop.swift#L201) | 实现调整 | 签名不变 | Runtime、工作回调、模型流、输入回调→事件路由 | F05、F11、F14 |
| 69 | HighLoop.swift L223 `event` | [L250](../../../../mac/Realtime/HighLoop.swift#L250) | 实现调整 | 签名不变 | log、report、tracked、solved→emit | F13 |
| 70 | HighLoop.swift L242 `report` | [L270](../../../../mac/Realtime/HighLoop.swift#L270) | 实现调整 | 签名不变 | drive、post、submit、receipt→event | F13 |
| 71 | HighLoop.swift L254 `owns` | [L293](../../../../mac/Realtime/HighLoop.swift#L293) | 实现调整 | 签名不变 | launch、dispatch、registerPlan→队列身份 | F11、F12 |
| 72 | HighLoop.swift L258 `discardSuccessor` | [L297](../../../../mac/Realtime/HighLoop.swift#L297) | 实现调整 | 签名不变 | observe、admit、invalidate→child.cancel | F10、F12 |
| 73 | HighLoop.swift L267 `invalidatePrediction` | [L307](../../../../mac/Realtime/HighLoop.swift#L307) | 实现调整 | 签名不变 | dispatch.conflict、observe、post→discardSuccessor、kick | F09、F12 |
| 74 | HighLoop.swift L280 `invalidate` | [L321](../../../../mac/Realtime/HighLoop.swift#L321) | 实现调整 | 签名不变 | intent、geometryChanged、stop→cancel、historyOnly | F11、F14 |
| 75 | HighLoop.swift L299 `intent` | [L352](../../../../mac/Realtime/HighLoop.swift#L352) | 实现调整 | 签名不变 | dispatch.revised→invalidate、track、kick | F10、F12 |
| 76 | HighLoop.swift L328 `observe` | [L390](../../../../mac/Realtime/HighLoop.swift#L390) | 实现调整 | 签名不变 | dispatch.frame→track、observeFeedback、kick | F08、F10 |
| 77 | HighLoop.swift L360 `observeFeedback` | [L426](../../../../mac/Realtime/HighLoop.swift#L426) | 实现调整 | 签名不变 | observe、conflict→resolveFeedback | F08、F12 |
| 78 | HighLoop.swift L368 `stop` | [L434](../../../../mac/Realtime/HighLoop.swift#L434) | 实现调整 | 签名不变 | dispatch.cancel→invalidate、clearPlan、retireFeedback | F14 |
| 79 | HighLoop.swift L380 `resolveFeedback` | [L447](../../../../mac/Realtime/HighLoop.swift#L447) | 原样保留 | 签名不变 | observeFeedback、receipt→history、report | F08 |
| 80 | HighLoop.swift L405 `launch` | [L472](../../../../mac/Realtime/HighLoop.swift#L472) | 迁移 | `@discardableResult private func launch(_ sample:RTFrame,need key:RTNeedKey,role:RequestRole, after parent:Batch? = nil,note:String? = nil) -> Bool` | advance→register、model.flow、dispatch | F10、F11 |
| 81 | HighLoop.swift L468 `fail` | [L564](../../../../mac/Realtime/HighLoop.swift#L564) | 实现调整 | 签名不变 | dispatch.failure、admit→end、discardSuccessor | F03、F11 |
| 82 | HighLoop.swift L483 `admit` | [L586](../../../../mac/Realtime/HighLoop.swift#L586) | 原样保留 | 签名不变 | dispatch.commands→queue、kick | F02、F11 |
| 83 | HighLoop.swift L505 `track` | [L607](../../../../mac/Realtime/HighLoop.swift#L607) | 实现调整 | 签名不变 | observe、intent→tracking.offer | F05、F09 |
| 84 | HighLoop.swift L523 `tracked` | [L617](../../../../mac/Realtime/HighLoop.swift#L617) | 迁移 | `private func tracked(_ work:RTTrackingJob,_ detection:RTDetection)` | dispatch.tracked→consumeDetection、registry.update、prepareSpatial | F05、F08 |
| 85 | HighLoop.swift L559 `targetLost` | [L699](../../../../mac/Realtime/HighLoop.swift#L699) | 迁移 | `private func targetLost(_ sample:RTFrame,reason:LossReason,step:Int?)` | tracked、solved、drive→reassess 或暂停 | F05、F10 |
| 86 | HighLoop.swift L593 `geometryChanged` | [L715](../../../../mac/Realtime/HighLoop.swift#L715) | 实现调整 | 签名不变 | dispatch.frame→surface.invalidatePending、clearPlan、invalidate | F09、F14 |
| 87 | HighLoop.swift L612 `prepareSpatial` | [L733](../../../../mac/Realtime/HighLoop.swift#L733) | 实现调整 | 签名不变 | tracked、progress、receipt、solved→spatial.offer、job.compute | F06、F09 |
| 88 | HighLoop.swift L618 `reusable` | [L738](../../../../mac/Realtime/HighLoop.swift#L738) | 迁移 | `func reusable(_ job:RTSpatialJob) -> Bool` | prepareSpatial→求解键 | F09 |
| 89 | HighLoop.swift L641 `solved` | [L757](../../../../mac/Realtime/HighLoop.swift#L757) | 迁移 | `private func solved(_ work:RTSpatialJob,_ point:RTPointResult?)` | dispatch.solved→prepareSpatial、event、kick | F06、F09 |
| 90 | HighLoop.swift L668 `registerPlan` | [L785](../../../../mac/Realtime/HighLoop.swift#L785) | 实现调整 | 签名不变 | advance→RTTaskPlan、SemanticIntent、reconcile、progress | F03、F07、F13 |
| 91 | HighLoop.swift L700 `reassess` | [L1016](../../../../mac/Realtime/HighLoop.swift#L1016) | 迁移 | `private func reassess(_ note:String,cause:Cause,step:Int?,on sample:RTFrame)` | progress、targetLost→登记需求、kick | F10、F11 |
| 92 | HighLoop.swift L713 `prepareCandidates` | [L830](../../../../mac/Realtime/HighLoop.swift#L830) | 实现调整 | 签名不变 | progress→bindRule、bindVisual、bind、work.offer | F05、F08 |
| 93 | HighLoop.swift L741 `releaseStep` | [L859](../../../../mac/Realtime/HighLoop.swift#L859) | 实现调整 | 签名不变 | targetLost、completeStep、progress→revokeLocal、registry.reset | F07、F08 |
| 94 | HighLoop.swift L751 `completeStep` | [L868](../../../../mac/Realtime/HighLoop.swift#L868) | 实现调整 | 签名不变 | progress→releaseStep、end 或 kick | F08、F11、F14 |
| 95 | HighLoop.swift L768 `progress` | [L905](../../../../mac/Realtime/HighLoop.swift#L905) | 实现调整 | 签名不变 | advance、registerPlan→prepareCandidates、completeStep、drive | F07、F08、F11 |
| 96 | HighLoop.swift L884 `eligible` | [L1139](../../../../mac/Realtime/HighLoop.swift#L1139) | 实现调整 | 签名不变 | drive→缓存、触发、授权核验 | F07、F09 |
| 97 | HighLoop.swift L908 `drive` | [L1160](../../../../mac/Realtime/HighLoop.swift#L1160) | 实现调整 | 签名不变 | progress→eligible、confirm、validate、submit | F06、F09 |
| 98 | HighLoop.swift L972 `kick` | [L1228](../../../../mac/Realtime/HighLoop.swift#L1228) | 原样保留 | 签名不变 | 多事件→drain、advance | F10 |
| 99 | HighLoop.swift L983 `advance` | [L1239](../../../../mac/Realtime/HighLoop.swift#L1239) | 实现调整 | 签名不变 | kick→progress、launch、reconcile、authorize | F10、F11、F12 |
| 100 | HighLoop.swift L1103 `park` | [L1359](../../../../mac/Realtime/HighLoop.swift#L1359) | 实现调整 | 签名不变 | advance→watch、kick | F10、F14 |
| 101 | HighLoop.swift L1112 `reconcile` | [L1369](../../../../mac/Realtime/HighLoop.swift#L1369) | 实现调整 | 签名不变 | registerPlan、advance→model.commit | F03、F11 |
| 102 | HighLoop.swift L1132 `independentWindow` | [L1390](../../../../mac/Realtime/HighLoop.swift#L1390) | 原样保留 | 签名不变 | advance、valid→clickScope、separate | F12 |
| 103 | HighLoop.swift L1153 `canSend` | [L1411](../../../../mac/Realtime/HighLoop.swift#L1411) | 原样保留 | 签名不变 | advance、post→clickScope、separate | F12 |
| 104 | HighLoop.swift L1171 `valid` | [L1429](../../../../mac/Realtime/HighLoop.swift#L1429) | 实现调整 | 签名不变 | authorize、post→independentWindow、agrees | F09、F12 |
| 105 | HighLoop.swift L1194 `authorize` | [L1452](../../../../mac/Realtime/HighLoop.swift#L1452) | 原样保留 | 签名不变 | advance→valid、confirm、post | F12 |
| 106 | HighLoop.swift L1225 `post` | [L1483](../../../../mac/Realtime/HighLoop.swift#L1483) | 原样保留 | 签名不变 | authorize→claim、submit | F06、F12 |
| 107 | HighLoop.swift L1265 `submit` | [L1523](../../../../mac/Realtime/HighLoop.swift#L1523) | 实现调整 | 签名不变 | drive、post→surface.postBound 或 post、history | F08、F09、F13 |
| 108 | HighLoop.swift L1330 `receipt` | [L1642](../../../../mac/Realtime/HighLoop.swift#L1642) | 实现调整 | 签名不变 | dispatch.receipt→model.noteReceipt、resolveFeedback、kick | F08、F12、F14 |
| 109 | Runtime.swift L21 `claim` | [L34](../../../../mac/Realtime/Runtime.swift#L34) | 原样保留 | 签名不变 | post→slot.prediction | F12 |
| 110 | Runtime.swift L31 `offer` | [L44](../../../../mac/Realtime/Runtime.swift#L44) | 实现调整 | 签名不变 | start 的 onFrame→帧槽 | F08、F09 |
| 111 | Runtime.swift L58 `current` | [L76](../../../../mac/Realtime/Runtime.swift#L76) | 原样保留 | 签名不变 | HighLoop.current→帧槽 | F09 |
| 112 | Runtime.swift L174 `init` | [L213](../../../../mac/Realtime/Runtime.swift#L213) | 实现调整 | 签名不变 | Product.init→PersistentTaskContext | F05、F09 |
| 113 | Runtime.swift L195 `finishDrain` | [L236](../../../../mac/Realtime/Runtime.swift#L236) | 实现调整 | 签名不变 | settled、stop、networkEvents→model.cancel、drained | F14 |
| 114 | Runtime.swift L205 `networkEvents` | [L249](../../../../mac/Realtime/Runtime.swift#L249) | 原样保留 | 签名不变 | register→model.setNetworkSink、record | F13 |
| 115 | Runtime.swift L223 `record` | [L267](../../../../mac/Realtime/Runtime.swift#L267) | 实现调整 | 签名不变 | networkEvents、stop→emit | F13 |
| 116 | Runtime.swift L258 `matchesVerb` | [L302](../../../../mac/Realtime/Runtime.swift#L302) | 实现调整 | 签名不变 | advance→intentKey | F12 |
| 117 | Runtime.swift L277 `updateIntent` | [L321](../../../../mac/Realtime/Runtime.swift#L321) | 原样保留 | 签名不变 | Product.intent→live.dispatch 或 V2 schedule | F12 |
| 118 | Runtime.swift L311 `start` | [L355](../../../../mac/Realtime/Runtime.swift#L355) | 原样保留 | 签名不变 | Product.start→surface.start、slot.offer | F04 |
| 119 | Runtime.swift L330 `stop` | [L374](../../../../mac/Realtime/Runtime.swift#L374) | 实现调整 | 签名不变 | Product.stop、live.end→slot.close、live.cancel、finishDrain | F13、F14 |
| 120 | Runtime.swift L369 `confirmEffect` | [L419](../../../../mac/Realtime/Runtime.swift#L419) | 实现调整 | 签名不变 | 独立确认方→history | F13 |
| 121 | Runtime.swift L377 `drainFrame` | [L430](../../../../mac/Realtime/Runtime.swift#L430) | 原样保留 | 签名不变 | start、HighLoop.drain→slot.takeBurst、observe | F09 |
| 122 | Runtime.swift L385 `observe` | [L438](../../../../mac/Realtime/Runtime.swift#L438) | 原样保留 | 签名不变 | drainFrame→vision.accept、live.dispatch 或 V2 | F04、F12 |
| 123 | Runtime.swift L437 `schedule` | [L490](../../../../mac/Realtime/Runtime.swift#L490) | 原样保留 | 签名不变 | 旧调度器→model.decide | F12 |
| 124 | Surface.swift L118 `sameGeometry` | [L118](../../../../mac/Realtime/Surface.swift#L118) | 原样保留 | 签名不变 | 捕获、检测、投递→几何比较 | F09 |
| 125 | Surface.swift L173 `agrees` | [L190](../../../../mac/Realtime/Surface.swift#L190) | 原样保留 | 签名不变 | 普通输入、反馈→matches | F05、F09 |
| 126 | Surface.swift L186 `changedRegion` | [L203](../../../../mac/Realtime/Surface.swift#L203) | 原样保留 | 签名不变 | Ingress 其他策略→matches | F04、F05 |
| 127 | Surface.swift L441 `accept` | [L470](../../../../mac/Realtime/Surface.swift#L470) | 原样保留 | 签名不变 | SCStream→pool.capture、mode.deliver、handler | F08 |
| 128 | Surface.swift L493 `observesLayers` | [L522](../../../../mac/Realtime/Surface.swift#L522) | 原样保留 | 签名不变 | Region.adapter→workspaceWindows | F05、F09 |
| 129 | Surface.swift L673 `clickScope` | [L702](../../../../mac/Realtime/Surface.swift#L702) | 原样保留 | 签名不变 | adapter.validate、independentWindow→foregroundWindow | F09、F12 |
| 130 | Surface.swift L693 `post` | [L722](../../../../mac/Realtime/Surface.swift#L722) | 实现调整 | 签名不变 | 普通 submit、V2→postImpl | F09、F12 |
| 131 | Surface.swift L839 `deliver` | [L901](../../../../mac/Realtime/Surface.swift#L901) | 实现调整 | 签名不变 | postImpl→accepts、物理事件 | F09 |
| 132 | Surface.swift L895 `plainClick` | [L964](../../../../mac/Realtime/Surface.swift#L964) | 迁移 | `private func plainClick(x: Int, y: Int, source: RTFrame, clickWindow: UInt32?, check: RTBoundCheck? = nil, completion: @escaping (RTBoundResult) -> Void) throws` | postImpl、旧坐标重载→CGEvent | F09 |
| 133 | SessionAudit.swift L24 `record` | [L106](../../../../mac/Realtime/SessionAudit.swift#L106) | 实现调整 | 签名不变 | Controls.begin→events | F13 |
| 134 | SessionAudit.swift L37 `data` | [L136](../../../../mac/Realtime/SessionAudit.swift#L136) | 实现调整 | 签名不变 | Controls.exportAudit→JSONSerialization | F13 |
| 135 | Optical.swift L12 `accept` | [L12](../../../../mac/Realtime/Optical.swift#L12) | 原样保留 | 签名不变 | Optical.ingest→按动作顺序输出 | F09、F13 |

## 新增声明和实际接线补充

- Model.highBody、decide、RTResponseItems.decode 移除词面判定。planTool 和 plan 使用 RTBindingKind、predicateSchema、parsePredicate、targetDescription、bindingKind。RTModel.commit 使用 CommitIdentity。noteReceipt 只增加已提交请求的迟到保护。请求档位由 requestedEffort 和网络标志记录。
- Product.init 与 Model.init 启用 V3 精确全图。Ingress.process、Runtime.currentEvidence、HighLoop 的准入和 Surface.validatedSnapshot 使用 exactlyMatches。RTFrameSlot.pin 经 task.pin 记录等待首包期间的 ROI 冲突，offer 维持原有最新槽语义。
- RTTrackingJob.compute → 三种 detect → RTDetection 和 RTMatchSummary → consumeDetection → acceptOccurrence、TargetRegistry.update。NamedButton.readAttr、typed、classify、descendants、summarize 分离读取失败和缺失。角色集共用。RegionBinding.components 增加并列稳定次序。
- registerPlan → issueNode、RTNode → RTTriggerToken、RTGap、RTProof。prepareSpatial → RTSpatialJob.compute → RTSpatialEvidence、RTPointResult、RTPointMethod。solved 与 prepareSpatial 调用 refreshed，保留 solveSeq。
- advance、pumpReview → need、launch → RTNeedKey、RTNeedState、Cause、RequestRole。review 通过 dispatch → applyReview，不进入普通授权。独立性由 independent 判断。wholeReview 只在图完成且无在途时恢复普通 owner。
- drive → authorizedNode、eligible → submit → postBound → postImpl → validatedSnapshot、stillAuthorized → staleBeforeDown 或 finished。settleStale 与 receipt 互斥。普通 post 仅桥接 postImpl。observeFeedback 用 feedbackChanged 保留右键与双击全图 L3 记录，普通调度以局部 changed 或明确效果为准。
- ControlsTests 调用 AXCases.run 及诊断导出，RuntimeTests 编入同层替身和实际 SpatialSolver。PipelineTests 与回环工具编入同一求解器及 SessionAudit。Python 的 clean、read_audit 与 repeated_demand_requests 处理两代封装。新增测试调用与替身见源码补丁。
