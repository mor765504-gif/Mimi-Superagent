# Mimi V3 持续语义执行核对 · 2026-12-18

仓库 mor765504-gif/Mimi-Superagent，分支 feat/mimi-v3-continuous-session。起点 f6b5b5d 无本地差异，快进到[总控词 765a57e](../../../plans/Mimi-V3-f6b5b5d-Agent-Prompt.md)只增加该文档。产品实施 ea09c80，补充离线故障用例后冻结 [35753ad](https://github.com/mor765504-gif/Mimi-Superagent/commit/35753ad35226e375da950727f859bd12da6db1f8)。本记录不改变候选源码。范围见 [28 个文件](files.txt)、[135 处接口及调用关系](interfaces.md)和[实际补丁](https://github.com/mor765504-gif/Mimi-Superagent/compare/765a57e...35753ad)。

**仅验证离线路径。** 模型由受控响应代替，输入端记录按下尝试，帧为合成像素。未调用真实 DeepSeek、启动产品、操作真实桌面、访问真实 AX/钥匙串/麦克风、安装、签名或发布。机器上已安装的版本不属于本次验收。

## 阶段回执

| 阶段 | 输入和处理 | 观察 |
|---|---|---|
| 0 | git status、基准差异、编译清单与回环目的地检查。在隔离的 f6b5b5d 副本跑原套件、原 18 项 Python、三种回环 | 原断言通过，旧模型测试要求词面裁剪工具，与 F01 直接冲突。旧基线不能证明新合同 |
| A | 敏感字段、伪枚举、布尔 ID、终包与停机日志 | 格式 2 的严格过滤、启动与网络、停止与收口分离。最终以生产者事件读回重验 |
| B | 普通用户指令与显式按钮授权、两代 JSON、完整项与坏尾包 | 撤销“持续点击只给三个工具”的旧断言，改为等权限等工具与合法 click 正例。手填按钮三工具限制保留 |
| C | 有损容差漂移与精确覆盖域，乱序与缩放 | V3 full 精确复用。保留普通容差和 V2 默认配置 |
| D | 三类证据、延迟工作、审批、投递与回执 | 首次 FAIL，右键无关变化丢失 L3。修为全画面变化仅作反馈证据，调度仍看局部或声明效果。第二次 FAIL，域外高频变化误撤销，改为投递期间独立监视搜索域冲突。最终重验见 F09 |
| E | 触发权、条件、同需求复核、独立窗口 | 首次 FAIL，一次性无后置节点未排入效果复核。补入受限复核。定向复查发现队首冲突会挡住后续独立窗口，改为收集后筛选。未知范围不授权。多个受阻节点不能自动合并单节点修订，可能等待新证据 |
| F | 同一候选检查及跨语言读回 | 见下表。独立静态审查首次运行未返回结论，缩小到调度和复核范围后取得审查意见。没有把审查视为执行证据 |

## F01 至 F15

下列 PASS 只覆盖指定夹具，不代表真实应用效果。[Swift 套件入口](../../../../mac/RealtimeTests/run.sh) · [输出及逐轮回环统计](checks.txt)

| 项目 | 结果 | 实际断言和证据 |
|---|---|---|
| F01 | PASS | ModelTests 对比中英文、否定、单次及持续措辞，普通工具与静态指令相同，合法点击可解码，显式跟踪仍限制三个工具 |
| F02 | PASS | ToolCallsTests 和 ModelTests 检查新旧规范化、混用、错误字段、空谓词、布尔坐标、前向引用、重复边、环、不可终止前驱与终点 |
| F03 | PASS | ModelTests 检查碎片、乱序、重复、封口、冲突、缺尾和同 ID 相同或不同提交。RuntimeTests 保留已投递历史 |
| F04 | PASS | IngressTests 的 PNG 100→102→104、相同内容复用、V2 对照、旧请求及坐标映射。FrameTests 检查 padding、图层、几何和同序号异捕获 |
| F05 | PASS | PipelineTests 检查候选与活动四态、重复只证明下限、单通道差 1。AXCases 用受控值检查缺失、读取失败、重复与唯一，不含真实 AX |
| F06 | PASS | 合成 128×96，面积 576，深度 12，实际解 (19,31)，中心 (19.5,31.5)，投影 (9.75,15.75)。空心、同心 [72,1]、空掩膜、模板、AX 中心及 verify 不投递 |
| F07 | PASS | PersistentCases 在同序列检查 once、appearance、replacement、relocation 分别 1、2、3、4 次模拟按下 |
| F08 | PASS | 缺失先到或回执先到、早于 down、合帧、遮挡、恢复、首次缺失、仍缺失时推进，逐次核对模拟按下与完成 |
| F09 | PASS | 待求解和待确认时在指针邻域外增加第二目标。异步右键在 ROI 变化、几何变化、改口、过期时零按下。部分投递停止。域外连续更新组 4 次模拟按下、0 次 stale，最长回执间隔见 checks.txt 的 F09 行，非实机延迟 |
| F10 | PASS | 同义描述、新 callID、100 次无关更新保持初始和首次复核两次启动且零按下。匹配摘要变化后第三次启动。普通原地点击等待仍保留 |
| F11 | PASS | 复核 A 挂起，另窗 B 投递一次。旧 done 不完成任务。A 恢复后双亲证明齐备才放行 C。未声称所有语义修订均可自动合并 |
| F12 | PASS | 普通点击提前推理、独立交接、乱序/重复回执、接管、改口、历史对账、静默未命中和原 V2 用例。回环结果见下 |
| F13 | PASS | ControlsTests 混合字典与实际调度生产者分别导出，Python read_audit 对下列三份 v2 完整读回相等，按需求重复启动均为 0。保留 v1 兼容和未知用量 |
| F14 | PASS | 受控 URLSession 分别触发工具项拒绝、缺完成、终包冲突和坏尾。ConcurrencyCases 检查 stop 等待、done、无动作、迟到或缺失报告、部分失败；观察完成另有来源 |
| F15 | NOT_RUN | 需单独授权。真实模型自主选择、盲测、鼠标命中、动画呈现、真实并行和性能均未验证 |

## 三条证据链

1. [激活](activation.json) 使用预设工具回复。需求 1、请求 1、节点 0、意图 1、实例 1，三个求解分别关联动作 1、2、3。前两次在模拟响应结束前投递，第三次在结束后投递，末尾为观测缺失完成。没有把这次测试当作模型自主选择。
2. [过期](stale.json) 使用记录型输入。动作 1 已进入 post，出现第二匹配后产生 proof_stale 与 not_sent，模拟按下数为 0。不能把 post 数算成命中。
3. [独立复核](review.json) 请求 2 为 review，未获得输入权。节点 1 的动作 1 及证明早于请求 2 返回。节点 0 的动作 2 随后取得证明，节点 2 的动作 3 最后投递。请求 3 为图结束后的普通复核。快照截取到验证断言，不代表会话已正常结束。

## 执行与边界

macOS 27.2 arm64，Swift 6.4.2，Swift 5 语言模式，Python 3.12。候选执行以下命令，退出码均为 0，Swift 没有跳过子套件，Python 20 项。设置 MIMI_F13_AUDIT_PATH 和 MIMI_AUDIT_FIXTURE 指向不存在的本地导出文件，先跑 Swift 再跑 Python。另用生产编译开关对 Mimi.swift 的 main.swift 副本和 Realtime/*.swift 做 swiftc -typecheck，并独立编译 SpatialProbe。未运行带签名的构建脚本。SecKeychainOpen 有既存弃用警告。

```sh
git diff --check
bash mac/RealtimeTests/run.sh
PYTHONPATH=backend:. python3 -m unittest -v tools.realtime.test_native_trials
PYTHONPATH=backend:. python3 -m tools.realtime.pipeline_probe --runs 30
PYTHONPATH=backend:. python3 -m tools.realtime.pipeline_probe --runs 30 --paired-tail-ms 0
PYTHONPATH=backend:. python3 -m tools.realtime.pipeline_probe --runs 30 --paired-tail-ms 200
```

回环仅 127.0.0.1，夹具档位 High。基础 30 次及 200 ms 组 60 次均在两道门释放前发出后继请求。200 ms 组显式独立分支 30 次提前投递，普通分支 0 次。0 ms 组 60 次均未观察到双门前发送。150 次无探针判定违规。预制回环时序不证明真实服务重叠比例。

合同第 1 节对照：① 仍由 PersistentTaskContext 持有会话。② 采集与编码独立，候选和活动计算后台执行。③ 模型别名、传输、None 默认和配置选择保留。④ 普通入口无词面分流，手选授权独立。⑤ 三类证据统一由 job.compute 求点，数学仅加 Sendable。⑥ V3 只有 submit 投递，复核不可直接操作，动画只读回执。⑦ L1、L2、L3 和不同终态分开。⑧ V2 调度与旧协议未迁移。MainActor 管状态、权限与作用域复验，帧槽和 Surface 在锁外比较证明，再锁内复查代和快照。新证据采集仍有成本，未量化真机负载。

回退顺序为先还原本次报告和额外用例，再在干净分支上反向应用 ea09c80 的集成差异。若分阶段审查，按调度、证据与投递、缓存及工具协议、诊断的逆序成组处理，每组连同直接调用者和替身核对。保留 765a57e、旧报告及执行账本，不重放未知动作，代码回退不能撤回真实输入。
