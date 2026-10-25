# U10 · 录音输入与持久转写任务 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u10-asr`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留麦克风入口、录音计时、停止、附件预览及转写插入草稿；用实际采集替换 startRec/stopRec 的计时器与固定文本。
- 用户停止或取消录音后，所有采集 track 及时停止；取消未提交录音不产生已发送消息。转写完成只插入绑定的草稿，不自动发送。
- 目标浏览器真实产出的音频须能被处理：选择受支持采集/编码，必要时补受控转换，不能改扩展名或只提示“不支持”作为交付。
- 提交前持久登记 MaterialRef 和原 attempt；刷新后继续查同一个 job_ref/attempt_id。UNKNOWN 保留引用并续查，不自动新建一次收费请求。
- 准确呈现录制中、上传中、处理中、完成、失败、未知及授权缺口；批量持久 job 不标成实时流式 ASR。

原任务卡验收：录制真实音频得到对应文字；刷新续查同一job；UNKNOWN不自动重提；为目标浏览器实际输出格式补受支持的采集或转换链，不能以说明不支持替代录音完成；停止录音后停止采集，转写job状态据真实回执显示。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `startRec / stopRec / renderAttach`；动作 `mic / stop-rec` | UI 固定源；演示行为须替换真实接线 |
| [assisthub/adapters/multimodal/asr.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/multimodal/asr.py) | `transcribe_audio / resume_transcription` | main |
| [assisthub/adapters/multimodal/jobs.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/multimodal/jobs.py) | `JobRunner` | main |
| [assisthub/adapters/multimodal/job_store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/multimodal/job_store.py) | `ProcessingJobStore` | main |
| [assisthub/adapters/multimodal/mcp_server.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/multimodal/mcp_server.py) | `call_tool` | main |

- 原型 stopRec 直接写入固定文本，不能用它证明任何音频已转写。
- 固定源仅支持原始 wav/mp3/flac/ogg；m4a/aac/webm 与派生轨道的授权/格式缺口须按真实输入处理。
- job_ref 的续查要保留原 MaterialRef 和 options；不能只保存转写文本而丢失任务身份。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/asr/`
- `server/features/asr/`
- `tests/features/asr/`

- U09 提供真实音频上传登记及 MaterialRef；U01 提供 session/draft 归属和普通发送入口，本线不复制上传服务或聊天传输。
- I0 唯一写入公共 shell、server/app.py、认证、依赖锁及 CI；本线以 feature 注册接入，不改原型总 switch。
- 后端只在 assisthub 的 adapters/multimodal/ 补格式处理或缺失宿主接点；若采用转换，原件、产物和处理权限关系也在该 companion PR 完成。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | 录音 Blob、检测后的媒体类型、时长、用户停止/取消 | 浏览器真实采集；编码能力必须实测。 |
| 消费 | MaterialRef、可信 owner/chat/task 与处理授权 | U09/宿主提供，浏览器不能自授处理权限。 |
| 消费 | session_id、草稿身份/修订 | U01 提供；异步结果不能写入后来切换的会话。 |
| 产出 | job_ref、attempt_id、state、result/evidence refs | 沿用 CapabilityResult 与 JobRunner；扩展字段明确标 proposed。 |
| 产出 | 原音频引用与转写文本的对应关系 | 刷新续查和故障恢复均能回到同一输入。 |
| 拟新增 | 录音提交/续查/草稿插入适配契约（proposed） | 路由尚未实现；由本线与 I0 注册实际浏览器入口。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **固定音频输入与任务身份。** 用一段已知音频验证检测类型，冻结 MaterialRef/options/job_ref 的提交和续查样例；确认目标浏览器的实际输出格式。

2. **替换真实录音链。** 提取 mic/stop-rec 动作，接采集、计时、停止与取消；为实际输出补可用编码/受控转换，保留原交互。

3. **接持久转写服务。** 通过 U09 注册音频后调用现有 transcribe_audio；options.job_ref 走 resume_transcription，不为 UNKNOWN 重发。

4. **接异步草稿与恢复。** 按原 session/draft 身份恢复 job；展示真实回执，将结果插入该草稿，处理用户已修改草稿及会话切换。

5. **提交应用证据。** 先跑对应 fixture 行为，再在真实应用录音、刷新、续查；真实 ASR 提供方可用时取得音频—文字—job 对应证据。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 固定音频与假 provider 回执覆盖成功、处理中、UNKNOWN、失败；验证续查不创建第二 attempt，不代表真实 ASR 可用。 |
| 真实应用测试环境 | 隔离应用通过真实浏览器采集、上传登记和持久 job store；刷新后读回同一任务，采集结束后麦克风轨道为停止。 |
| 外部/目标宿主 live | 使用已授权测试宿主、处理额度和真实 ASR provider 完成代表性录音；缺凭据/格式链是对应 live 验收阻塞。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 真实说一段可辨识内容，停止后获得对应文字；保留音频类型、MaterialRef、job_ref、结果引用。
- 处理中刷新和切换会话后续查：任务身份不变，文本只落到原草稿，UNKNOWN 不自动重提。
- 停止、取消、录音权限拒绝和上传拒绝均准确结束采集或显示原因，不出现假成功附件。
- 目标浏览器输出格式确能走完处理；如有转换，检验实际字节与受控产物登记，不只检验 MIME 字符串。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | 冻结 Blob/格式、MaterialRef、job/attempt 和草稿归属契约即可用 fixture 开工。 |
| integration_requires | U09 的真实登记入口、U01 草稿归属、I0 服务注册及同线格式/宿主 companion PR 可接线。 |
| acceptance_requires | 麦克风权限、真实处理授权、可用 ASR provider 与持久 store；不要求其他前端先 ACCEPTED。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 提交录音格式选择、实际测试浏览器、job 恢复证据和同线 companion PR；明确尚未执行的 provider live 项。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
