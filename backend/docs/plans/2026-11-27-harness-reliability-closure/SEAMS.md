# 共享接缝与写集
以下为候选路径/职责，开工由C0核实实际文件与全部调用者，冻结逐文件写集；不授予整目录写权限。共享 runtime、gateway、request assembly、授权、schema、根入口、NEXT、manifest 由C0串行合入。
S1 W01：core/assisthub_core/tasks.py、tools/mcp_server.py、mimi_orchestration/gateway.py METHODS.status / runtime.py console_snapshot、adapters/plugin_gateway/chat_tools.py、现有 CanonicalMcpManager/HostAuthority/RevocationFence。先查模型可达库存入口，缺失才补受权只读发现；不把[]变全局读取，不合并用户待办与临时Todo，不绕授权。
S2 W02：adapters/search_evidence/{service,extract,host_web,evidence,ref_binding,mcp_server}.py。search_sources仅发现，read_source读正文，build_evidence建包；查mode/budget/cursor/范围、模型请求、引用。合法替代入口与partial；不绕访问限制。
S3 W03：mimi_memory/{provider,projection,core_port}.py、Core memory_service.py、E03识别的Hermes固定补丁。on_turn_start/get_compaction_anchors已存在；测实际压缩、重建、纠正/撤回和读回。临时工作状态不写长期记忆。
S4 W04：Core schedule_worker/schedule_admission/schedule_reminders、orchestration runtime/gateway wake/start/pump/recover_stranded、实际host启动与run control；_run clear-before-pump已见，不假设缺失；ScheduleWorker只是一条SCH路径，其他routine分别查。与W05/06共享runtime先列方法/测试写集。
S5 W05：orchestration runtime/store/native_bridge/native_executor/console_projection 中result/delivery/dependency/notify，ResultCapsule、Core notification_delivery、现有 MaterialRef/turn_context；保留独立父消费和送达，非新增交付账本。
S6 W06：orchestration approval_runtime/executor_router/process_bridge/oar_adapter/execution_port 与原attempt、Core审批/authority、run-control及事件消费者。原call/session/attempt/generation/lease，真实quiet与UNKNOWN对账；只修真实投影，非新增GenUI功能。
S7 W07：现有.github/workflows、tools/public_release、deploy/mimi_cli/payload.py、Mac/Linux构建、配对规则。C0独占共享manifest/入口与来源锁。E/T只读源，可写隔离测试输出，正式测试由C0合入。
