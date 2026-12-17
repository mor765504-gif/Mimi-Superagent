# 持续任务与键盘输入排查 · 2026-12-18

实机固定版本 `fafedabd56e72eb925369972b98ef9bc628bf7b6`，报告基线 `c0fa5b7`，两者 mac 目录无差异。本次复核本地原始事件和[已公开到项目内的实机摘要](../../../tools/realtime/holdout/fafedab/README.md)，只运行离线检查，没有重跑 F15。实机持续计划 FAIL，TextEdit FAIL，计划终态复核 NOT_RUN。

## 逐击请求发生在规则注册前

[红色](../../../tools/realtime/holdout/RESULTS.md)、[黄色](../../../tools/realtime/holdout/5583543/README.md)、[青色](../../../tools/realtime/holdout/fafedab/events.csv)三轮不同版本共 12 次点击，均为普通动作，各轮另有一次 done。样本同属一类任务，不能据此推算产品整体激活率。

下表取青色任务本地导出的 request_started、network、feedback 事件。每次响应仅一个调用，四次点击的回执均为 delivered，反馈均有 target_changed。最后一列为同一单调时钟的两条日志时间差。

| 请求 | 来源帧 | SSE 工具 | 反馈帧 | 反馈至下次请求启动 ms |
|---|---:|---|---:|---:|
| 1 | 1 | click | 56 | 0.215 |
| 2 | 56 | click | 104 | 0.336 |
| 3 | 104 | click | 153 | 0.440 |
| 4 | 153 | click | 233 | 0.291 |
| 5 | 233 | done | — | — |

五个请求均 preencode_hit=1，只能证明取到了本地准备的编码。四次 click 的 request 到 first_action_ready 为 847.4、769.6、793.1、1283.0 ms。四轮有新观察，但每次仍需重新决定坐标。没有计划项、注册、绑定或求解事件。工具名在 [Model.swift](../../../mac/Realtime/Model.swift#L239-L244) 处理输出项时记录，普通 click 不会被解释成计划。

[总控词](../../plans/Mimi-V3-f6b5b5d-Agent-Prompt.md#L35-L36)保留模型自主选工具。按钮名留空时，[请求](../../../mac/Realtime/Model.swift#L904-L992)同时提供普通工具和 target_plan。提示用 consider、If chosen，并允许需要逐次语义判断时用普通工具。click 只要求 x/y。计划需同时描述对象、可执行谓词、触发、缺失、歧义与操作。[调度器](../../../mac/Realtime/HighLoop.swift#L1327-L1403)仅对计划走注册，对一次性点击在反馈后发起下一次决策。[下一轮已有一次性提示](../../../mac/Realtime/HighLoop.swift#L527-L535)。没有证据证明模型为何偏好 click，也没有证据表明计划被解析器吞掉。

另有潜在覆盖缺口。[靶窗](../../../tools/realtime/holdout/fafedab/Scenes.swift)同一轮命中后直接替换物体，无保证可见的间隔。若同形同色仅位置变化，appearance 不能靠移动重新触发，replacement 也不一定重触发，relocation 又会把连续移动视为新实例。见[触发定义](../../../mac/Realtime/TaskContext.swift#L128-L135)及[区域签名](../../../mac/Realtime/RegionBinding.swift#L232-L243)。这轮没有进入该阶段。

## TextEdit 在发送首包前被拦截

[执行队列](../../../mac/Realtime/HighLoop.swift#L1603-L1662)的 post 表示已向 Surface 提交。Surface 异步校验。637.690 ms 提交 typeText，648.321 ms 返回 failed、down=0、window_occluded。请求初始焦点比对和投递时焦点复验均通过，随后[范围检查](../../../mac/Realtime/Surface.swift#L945-L1005)返回，未到权限复核、前台复核、键盘包构造或 postToPid。不能据此断定后续检查必然通过。

[单窗分支](../../../mac/Realtime/Surface.swift#L548-L584)按前后顺序检查排在目标前的窗口。非豁免窗口只要与目标整窗相交且 alpha 不明确为零就可拦截，不计算输入区域覆盖。该检查甚至可先于目标自身 ID 和几何核验返回。仅对特定整屏系统层有例外。运行记录没有遮挡者类别、交集、层级、透明度或输入区关系。无法断定实际误拦或归因到某个程序。此前版本只定位到 window_scope 或首包失败，不能倒推相同原因。

## 离线复核及下一步

macOS 27.2 arm64，Swift 6.4.2，SDK 27.2。按[既有脚本](../../../mac/RealtimeTests/run.sh)单独编译运行 FrameTests 和 PipelineTests，未定义回环开关，二者退出码均为 0。模拟传输给出计划时 1 次请求产生 3 次记录型输入，先 click 后计划时 2 次请求产生 explicit、slq、slq。不能证明真实模型选计划。

另用临时 Swift 探针直调生产函数，退出码 0。给 makeRequest 传占位图和青色题、禁止重复的单次指令、文字输入题，三份 instructions 和 tools 相同，均有 12 工具、required、none。给 keyboardWindowFailure 传合成窗口列表，系统豁免闭包返回 false。目标 (100,100,586,488)，前层 (99,99,2,2)，相交 1×1 pt。alpha 为 1、0.001、缺失或同进程且不透明时均拦截。alpha 为 0、只接触边界或分离时放行。此处仅复现判定边界。

建议先让普通动作与计划都可报告对任务持续性的判断及不能复用的原因，保留模型选择权。区分动作条件和终止判断，禁止按题目、颜色强制路由。用相同观察对照单次、重复、否定、纯移动及延迟终态。键盘先按 action_id 记录脱敏遮挡类别、相交比例、层级、透明度和是否涉及焦点区，分开记录已排队、未发出与已发送。保持焦点、授权和窗口范围检查，勿直接放宽遮挡条件。本次未修改产品、测试或验收规则。
