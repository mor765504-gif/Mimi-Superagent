# Student ICS input contract

范围：B07，离线学生课表输入、批次 checkpoint、提交日志与 Core 回读。
实现基线：`32f8c4bdc7ee70aa2225424b1fd954ea42e30d25`（review6 PASS）。
本文描述该基线的现有行为，不新增 Core API、批次事务或跨 producer CAS。
实现入口见 [StudentInputConsumer](../../../adapters/secretary_school/service.py)、
[绑定加载](../../../adapters/secretary_school/core_runtime.py) 与
[ICSProvider](../../../adapters/secretary_school/ics_provider.py)。

## 命令、输入与 ownership

- 用户命令为 `student input ics <selector>` 或 `/student input ics <selector>`，
  精确映射为 `import_student_ics`，参数只能是 `{"input_selector":"<selector>"}`。
  selector 匹配 `[A-Za-z0-9_.:-]{1,128}`；不从自然语言推断导入授权。
- 必须通过可信 turn credential 校验，并与原始事件命令及参数一致。
  操作员配置的 `student_inputs_file` 使用 `version: 1` 和 `bindings` 映射；
  每个绑定具有 `kind: ics`、`principal`、`school`、`file`、`window_start`、
  `window_end`、`timezone_ref`、`checkpoint_dir`。
  principal 精确绑定 owner sender、chat 和 `secretary-school` profile；school
  包含 site、account、term、course、cohort 引用。日期窗口为左闭右开，结束晚于开始。
- 只读操作员绑定的本地 UTF-8 ICS 文件，不接受命令直接指定路径、URL 或订阅。
  输入文件和映射文件各自最多 1 MiB；要求当前用户持有的 0600 普通文件，
  checkpoint 为 0700 目录；拒绝非受信符号链接、不安全祖先目录和读取中变更。
  当前配置最多 128 个绑定，所有绑定共用一个配置 checkpoint 目录。
- 单个配置 producer 使用现有 checkpoint 独占锁；Core 拥有 canonical
  source versions 和 receipts。B07 写 `calendar` / `school_observation`，
  不直接创建 task、event 或 case，也不宣称导入等于官方合规。
  对象 key 包含学校作用域、UID 和原始 RECURRENCE-ID，版本身份在 payload 中；
  SEQUENCE、modified 时间、master/instance revision 不进入对象 key。

## 批次上限与严格模式

- 每批最多 **1000 条 observations**，所有 enriched envelopes 的
  `canonical_json(envelope).encode('utf-8')` 字节数之和最多 **4 MiB
  （4,194,304 bytes）**。等于上限允许，超限拒绝整批。
  guard 在构造超限 observation 及后续大对象副本之前执行；不先注册该新批次
  checkpoint、不变更 migration manifest、不 ingest，也不暴露前缀成功。
- B07 使用 `strict_structure=True`。所有 RRULE series **共享 10,000 次扫描预算**，
  不是每条规则各获 10k；不产出 observation 的扫描也计数。
  原有每 series 36,600 次扫描边界仍有效。
- 严格模式遇到**首个 gap 即整批 `SchoolRead('partial')`**，丢弃已生成
  observations 并停止后续 series。consumer 拒绝该 partial read：预算问题
  映射为下列专用错误码，其余解析／覆盖 gap 映射为 `student_input_invalid`。
  这里 provider 的 partial 不等于已向 Core 提交部分批次。

## 响应与显式错误码

响应为 `{"status": ..., "data": ..., "gaps": [...]}`。
成功为 `ok` 或 `empty`；data 含 `receipts`、`unchanged`、`stale`。
`failed` / `unavailable` 的 data 为 null。执行中出错且已有经 canonical
回读的 receipt 时返回 `partial`，只暴露已验证进展；没有 receipt 时保持
对应失败状态。stale 项不伪造成功 receipt。

consumer 对外保留的错误码完整清单如下（放在 `gaps` 中）：

| 错误码 | 含义 |
|---|---|
| `student_input_denied` | 命令、认证、principal、绑定重校验或独占锁不满足准入条件 |
| `student_input_invalid` | 非法输入、路径／文件、日志／checkpoint 或未单独保留的解析及 IO 错误 |
| `student_input_revision_conflict` | 同源 revision 排序或同版本内容冲突，不能安全决定更新 |
| `student_input_source_mismatch` | canonical source、payload 或 receipt 回读不匹配 |
| `student_input_migration_incomplete` | 迁移证据不完整，不能安全采用历史 checkpoint |
| `student_input_observation_limit` | 超过 1000 条或 recurrence occurrence 上限 |
| `student_input_envelope_bytes_limit` | enriched envelope 总量超过 4 MiB |
| `student_input_recurrence_scan_limit` | 严格模式共享 RRULE 10k 扫描预算耗尽 |
| `student_input_recovery_evidence_invalid` | 当前 receipts 最大 rowid 低于已记录提交前高水位，恢复证据不可信 |
| `student_input_core_unavailable` | CoreUnavailable / CoreError；无已验证 receipt 时为 unavailable |

## 批次 checkpoint 与逐条目提交日志

- 权威命名空间为 `<Core DB path>.student-inputs`，必须与对应数据库一起备份、
  移动和恢复；配置的 checkpoint 目录保留兼容副本。事件身份包含 principal、
  event_id 和 operation，同一事件重放使用已登记 envelopes，不重读今日 ICS
  来替换原意图；绑定仍须重新核验。checkpoint 及迁移记录保留完整性校验与
  显式迁移依据，不能从空目录／数据库 census 推断迁移完成。
- 新批次正常完整执行调用 `_save` **3 次**：注册不可变意图、整批进展、最终
  result。不逐条目重写整批 checkpoint。每次逻辑保存先写权威副本，再写
  不同路径的兼容副本；“3 次”不指三个物理文件写入，也不包括 manifest 写入、
  崩溃重试或历史迁移。进展文件使用临时文件 write/flush/fsync → atomic replace
  → 目录 fsync。
- 每次确实要调用 Core ingest 前，在权威目录的 `<checkpoint-key>.submits.jsonl`
  追加一条 0600 JSONL 记录，格式恰好为以下五个字段（示意值）：

  ```json
  {"index":0,"idempotency_key":"calendar:school/v1/...","content_hash":"...","submit_started_at":"2026-10-19T00:00:00+00:00","receipt_rowid_hw":2}
  ```

  `index` 是已登记 items 的从零开始索引；key/hash 必须与该 envelope 一致；
  `submit_started_at` 为 UTC 时间，仅作诊断；`receipt_rowid_hw` 为本次调用前
  `coalesce(max(rowid), 0)`，必须是非负整数，不能是 bool。
- 在原有独占锁内采样高水位、追加完整换行记录并完成全部 write → **日志文件
  fsync → 父目录 fsync → Core ingest**。每次重试也同步目录，覆盖首次创建
  时目录尚未持久化的崩溃窗口。已完成行 append-only、不改写；只忽略没有末尾
  换行的 torn tail，下一次追加前先截去该未提交尾部，防止它变成中段坏数据。
  完成后的日志保留作证据，兼容副本不另建提交日志。

## 崩溃恢复规则

1. 恢复先校验**全部完整日志行**，包括后续条目和同项重试，再暴露进展或 ingest。
   任一行格式／身份无效即拒绝；当前 `max(rowid)` 小于任一已记 hw 时返回
   `student_input_recovery_evidence_invalid`，零 ingest。相同 index 多次提交
   使用其中最小 hw 作查询边界，但回退检查覆盖所有行的最大 hw。
2. 仅对已恢复批次中有 durable submit 日志的 pending 项查询已提交效果：
   必须同时匹配 **key + content_hash**、`rowid > 提交前 hw`，状态为
   accepted / duplicate / conflict，取候选中**最小 rowid**。不按 recorded_at
   排序或判断提交先后，避免同刻时间或时钟回拨造成历史误认。
3. 候选必须 join canonical source_events，核验 receipt 的身份、状态、时间及
   完整 payload。恢复使用 `current=False`，所以真实提交后来被新版本推进
   仍能恢复原 receipt；不再次 ingest。另一个批次在该意图之后提交的同内容
   receipt 也满足当前证据规则：它证明内容效果已提交，**不能证明批次唯一归属**。
4. 没有日志或没有符合边界的 receipt，不认领高水位之前的历史提交；重新做
   disposition 判断，stale 跳过，unchanged 验证当前效果，pending 才记新日志
   并 ingest。正常新 ingest 除历史 receipt 验证外还验证当前 source 版本，
   防止历史 duplicate 被误报为已经提升到当前版本。
5. 已保存 result 的冷重放仍检查提交日志与 canonical receipts，不新增 ingest。
   全批次没有 Core 事务原子性；崩溃可能发生在已提交效果与批次进展保存之间。

## 对 Core 存储细节的依赖

依据 VN18-C0-037，当前恢复方案依赖 Core 合同中的以下条款：
**`receipts` 只追加、不删除、不 VACUUM、rowid 单调**。
状态：**待 Core 合同 PR 落地（T1-Core，#328 之后）**；T1-Core 将在 #328
合入后开 docs+test PR，明确该条款。在该 PR 落地前，上述前提仍是实现事实，
尚非已生效的 Core 对外合同保证，仍以 B07 自带的 fail-closed 检查为兜底。
当前 `receipts` 是有隐式 rowid 的 SQLite rowid 表，恢复以该 rowid 为边界。

任一前提被打破，都可能使恢复边界失效。若表现为 **`max(rowid) < hw`**，
B07 自带的检查会 fail-closed；它不是删除、重排或数据库历史完整性的通用检测。
例如**删除后补齐尾部**使 max 再次达到／超过 hw，或删除中间行而 max 不变，
该检查检测不到；不能承诺所有违反前提的情况都会被拒绝（review6 第 3 点）。
**Core 若要改变上述任一行为，必须先通知 B07 owner**，共同替换恢复契约及
迁移方案；不能把继续通过 max 检查当成兼容性证明。

## 已评估并否决的替代方案

基于基线 `32f8c4bdc` 的 ING-D008 替代评估，来源为 lane 记录
`~/.control-plane/lanes/vnext18-ingest/out/b07-eval-idem.md`：

- **同 key 幂等重放不能替代恢复查询。** Core 对同 key、同历史内容的重放
  每次新增 duplicate receipt，不返回原 receipt。B 只记意图、从未提交，
  但旧 X 已存在且当前已到 seq3 时，重放会制造新成功，误算 B 的提交；再叠加
  新条目 Core 失败，甚至把应为 unavailable/data=null 的结果抬高为 partial。
  若旧 X 从未入库，重放会产生 conflict 新版本，反而把当前 seq3 回退到旧 X。
- **先 disposition 再重放也不成立。** B 已真实提交、随后被 seq3 推进时，
  stale 判断会漏掉应恢复的既有 receipt。增加 current 验证同样会拒绝这类正例。
- **把版本放进 key 仍不成立。** 不同版本被分进不同对象桶，现有 disposition
  看不到另一个 key 下的 seq3；即使编码完整 revision 向量，同一版本仍可被
  多个批次使用，无法区分“历史 X 早于 B”和“B 已提交 X”。

### 长期方向：Core 提供逐项 operation_id

状态：**RC 之后的待办（VN18-C0-037）**。
评估第 5 节提出以下五条需求；它们是后续 Core 合同变更方向，尚非当前能力：

1. **稳定逐项 `operation_id`**：B07 调用前持久化；Core 在写 source_event／
   receipt 的同一事务内绑定操作 ID、对象 key、payload hash 和结果。
   同 ID 绑定不同请求必须拒绝且无副作用。
2. **先查操作结果，再判断当前版本**：完成的操作即使后来被 seq3 推进，仍返回
   原结果／原 receipt，不新增 event 或 receipt；未知操作才进入 stale／写入判断。
3. **未知操作具有事务内 stale 防护**：受信源 revision 比较或当前版本 CAS 配合
   适配器排序；不能仅依赖调用前 disposition，避免读取与写入之间的竞争窗口。
4. **明确历史 duplicate 的当前效果**：当前 seq1、历史已有 seq2 时，不能只凭
   duplicate 宣称已恢复到 seq2；须明确重新确认／提升规则，或返回 `not_current`。
5. **stale 可作为操作结果**：无需伪造成功 receipt，且能按 operation_id 稳定重放。

仅在 payload 添加 attempt_id 不提供唯一约束、原结果重放或事务保护。

## 验证边界与 rollback

[InProcessTests](../../../adapters/secretary_school/tests/test_student_ics_input.py)
使用真实临时 SQLite Store、canonical 回读和模拟崩溃，客户端为显式进程内替身。
它不证明真实 socket、已安装宿主、断电持久性或生产效果；这些验收面保持独立。
本契约及补充测试不改变产品逻辑，撤销本次文档／测试改动即可回退。
运行时恢复或后续实现变更必须保留对应 DB、权威命名空间、manifest、checkpoint
与已完成提交日志，不以清理证据作为恢复手段。
