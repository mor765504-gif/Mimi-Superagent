# D0.3 派工清单与交接模板

日期：2026-10-29。配套 [C0-RUNBOOK](C0-RUNBOOK.md)。**这是静态派工输入，不是第二本运行账本，不声明任何包已READY/RUNNING/PASS，也不是新runner配置文件。** 实际状态、owner、资源、模型与attempt只写原D0.3 run。

产品范围及候选写集以固定 [PARALLEL第3节][parallel] 对应ID为准，业务验收以 [CONTROL][control] 与 [RUNTIME][runtime] 为准。C0派工前对照当前代码、原owner和后续已合成果，冻结具体文件及测试路径；不能只读本表就越权写整目录。

## 1. 合同与阶段记号

`K`：已核当前基线、已有Core/材料/任务/通知端口和隔离fixture，不要求重建已存在能力。`C-A`：身份/对象授权。`C-F`：财务来源/事实/修订/答案。`C-M`：provider/转录/纪要/不可变确认意图。`C-B`：浏览器Session/Profile/输入/控制权。合同均含拒绝/失败/UNKNOWN及适用的冲突fixture，按需片段发布。

所有包都可在授权只读范围准备；下表“build条件”只约束该包实际实现。`+`表示本动作确实需要两项，不能理解成等待相关大包全部接受。“wire”列只描述真实组合依赖，不自动放入build启动依赖。没有给出完整产品接线的独立测试不得冒充该接线通过。

I-D分成同一owner下的`contract`和`migration`动作。消费者build只依赖已接受的合同片段，不依赖I-D所有迁移结束；迁移/host/feature接线按具体工件进入I-D/I-B/I-U，不给三条线建立“全部producer完成”的总屏障。

## 2. 36个唯一责任ID

每行的测试、修复、review与accept是该线的阶段，不额外加一条“工作线”。C0/I0作为控制权威不再重复计数；实际运行的C0、I0或reviewer实例仍计入40总活跃上限。

| ID | 独立输出与build条件 | wire/真实证明的局部依赖 | 验收指向与边界 |
|---|---|---|---|
| P00 | 实际宿主/调度兼容；先只读真实入口和原run | 只修实际适用的准入路径；已证容量下其他包继续 | 30/40合成准入、超额/撞锁/旧epoch拒绝及真实有界smoke；不宣称已运行40个模型 |
| S01 | 当前actual/desired/version及原三组件窄包；K | C0统一采集、具名VPS绑定；写入只按原窄授权 | A00/A13；不扩大生产改动、不替六包重复SSH |
| T01-P | 授权策略与对象判断；C-A | 真实授权源及T01-H按接口集成 | A03：跨客户/角色/撤权/未知对象拒绝 |
| T01-H | 客户身份绑定及服务端投影；C-A与fake policy | T01-P与I-B当前可信宿主 | A03：伪造身份、客户切换、旧session恢复不复活权限 |
| F01 | 许可/样本/金标/分层scorer；K，合法最小fixture | C-F与实际财务工件接入评分；真实资产仅阻对应评分 | A01/A04及A10数据部分；无实际资料不伪造金标 |
| F02-P | 财报解析与页/表/单元格定位；C-F | 真实MaterialRef及许可解析组件 | A04/A05相应断言；未读与冲突显式保留 |
| F02-R | 单位/期间/Decimal确定规则；C-F | 解析事实经相同接口进入规则，不等真实parser才写规则测试 | A04：负值/缺值/零分母/币种口径 |
| F02-J | 处理/修订/恢复；C-F与K隔离store，fake解析规则 | F02-P/F02-R端口及I-D正式迁移，I-B接线 | A05：幂等/崩溃恢复/旧修订拒绝，不自建第二权威DB |
| F02-Q | 有界证据问答/固定版本导出；C-F/C-A与fake数据 | F02-J/F02-R及T01当前授权，I-B | A03/A05：最终请求、答案与导出同一证据/修订 |
| F03-D | 资料/原文核对完整UI流程；C-F及身份fixture | F02-J资料/修订API与I-U挂载 | A09财务对应流程；fixture与真实模式分开 |
| F03-Q | 引用问答/导出完整UI流程；C-F及身份fixture | F02-Q及I-U；不等F03-D美化 | A09财务对应流程，A10需真实授权资料 |
| M01-E | 会议许可/reference/同样本评测协议；K | C-M及实际provider/逐会结果；GPU/准确豆包端点仅阻真实比较 | A01/A12；未胜目标不晋级，不用作者排名代替实测 |
| M01-P | ASR provider能力/适配；C-M与fake响应 | 指定provider端点或合法权重/目标设备；注册交I-B | A06及provider能力证明；Qwen/MOSS/FireRed同一线，不复制三个owner |
| M01-D | 长媒体派生和processing attempt；C-M/C-A与K | 已选provider可先用原基线，不等所有模型排名；I-B | A06：原件/派生授权、UNKNOWN对账、限额；先继承已有上传能力 |
| M02-T | 转录、原时间轴、修订持久化；C-M与K隔离store | M01-D结果、I-D迁移、I-B接线 | A07：跨片去重/漏尾/定位/修订/恢复 |
| M02-N | 有来源纪要和候选行动；C-M/C-A与转录fixture | M02-T选定revision与当前授权 | A08候选部分；不得自动创建任务 |
| M02-C | 确认意图、assignee/task/receipt关联；C-M/C-A与K任务port | M02-N不可变proposal、当前授权、I-D/I-B | A08：同意图一个效果、异意图冲突、已提交任务中断后补关联 |
| M03-T | 播放跳转/逐句编辑流程；C-M与fixture API | M02-T及I-U挂载 | A09会议对应流程；长文件真实入口另验，不绕过上传 |
| M03-A | 纪要/责任人/期限/待办确认流程；C-M与fixture API | M02-N/M02-C及I-U | A09会议，A11需完整授权长会；未确认零任务创建 |
| SCH | SCH-01/02/03时间、版本、提醒由同owner连续做；K，冻结提醒端口 | 通知段仅依赖D-D01与授权渠道；shared schema交I-D/I-B | 第12节SCH验收；不三人抢actions/events等文件 |
| D-D01 | 排队后撤权末端发送边界；C-A与K fake sender | 当前principal/session/channel权威及I-B注入 | A03通知：撤权/重启零外发，合法一次ACK，UNKNOWN不盲重发 |
| L1 | Link12转录/OCR派生桥；K/C-M与fake MM | 所用真实processing/provider端口及原owner接线；不等全部ASR | 第12节L1：授权/来源/重复/恢复/partial，旧已修能力继承 |
| L2 | Case材料/证据关联授权；K与C-A fake authority | 原材料权威及I-B窄接线，仅阻实际Case消费者 | 第12节L2：跨域/撤权/无效对象拒绝，关联不复活权限 |
| BR01 | Linux引擎与机器GUI适配；C-B/独立测试Profile | 当前adapter及目标Linux；两Chromium候选按真实环境选择 | R-B02/R-B04：真渲染、截图、坐标/键盘；不先建完整桌面 |
| BR02 | Profile/凭据引用/锁/恢复；C-B与fake engine/vault | BR01及已有凭据服务；本次不新建凭据库 | R-B01/R-B03：过期/撤销/崩溃/隔离/回滚，状态文件不等于零访问 |
| BR03 | 同session按需预览/接管；C-B与fake stream/input | BR01/控制权合同、真实host/UI及I-U | R-B02/R-B03：默认无流、人机互斥、断线释放，不换浏览器实例 |
| BR04 | 基准协议/fixture/独立验收；固定测量对象即可准备 | 各就绪BR候选分别验；资源结论只等所需MLRA-F样本 | R-B01至R-B04相应断言；不接受自己实现的产品源码 |
| MLRA-A | 业务入口/服务/消费者审计；固定源码副本 | S01所需快照，缺项只阻对应观察 | R-A01：owner/version/caller/关闭影响/未知与回滚 |
| MLRA-B | Mimi/Hermes使用边界审计；固定源码副本 | 所需运行版本/绑定证据 | R-A01/R-A02：保留会话/身份/授权，不预定重写Hermes |
| MLRA-C | OpenBiliClaw/可选模块生命周期审计；固定源码副本 | 所需进程/timer/desired快照 | R-A01：关闭/重启/消费者验收设计，不实际停服务 |
| MLRA-D | Linux CI外迁与等价性路线；固定workflow/check证据 | 只在另有实现授权和替代runner时做真实激活验证 | R-A01/R-CI：审计完成不等于迁移完成，不提前撤旧runner |
| MLRA-E | 数据/镜像分类及恢复路线；固定配置元数据 | 受控备份/恢复证据，敏感原件不进Git | R-A01：保留与恢复依据，不把可重建假说当删除授权 |
| MLRA-F | 资源基线协议及样本分析；固定环境/工作负载定义 | C0有界采样及具名目标环境；与配对基准协调窗口 | R-A01/R-B04：完整进程组/空闲峰值/时间版本，无实测不报节省比例 |
| I-D | 按需合同片段、正式迁移登记；各域输入可独立准备 | contract片段先发布；migration仅等本片schema与原store | A02及受影响迁移；只此owner编号，其他领域不等所有迁移 |
| I-B | 后端/宿主/registry接线；最小可信入口及接口已冻结 | 每个真实producer/consumer工件到达即接，不等全部领域 | A02跨界smoke及相应A03/A05/A06/A08，调用身份可信 |
| I-U | UI根mount/导航/发现索引；feature ID与mount合同 | 每个feature工件就绪即注册/生成，独立fixture先准备 | A09及真实注册回读；不创建第二份手写registry |

条件项L3/CTX-01/D-D02、后置CTX-02/D-D03以及P2实验仍按原范围触发，不能为凑数全部启动。32条可准备/实现是原设计的假设窗口，不是现场READY数量或吞吐承诺。

## 3. 第一轮与后继动作，不指定时间波次

开始/接班时先去重已完成与在途attempt，再在实际已证容量内优先考虑：

- P00只读宿主核对、I-D最小合同、S01统一采集准备；三者互不以整包完成为前置。
- MLRA-A/B/C/D/E/F固定副本调查，F01/M01-E/BR04数据与基准准备，M01-P协议准备。没有现场/GPU/凭据时先完成无需这些输入的部分，不伪造真实结果。
- SCH已复现的时间/版本修复、L2有fake authority的实现、D-D01已有授权端口下的末端撤权；缺相应契约时只停该实现动作。
- C-A/C-F/C-M/C-B任一必要片段接受即放行对应build。第一份schema/host binding/feature工件进入I-D/I-B/I-U即按局部依赖接线与验收。

上面是候选就绪集合，不是强制先全部完成的一波。不要全部派成“再研究怎么做”。每包从下一项尚未证明的动作开始；read-only准备完成后有资源和写集即转build，否则释放占位。没有真实GPU、真实凭据或一条最终API，只阻它对应的实测，不阻UI fixture、恢复测试和其他领域。

## 4. worker派工包模板

以下字段填入原任务/attempt，不创建第二份可变台账。C0必须把所有占位替换为实际已核值；不知道的非必要观测可为UNKNOWN，缺少必要权限、输入或写集时只能派相应只读准备。

```text
任务：D03/<责任ID>/<阶段>；原run_id/attempt_id/epoch；原deadline；owner。
依据：指南SHA；计划SHA；产品repo+base_sha；本包验收节点；已接受且可继承的证据。
当前动作：一个明确可检验输出，不重做已完成内容。
输入：合同版本、固定fixture/原始证据路径、需要回读的具名源码，不注入全聊天。
输出：文件/端口/工件、可观察成功与拒绝行为、回执位置。
权限：canonical worktree、精确read_set/write_set（含tests）、资源claims、sandbox、禁止路径。
接口：consumes/produces；start_requires/wire_requires/acceptance_requires分列。
执行：经真实宿主核对的launcher与argv；显式model/effort/tier；已批准预算、超时和停止方式。
验证：精确可运行命令与预期断言；新增测试先复现/红绿；适用负向、幂等、恢复、回滚。
交付：实际diff/候选身份、已执行命令及结果、未执行项、blocked原因、下一未证动作。
禁止：扩写共享文件、合并共享分支、生产外写、盲重发UNKNOWN、伪造PASS或重启原run。
```

未核验真实launcher前不要生成看似可执行的假`dispatch.sh`参数。CLI stdin关闭；遇到需要人输入的流程登记局部阻塞，不挂着空占槽。模型参数的请求值与实际观测值分离。共享路径变更请求交I0，不能先修改再补登记。

## 5. 独立review/验收模板

```text
对象：精确repo+candidate SHA+配对消费者版本+合同/fixture/环境；scope与本次diff。
身份：不是该产品实现owner；产品源码只读；测试产物放获准隔离目录。
任务：只证明约定断言及受影响反例，不重写产品、不重开UI26未失效部分。
证据：实际命令、退出码、时间、预期/实际、可定位输出；无执行不能声称实测。
回执：原协议status/stage/expected/actual/evidence；NOT_RUN映射保留原因；UNKNOWN不冒充成功。
失败：归根因交原owner；注明只阻哪些消费者与下一验证，独立包继续。
```

后端局部测试、fixture UI、真实组合、业务canary和生产状态分别接受。集成或修复改变候选时只补验受影响闭包，其他原SHA证据保留复用理由。最终财务/会议A14和浏览器R-*不能靠自测取代。

## 6. 300k桌面接班模板

```text
身份与位置：原run_id/epoch/controller_worktree/repo/branch/state_root；本指南采用SHA。
期限与预算：原T0/deadline，累计消耗和来源；未知观测保留UNKNOWN。
当前候选：产品/合同/配置配对身份，原始有效验收与不可扩大范围。
运行：owner/写集/资源锁/attempt/可信进程身份，在途与UNKNOWN效果。
记忆：已完成及已排除根因、累计尝试、关键路径、局部阻塞。
续接：检查点事件游标、其后差量入口、下一项未证明动作、停止/回滚条件。
控制：接班前只读，按实际冷交接/epoch/lease协议激活；旧C0随后失权。
桌面：后继打开原控制worktree，其他角色仍CLI；能力未接线如实报告，不无头偷换C0。
```

300k是准备点，不自动正式DRAINING。上面是原账本的固定交接视图，不是复制全部聊天或创建第二套进度记录。换窗不改变worker身份、原worktree、截止时间和已完成证据。

[parallel]: https://github.com/mor765504-gif/assisthub/blob/31faf9811b587fe1fd071bf1ed585d097fb32fa6/docs/plans/2026-10-28-d03-enterprise/PARALLEL.md
[control]: https://github.com/mor765504-gif/assisthub/blob/31faf9811b587fe1fd071bf1ed585d097fb32fa6/docs/plans/2026-10-28-d03-enterprise/CONTROL.md
[runtime]: https://github.com/mor765504-gif/assisthub/blob/31faf9811b587fe1fd071bf1ed585d097fb32fa6/docs/plans/2026-10-28-d03-enterprise/RUNTIME.md
