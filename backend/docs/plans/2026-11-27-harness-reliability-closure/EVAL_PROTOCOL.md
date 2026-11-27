# 评测协议
L0找回真实个人场景及旧32+5清单（先验证原件）；L1找回旧2000题草稿和旧回执，不假定已执行；L2三轮771证据与24种子，按适用机制扩展。原题缺失即记缺口，不造题冒充旧库。去重复/评分泄漏；建议有效L1按类别分层保留20%盲题，近重复同组划分，题ID/hash/答案独立保管。若原有盲测合同优先继承；不能事后改分母。
同一固定candidate/config/scope：A直接真实底层工具/socket/API；B真模型定向使用授权工具；C自然语言真实产品入口。批跑C；失败再做A/B，不据组合自动确诊。确定性fixture/故障注入用于稳定RED，真实provider/宿主单列。每个关键竞态保存同步点、kill窗口、种子、timeout、效果计数；正常/异常/恢复负例都测，建议关键窗口20次复跑（非普适可靠保证）。
旧25分片×约80题仅容量规划，不同时启动25进程；E02准备清单，C0使用实际15席容量、授权模型和剩余预算滚动下发。Codex只驱动/评分，Mimi自己执行。先小样本校准真值/驱动；同账户/对象效果隔离或串行，失败成群先定位共同原因。
回执继承根AGENTS status PASS/FAIL/NOT_RUN/UNVERIFIED、stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；附case/source IDs、SHA/tree/工件hash、入口、host/profile/provider、真/替代模型、脱敏run/session/task/attempt/call IDs、首请求、实际schema、调用结果、持久引用、父消费、用户可见交付、外部效果真值。秘密/私有正文不进Git。计planned/applicable/executed/PASS/FAIL/NOT_RUN/UNVERIFIED/不适用理由，报告PASS/全量适用及PASS/实际执行适用，盲集单报。召回含false positives和内容正确性，不能以截图、HTTP200、event completed、自报或组件绿代替目标完成。
