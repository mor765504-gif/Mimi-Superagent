# 外部机制到当前生产入口
固定基线 45809ae4848657ce43e6c2317268fc349e27639f；REGRESSION_SEEDS.json 引用原档案 A/B/C:ID。以下是已定位源码入口和待验证接线，不是已确诊缺陷。
| 方向 | 当前入口 | 证据例 |
|---|---|---|
| 任务 | core/assisthub_core/tasks.py open_tasks；tools/mcp_server.py get_tasks；deploy/hermes/plugins/mimi_orchestration/gateway.py METHODS.status；runtime.py console_snapshot | C:HERMES-08 未合并、C:R005；mimi_status [] 返回零，先查另有无受权库存工具 |
| MCP | adapters/plugin_gateway/chat_tools.py list_callable_tools/dispatch_chat_tool，现有authority | A:coding-021、A:OAR-04 |
| 正文 | adapters/search_evidence/service.py、extract.py、mcp_server.py | C:R007、C:AMP-01；search body_read=False 是合同，不直接认定缺陷 |
| 记忆 | deploy/hermes/plugins/mimi_memory/provider.py on_turn_start/get_compaction_anchors/_recall_evidence | B:RT-25、C:R027、C:R045、C:R011、A:coding-027 |
| 唤醒 | orchestration/runtime.py _run/pump/recover_stranded、Core schedule_worker | C:DSH-02（报告）、C:GOOSE-03、C:CLAW-07 |
| 成果 | runtime.py _deliveries/_ensure_dependency_inputs/status、ResultCapsule、Core notification_delivery | A:HERMES-06、C:HERMES-04/07/10、C:SDK-03 |
| 控制 | approval_runtime/process_bridge/executor_router、native attempt/events | C:QWEN-02、C:CL-05、C:R017、B:oc_extra_61254 |
| 终态/验收 | result_rule、真实产物、CI/packaging | B:mika_751、C:SDK-01、C:R058 |

V16 历史待办5/5、正文0/5、冷恢复与持续委托等均按原版本保留；当前 V17M A08 已有历史修复回执，须检查实际新路径，不直接重开所有旧问题。E03 查真实Hermes lock/patch/安装产物钉扎，不把历史c07501ec当当前。逐条上游官方PR/diff、状态、版本、实际覆盖、适配差异、测试与许可标 inherited/adapted/missing/not-applicable/unverified；禁止全量升级或复制未授权归档实现。
