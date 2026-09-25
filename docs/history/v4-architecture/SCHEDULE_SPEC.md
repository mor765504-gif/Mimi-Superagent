# 日程助手施工规格 v4.0

性质：由已确认需求收敛的目标规格。职业资料支持要求确认、协调冲突和跟进，但本文件的字段、算法、参数均为工程设计。

## 1. 第一个产品验收故事

已授权的课程来源出现一份必交作业。系统识别课程和本人的责任，记录正式截止日期与证据，生成准备Task，给出可解释估时，安排个人可移动工作块；写到专用Google日历并回读。用户用自然语言问“明天我做什么”，ChatGPT取得当前计划与未解决事项。Apple订阅展示同一日历，终端可见性独立验收。

变更故事：官方修改截止日期→来源revision增加→修改相关Deadline→受影响计划失效→重算未锁定工作块→单次更新Google旧event→回读→变更摘要。任何“群里说改了”先保留转述待验证，不能直接覆盖官方约束。

## 2. 对象字段

### Task

`id, case_id, owner_id, status, desired_output, completion_criteria, deadline_refs, earliest_start, estimate_low_minutes, estimate_high_minutes, estimate_source, estimate_revision, actual_logged_minutes, remaining_estimate_minutes, minimum_block_minutes, splittable, energy_tag, dependencies, priority_reason, revision`。

估时来源限定user_declared/history_observed/model_proposed/default_proposed。模型输出至少给区间和依据；没有真实历史不造“平均9.7小时”。已安排时长、时间过去、实际投入、成果进度分别记录。不得由2小时完成15%直接线性外推全部工时。初始排程可使用保守估时点并明确是估计；任务信息不足时保留needs_estimate并安排获准的短规划步骤，不能假装已完整覆盖。

### Event

`id, kind, owner_id, case_id, source_task_id, start_at, end_at, original_timezone, time_precision, participation_state, hold_state, mobility, pin_state, plan_revision, revision`。

kind：appointment/course/travel/focus_block/tentative_hold/deadline_marker。事件出现、用户接受和日历显示分别建状态，不以Google event存在即用户已答应。

### Deadline

`id, constrained_object_id, kind, due_date, due_at, timezone, precision, authority, evidence_refs, valid_from, valid_to, supersedes, revision`。

kind：official/internal/personal。due_date与due_at按precision二选一；不从date-only凭空补分钟。“周五交论文”在日期和时区明确但没有时刻时只记录日期。日历可显示全天“截止日期，具体时间未注明”，不声明当天23:59截止。

### Plan

`plan_id, revision, input_revision, policy_version, window_start, window_end, blocks, unmet_work, blocked_tasks, protected_windows, capacity_summary, assumptions, solver_status, validation_result, accepted_at`。

accepted的计划与工作块修订要持久保留。草稿solver结果可重建；已经发到日历的计划不能作为可任意删除缓存。

## 3. 输入优先级与责任

用户明确命令→范围内授权操作；官方课程/预约等权威信息→对应规范字段；群内转述→self_reported候选；模型推断→candidate；口头提议→proposal。优先级不是全球“某来源永久压倒所有来源”，而是字段、上下文、时效和授权范围。

同名课程/同名人、重复转发、旧邮件线程、新版取消、改期待确认均有测试。不能按哪个群有数据就代替用户查询的另一个群。

## 4. 工作流与状态机

### 4.1 Task

`proposed → accepted → ready / blocked / waiting → in_progress → completed / cancelled / superseded`。

blocked/ready根据依赖确定性计算；用户操作可以增加override但保留原因。重开从completed建立reopened revision，保留原完成证据和新原因。passed_time不会触发completed。

### 4.2 邀请与占位

`request: proposed / answered / withdrawn`；`participation: pending / accepted / declined`；`hold: active / released / expired`；`appointment: tentative / confirmed / cancelled`。

明确相关、有拟定时间的邀请可建tentative hold；没有时间的邀请先waiting，不凭空选时刻。用户未答应时对方单方面确认不使participation变accepted。用户同意后，仍需对方确认的改期继续tentative。

占位过期：到期提醒、最终窗口无答复→释放hold→Google投影取消/移除占位→保留邀请和待回复记录。不能发拒绝、不能声称活动取消。晚到回复与过期并发时按对象revision串行重判，最多一个最终状态。

### 4.3 同步

`pending → executing → applied_unverified → verified`；异常为retry_wait / auth_required / drift / unknown_effect / failed。

applied_unverified不能对用户说“Apple已同步”。撤销可取消尚未执行的outbox；已经在远端执行的操作走补偿请求并回读。

## 5. 规划约束

硬约束：固定外部事件不自动挪；用户pin不动；已开始工作块不回写过去；保护不可用窗口；已确认的出行缓冲；任务依赖和最早开始；截止；不重叠。未能满足deadline时不改变它，输出未覆盖任务和容量差额。

软约束：尽量少改已有安排；近程比远程移动成本高；同类工作适度合并；合理块长；尽量在期限前完成；保留用户选择的slack。工程实现采用分层目标，不把所有东西随意加一个权重分后让算法牺牲硬约束。

建议求解顺序：保持硬约束→尽量满足关键期限→减少拖期/未排工作→减少近程改动→分散负荷与碎片。没有可行完整计划，交付最大可行子集+明确over_capacity；INFEASIBLE或UNKNOWN超时不能译成“已安排全部”。

## 6. 初始策略配置

初值而非用户实测：hard_lock=6h；soft_lock=24h；具体工作块7d；远期保留到相关deadline的容量预算；普通task容量使用剩余可规划时间的70%。配置生效前检查已有用户偏好并记录policy版本。

固定事件先扣除；生活、睡眠、餐饮、交通和显式不可用时间从容量域排除；soft buffer才允许在期限临近时按策略使用。没有用户作息基线时不能将全部日历空白认定可工作，状态为capacity_baseline_missing，不能自动填凌晨。

紧急固定冲突打破近程可移动块的锁需要记录原因并提醒；不悄悄移动已发生/已开始的块。待确认占位按预授权规则过期，可以释放，hard_lock不应使过期占位永久残留。

一天只在有输入变化或计划窗口前进时重算。多条更新短时间合并；无变化不重算全史。计划提交前重新检查新固定事件和revision。

## 7. Google适配

专用calendar mapping与凭据引用；P1创建的事件不包含外部attendees；说明中仅保留任务简述和受控证据入口，不把医疗正文、账号或签证号推到日历。

event_id由稳定内部ID编码成Google接受的格式，首次insert后保存映射；每次update/delete检查etag。409 insert后读取对应ID并验证是否本系统所有；412标drift；404区分远端删除与权限/作用域错误。

定时增量回读并处理分页；只在最后页成功后提交nextSyncToken。410清Google镜像和cursor后全量重建，不清Canonical Store。用户从Google改动时保留diff，交秘书决定是否接受或恢复，不能循环互相覆盖。

重复事件以series+occurrence标识；只改本次与整序列不同命令；保存时区规则与取消实例。跨午夜、DST、全天exclusive end和学校放假周需要专门fixture。

## 8. Apple交付边界

用户已选择Google→Apple订阅，不改成未经确认的多主同步。实际账户的私有订阅可用性先验证；可用则直接用。fallback以Google已回读镜像提供私有ICS，保持UID/SEQUENCE/撤销语义。

服务端最多证明feed正确可取、Google状态一致，不能证明用户设备已刷新。Apple卡片显示观测层级和最近终端验收，而非固定绿灯。紧急变更用已有明确授权通知发送；同一事项避免Google/Apple/Telegram重复轰炸，保留用户选择的主提醒渠道。

## 9. 回馈与跟进

自然语言“做完了”“只写了一半”“今天不舒服别排了”“这个要三小时”分别对应Task completion / progress evidence / availability exception / estimate override。必须先定位对象；歧义确实无法通过上下文消除时再问，不批量修改所有同名任务。

工作块过去但无完成证据：标unconfirmed_execution，复盘时合并询问；剩余工作保留并在后续可移动窗口重排。计划改期不擅改deadline。用户拒绝某建议不代表撤销任务本身。

## 10. 最小验收集

S01真实必交作业→自动时间块→Google回读；S02固定会议不被挪；S03只剩2小时却有4小时工作→差额2小时；S04date-only不补23:59；S05tentative到期释放但无外发；S06迟到确认与expiry竞态；S07工作块结束不自动完成；S08Google412不覆盖；S09重复投影无重复；S10模型不可用已有日程可查；S11官方与群内转述冲突；S12Apple无回执不报已送达；S13跨时区/DST/单实例改期；S14用户pin保留；S15估时不确定显示区间；S16无生活基线不把空白全用掉。
