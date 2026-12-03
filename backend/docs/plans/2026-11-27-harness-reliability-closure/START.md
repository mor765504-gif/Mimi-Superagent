# V17R · Harness Reliability Closure
2026-11-27 / PLANNED。仅开工指导，不是运行回执、修复结论、RC 或部署。
固定开发基线 45809ae4848657ce43e6c2317268fc349e27639f / tree cd34de3628f87da68d0f53104b8621359c026c8c，PR #476，integration/vnext17-personal-migration；main 8225a72744ce1d6a79a55505433ec2a887a04544。发布仓 Mimi-Superagent PR #25 候选 959afb1fc5228965913236a7e87d070e0318e3b8，实际 sources.lock.json 指向上述源 SHA；发布 main 56b5466c98b712c9cea70b9bf3a7012fb783cb78。PR 描述的旧 SHA 不作为来源锁。
开工时读取根 AGENTS、NEXT、当前远端与本地未提交状态，基线变动先核差异与证据失效范围。V17M 历史 CODE_INTEGRATED=PASS、RC_ACCEPTED=UNVERIFIED、PRODUCTION_ACCEPTED=NOT_RUN；原 A01–A10、P11/P17/P19、Core五项既有失败、平台/远程门禁继续有效。
目标：六条闭环（信息可达、上下文完整、执行连续、控制一致、成果召回、真实交付）。冻结非必要功能，先复现再修，现有正确机制不改。复用 Core、固定 Hermes、原生插件/执行器、现有工程账本和 MGRS，不新建事实源。
阅读顺序：CONTROL → SEAMS/SOURCE_MAPPING → HISTORICAL_CORPUS/SOURCE_MANIFEST/REGRESSION_SEEDS/SEED_SOURCE_INDEX → WORK_PACKAGES/SEATS → EVAL_PROTOCOL/ACCEPTANCE → RELEASE_SYNC/ROLLBACK → MASTER_PROMPT。正式建议 integration/v17r-harness-reliability-20261127，从核验过的 V17M 及本指导派生；C0 才能正式 dispatch。前置阶段不改 main、NEXT、运行 claim、生产或发布。
