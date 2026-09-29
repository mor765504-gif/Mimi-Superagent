# SCHOOL：「准备读博的秘秘」指定教材学习、记忆与秘书 Skill

状态：已批准未施工。名称是戏谑名，职责是让秘秘逐步学习用户明确指定的秘书相关书籍、手册和案例；不是用户自己的博士申请规划窗口。

## 1. 独立 profile

新 profile 建议：
- slug：secretary-school
- 显示名：「准备读博的秘秘」
- 同一人物源：继续复用 deploy/hermes/persona/card.json
- 独立 ROLE、session、tool scope、memory home
- 不给公网任意搜索、shell、生产写入、任意 skill_manage 发布权

普通聊天可以解释已学内容，但普通聊天本身不自动成为教材。

## 2. 唯一学习入口

建立 learning source 必须有用户明确授权，例如：
- “把这本书给你学”
- “按这本手册慢慢学秘书工作”
- “这本以后作为你的秘书训练材料”

以下都不等于学习授权：
- find_ebooks 找到一本书；
- acquire_ebook 下载成功；
- 用户上传一本 PDF；
- 在普通窗口讨论某本书；
- 模型自己觉得某网页值得学。

学习授权绑定：
- owner
- source artifact
- source revision/hash
- learning_goal
- allowed range（可选）
- trusted user event
- created_at
- current status/version

模型不能通过输出一段“用户已批准”自行创建 grant。

## 3. 对外工具

建议五个核心工具；暂停/撤回通过 manage_learning 的 operation 完成。

### enroll_learning_book
输入：
- artifact_ref
- learning_goal
- optional selection/range
- trusted request_key

动作：
- 校验 artifact ownership；
- 绑定当前版本；
- 创建 enrollment/source grant；
- 不立即宣称读过内容。

### study_book
输入：
- enrollment_id
- resume=true
- optional unit_ref
- optional batch_limit

动作：
- 领取下一阅读单元；
- 读真实原文；
- 调用 book_note；
- 校验引用；
- 原子提交笔记与进度；
- 在预算内继续下一个单元。

### get_learning_progress
返回：
- 已读单元/范围；
- 当前游标；
- 未读范围；
- 模型费用/运行状态；
- 相关 skill candidates；
- 最近错误/等待条件。

### query_learned_material
输入：
- query
- enrollment_ids 或 source_ids

只检索已授权、且实际读过的原文/笔记。需要综合时把检索到的有来源材料交给 Luna；不能把整个外部 memory provider 先查全库再让模型做权限过滤。

### propose_secretary_skill
输入：
- topic/capability
- source_ids
- optional usage examples

动作：
- 找对应已读笔记与原文；
- 形成 skill candidate；
- 不直接发布。

## 4. Core 操作

新增 learning 领域或在 resource 领域内分区，保持 Core 单写者。

建议 CoreClient.learning(operation,args)：
- enroll
- read_enrollment
- claim_unit
- commit_unit
- query_records
- stage_skill_candidate
- read_skill_candidate
- revise_skill_candidate
- revoke_source
- record_skill_validation
- publish_result

job/lease 使用现有通用 jobs。模型、文件读取和检索都在事务之外；commit_unit 一次写入该单元笔记、source refs 和新游标，避免“笔记写了但进度没走”或反过来。

## 5. 四层记忆必须分开

### 层 A：Source
原件和版本事实：
- artifact id/hash
- bibliographic metadata
- source revision
- page/spine structure
- enrollment grant

### 层 B：Reading records
真正读过什么：
- source_id
- locator
- author_claim
- supporting excerpt hash / short excerpt
- method
- conditions
- exceptions
- example
- unknowns
- read_at

### 层 C：Derived knowledge / skill candidates
模型综合：
- recurring principle
- conflicts between sources
- secretary application proposal
- counterexample
- applicability
- source record IDs
- candidate status/version

### 层 D：Published Skill
真正可被主秘秘调用：
- immutable version
- trigger
- inputs
- steps
- required real tools
- outputs
- stop/failure rules
- provenance
- validation evidence
- release scope

书中观点不是用户偏好；书中案例不是用户经历；一条作者建议也不是已经生效的秘书规则。

## 6. 阅读单位和进度

PDF：
- locator 使用物理 PDF page index；
- 可附印刷页码，但二者分开；
- 章节标题只是辅助；
- 不猜页码映射。

EPUB：
- spine item/href；
- heading path；
- text anchor/hash；
- 不虚构固定分页。

默认一个 study_book 调用最多处理 3 个 reading units。单元目标输入建议约 6k tokens；数值是资源保护，不是内容质量标准。章节太长就按段落/小节拆，但保留章节树。

一个单元：
1. claim lease；
2. 读取授权范围；
3. 记录 source revision/locator；
4. Luna book_note；
5. 校验引用/locator；
6. commit_unit；
7. 更新游标；
8. release lease。

崩溃后用 operation_id/lease 检查是否已提交，已提交单元不重复产生业务笔记。新的 provider 请求如果实际发生，usage 仍照实记录。

只有所有预期单元都有完成证据，才能说“读完了这本书”。

## 7. book_note 输出

结构化字段：
- source_ref
- locator
- author_claim
- supporting_excerpt
- method
- conditions
- exceptions
- example
- secretary_application_proposal
- disagreements
- unknowns

author_claim 与 secretary_application_proposal 分开。Luna 可以把方法映射到秘秘书工作，但那一栏是“应用提议”，不能伪装成作者原话。

多个来源冲突：
- 保留 source A/source B；
- 标冲突维度；
- 不自动“多数表决”成事实；
- 后续 skill candidate 必须写适用条件。

## 8. 初版记忆技术

初版规范来源：
- Core；
- 私有 blob；
- 可重建文本索引；
- 发布后的版本化 Markdown Skill。

Hermes MEMORY.md / USER.md 只放：
- 稳定学习约定；
- 资料库指针；
- 用户已确认的偏好。
不放整本书、不放长笔记、不保存任务游标。

### 中文检索

第一版至少做：
- Unicode 规范化；
- 原字符串精确搜索；
- 标题/作者别名；
- 中文双字/简单 n-gram 索引或实际可用的 FTS 方案；
- 英文 token search。

SQLite FTS5 是否随生产 Python/SQLite 构建可用，在 P5 实测。若不可用，先用可重建的受限索引/匹配，不假装语义检索已完成。

### Hindsight / OpenViking

它们保留为后续可替换检索后端，不作为 P5 必需依赖。

若评估 Hindsight：
- 专用 bank；
- 关闭 auto_retain / auto_recall；
- 只 ingest Core 已批准的 reading records；
- 每条记忆带 Core source_id/version；
- recall 后回到 Core 验证 source grant 仍有效；
- reflect 输出只作为 derived candidate。

若评估 OpenViking，同样要求 source scope、删除传播和可追溯性。

选型指标：
- 中文/英文召回；
- locator 准确；
- source revoke 后彻底排除；
- 资源占用；
- API/模型费用；
- 是否能不自动学习普通聊天。

没有这些实测，不换掉初版 Core 索引。

## 9. 禁止自动自我学习旁路

secretary-school 上线前检查安装版 Hermes 的：
- background review；
- /learn；
- /refine；
- skill_manage；
- curator；
- external memory provider auto retain/recall；
- skills hub 安装；
- create_dir/external_dirs。

目标：普通聊天和未授权材料不能通过另一个入口进入正式 learning records 或生产 Skills。

若当前 Hermes 版本不能可靠关闭某条自动写入路径，就不向该 profile 暴露对应写工具/目录权限；不能只在 prompt 写“不要”。

## 10. 从阅读到 Skill Candidate

propose_secretary_skill 不按“每章一个 skill”生成。

候选条件：
- 对应明确秘书能力；
- 至少一个 source record；
- 触发条件明确；
- 步骤与现有工具对得上；
- 有适用边界；
- 有失败/停止条件；
- 有至少一个反例或不应触发场景。

候选状态：
- draft
- tested
- awaiting_approval
- approved
- published
- returned_for_revision
- revoked
- needs_review

“被调用一次”不是“已证明有效”。用户反馈、可观察任务结果和场景测试分开记录。

## 11. Skill 场景验证

每个 candidate 至少三个场景：
1. 正向：应该触发；
2. 负向：不应该触发；
3. 缺材料/缺工具：应该停止或降级，而不是虚构执行。

例如 meeting-briefing：
- 正向：明天有重要会议且已有参与者/议题资料；
- 负向：普通闲聊中提到某人；
- 缺口：没有日历/邮件访问时只列需要的资料，不声称已读取。

书里要求的动作若系统没有真实工具，candidate 标 procedure_only 或 blocked_by_capability，不允许写一个不存在的 Gmail/Calendar 函数。

## 12. 正式技能发布

初版必须用户批准。

利用现有 action_request 模型扩展一个 action type，例如 secretary_skill_publish：
- stage：绑定 candidate id、version、content hash、目标 profiles；
- approve：用户明确批准；
- execute：受信 publisher 发布；
- readback：实际 target profile skills list/view 确认版本；
- receipt：保存 release id 和加载结果。

批准必须绑定内容 hash。候选修改后旧批准失效。

正式产物建议：

    released-skills/
      mimi-secretary/
        meeting-briefing/
          versions/<version>/SKILL.md
          versions/<version>/references/
          versions/<version>/provenance.json
          current -> versions/<version>

普通 school worker 只写候选/私有工作区，没有 released-skills 写权限。正式发布者是窄权限本地操作。

Hermes skills.external_dirs 只用于发现，不是安全边界。实际只读由文件权限保证；还要检查 profile-local 同名 skill 是否遮蔽新版本。

## 13. 技能撤回

用户撤回 source：
- source grant -> revoked；
- 停止在途 reading jobs；
- query 过滤该 source；
- 派生 reading records 保留审计或按删除策略处理；
- candidates 标 stale/needs_review；
- 已发布 skill 如果依赖该 source，不能继续无提示使用：
  - 有其他独立来源且仍成立：生成重新审核任务；
  - 无可替代依据：撤回 current 或切旧版。

用户撤回一个 published skill：
- action 绑定 skill id/version；
- publisher 更新 current/revoked 状态；
- target profile 实际 reload/list/readback；
- 不删除历史回执。

## 14. profile 工具范围

secretary-school 只允许：
- 学习五工具；
- 受限 artifact reader；
- 必要的当前学习状态读取；
- 普通对话。

默认不允许：
- public web；
- GitHub；
- Gmail send；
- Calendar write；
- shell/terminal；
- VPN/SRE；
- skill_manage 对正式目录；
- 任意 Core SQL。

主秘秘要使用已发布 Skill，通过只读 skill discovery 加载；不读取 school 的整个 memory home。

## 15. 测试

必须覆盖：
- 上传/下载一本书不会自动 enroll；
- 普通聊天不会生成 learning record；
- 没有 grant 的 artifact 拒绝 study；
- source revision 改变时不继续旧游标；
- 重复 commit_unit 幂等；
- 崩溃后从正确单元恢复；
- book_note 的 quote 不在输入时拒绝/降级；
- 模型扩展意见不标 author_claim；
- 中文/英文 recall；
- revoke 后新查询不返回该 source；
- draft skill 不被主秘秘加载；
- 旧 approval 不可发布修改后的 candidate；
- profile-local 同名 skill 遮蔽检测；
- publisher readback 失败不写 published；
- source revoke 会触发派生 skill review；
- 其他既有 profiles 的 persona/toolset 不变化。

真实验收用至少一份用户明确授权的实际书籍，从 enroll -> 两个单元 -> progress -> recall -> skill candidate。正式 publish 另由用户批准后测试。

## 16. 回滚

可分别回滚：
- school profile；
- learning MCP；
- retrieval index；
- Skill publisher。

回滚不删除原件、阅读进度、批准记录或已经发布过的版本。关闭 profile 不改变主秘秘原有 memory/persona。