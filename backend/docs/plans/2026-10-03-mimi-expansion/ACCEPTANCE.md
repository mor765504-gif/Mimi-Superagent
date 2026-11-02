# 秘秘能力扩张：独立验收与发布

这是待执行验收设计；本次文档发布不产生产品PASS。继承[原Moodle验收](../2026-10-03-moodle-gateway/ACCEPTANCE.md)全部A0–A9。[CONTROL](CONTROL.md)管范围，[PROVIDERS_AUTH](PROVIDERS_AUTH.md)管真实授权。

## 1. 验收DAG

```text
V0 RC/契约/fixture/写集核对
 ├─ V1 Moodle A0–A5、#149、Node/Python日历（可再拆原独立节点）
 ├─ V2 搜索来源/版本/去重/数据隔离
 ├─ V3 多模态解析/异步provider/原件定位
 ├─ V4 原生委派/记忆scope/时间/上下文回放
 ├─ V5 Core jobs/usage/spool/兼容/失败恢复
 └─ V6 ZIP/卡片/按钮/持久交付（离线）
V1+V5 + AUTH-1 → V7 原Moodle A6/A8真实读取与对照
V2+V3+V5 + AUTH-2/3 → V8 实际provider与多模态质量
V1+V2+V3+V4+V5+V6 → V9 本地组合任务
V7+V8+V9 + AUTH-5 → V10 授权Lark交付/设备U5
W0 fake + AUTH-4 → VW WorkBuddy独立可选验收
必需节点及明确未启用项 → C0发布评审 + AUTH-6 → 部署后读回
```

真实Monash路径不需要通过百炼才能证明原件完整；缺AUTH-2不阻塞V7。缺WorkBuddy/Omni/门户不阻塞不宣称这些能力的release。选择启用某可选能力后，它的依赖门成为该scope的必需门，不可用标签掩盖失败。

## 2. Luna临时验收者

RC冻结后由C0分配V1–V6等独立节点给新Luna High会话。每个会话拿固定commit、测试命令、fixture、期望和允许环境，不拿implementation worker的“自述通过”当结论。结果回传即释放会话，不复用成新的永久监工。

只读产品源码；可在独立临时目录/容器/测试数据库中产生测试结果。不得改断言、补产品代码、改生产配置或替用户授权。数据权限、测试账号、数据库schema、端口、Lark测试房间有冲突的节点串行或隔离。共享原始材料不出获准环境。

每份receipt沿用仓库：`status(PASS|FAIL), stage, expected, actual, evidence, suspected_class, reproducibility, downstream_impact`，附`rc_commit, config_revision, model_id, environment, observed_at, tests_run/pass/fail/error/skip, artifact_refs`。BLOCKED是调度状态，未验证不能算PASS。零测试/缺fixture/skip不能关闭必需门。

监工只汇集/发现异常，C1归并失败类别，C0决定Repair Wave；Sol修复后只重跑受影响节点和下游。旧证据仍标旧commit，不能改时间冒充新测。

## 3. 每个门必须证明什么

| 节点 | 必须有的证据 | 不能作为替代 |
|---|---|---|
| V0 | RC、依赖版本、fixture清单、契约Node/Python一致、无越界差异 | 只有文档/测试数量 |
| V1 | 原A0–A5全部必需项；hash_fixture随包；临时PG确实跑DB测试；GC/G5revision失效 | 62/63或DB skipped |
| V2 | 独立更正不被去重；原文locator正确；私有scope/撤权；时效字段分开；能力缺口准确 | 引用URL可点开但未读正文 |
| V3 | native先解析；原件hash；ASRraw/clean分开；图表关键字段；submit/poll/download中断恢复 | model说已读全、任务ID或临时URL |
| V4 | 语义委派与工具可见；用户模型选择；权限负测；共享记忆纠正/删除/隔离；DST/跨天 | 正则命中或重写persona承诺 |
| V5 | 单写者、旧ID、spool回放、late attempt fence、usage恰一次、未知状态可恢复 | 只跑成功路径、unknown算0费 |
| V6 | ZIP能解压/打开且只含本任务；manifest/正文/数据一致；MD清晰；按钮重复/过期/unknown正确 | zip存在、MEDIA标签或server发送成功 |
| V7 | 本人正确课程/学期/MGM3782 A2原件及全部已发现rubric/附件/通知；同条件浏览器对照≥3次 | 假数据、标题摘要、URL列表 |
| V8 | 已授权region/model/version/接口实际调用；收费与结果记录；目标样本对照 | 公开模型榜、另一个地区账户结果 |
| V9 | 从自然语言到取回→必要解析→有源回答→ZIP→下次按ID追问的本地闭环 | 各模块单独PASS |
| V10 | 独立测试群真文件字节与用户端显示；桌面/手机×浅深色；送达与未知分开 | 未经授权发工作聊天或只看HTTP200 |
| VW | read scope隔离，invokable批准，本机权限保留，任务实际artifact/失败回读 | 可以发消息等于可安全完成桌面工作 |

## 4. 首批功能与质量场景

第一必过产品任务：**“把 MGM3782 A2 的全部原始要求、附件和 rubric 给我。”** 遵守原Moodle完整性定义。若可见来源缺权限或取回失败，可以诚实交付partial，但不能通过“完整包”gate。

其余贯通场景：
- “A2后来有修改吗，分别给原文与变化。”区分时间、正式rubric、老师关联公告；不擅自认定新帖子取代规则。
- “把这段获准课堂音频做成逐字稿，保留时间。”私有音频外送需授权；没有可靠时间戳明确标出，不能补假精确值。
- “这个截图里评分表第二行是什么意思？”引用页/图位置，解释与原文字段分开。
- “这项学校要求适用于马来西亚校区还是澳洲？”校区/学期未确定先澄清，不能用国家泛网页代学校规定。
- “昨天纠正过的信息，另一个窗口还能记得吗？”只共享被允许稳定事实，不能串专业工作草稿/权限。
- “10月5日星期几；伦敦与吉隆坡转换后是哪一天？”调用确定性工具；DST歧义显式处理。
- “把已有研究打成一个ZIP给我。”不重新搜索，不扫到同十二小时另一任务。
- WorkBuddy选配：“只在我的测试目录整理复制件。”本机确认、实际文件变化核验，不能凭模型宣称范围受限。

多模态首批100件设计样本：中文ASR10、粤语ASR10、英语lecture10、中英混合5、PDF/表格15、截图10、图表/PPT10、字幕/音轨视频10、视觉视频10、材料检索10。使用公开/合成或用户明确授权素材，不批量拿私人学生材料做训练。

先用前20件人工复核reference与评分口径；开发集/保留集按同一原件家族划分，不能同视频切片分别落入训练式调参和盲测。记录ASR CER/WER及专名/数字错误、文档字段/表格对齐、视觉grounding、未支持断言、定位覆盖、延迟、实际usage与每个成功任务成本。不同任务不压成一个虚构通用准确率。

产品验收以确定性关键fixture全部通过、关键字段无漏/错配、信息不可得时明确缺口为准。真实模型质量候选不宣称绝对无错；与当前baseline配对比较，报差值/样本/失败，用户认可后才切模型。high/160K只是历史对照，压缩后例外/纠正和授权尤其要测。

## 5. 状态、发布与回滚

- DESIGN_READY：指导一致、已发布，不代表实现。
- CODE_VERIFIED：该scope必需离线/集成/DB测试确实通过。
- PROVIDER_VERIFIED：指定账户区域模型、协议、数据范围和预算的真实canary通过。
- LIVE_READ_VERIFIED：指定Monash账户/课程等真实只读来源通过，不等于部署。
- DELIVERY_VERIFIED：本轮真实包可取回且字节与manifest一致；本地与Lark分别标示。
- DEVICE_VERIFIED：原U5设备显示/交互通过。
- DEPLOYED：用户单独授权后实际切换并读回；分scope记录。

发布评审先列仍未通过/未启用项，再列可交付scope。需要API密钥但尚未授权的功能只能交代码候选，不售称已支持。回滚优先能力off/旧provider/旧collector/Lark legacy，停止新jobs领取而不丢已接受任务；数据库越版本回滚需备份与后续数据保全，不自行清理。

## 6. 本次文档发布只验文档

检查相对链接、围栏、任务数量、Build/Acceptance依赖、共享写集与交接、授权边界、原Moodle未被削弱、docs-only diff、敏感内容与远端blob一致性。仓库CI若运行，只说明CI实际覆盖的内容；不冒充上述V节点已跑。
