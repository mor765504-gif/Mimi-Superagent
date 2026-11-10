---
title: "统一执行网关：让不同执行器使用同一任务与回执合同"
reviewed_at: 2026-11-10
document_role: concept
publication: internal-review
---

[返回知识目录](../README.md) · [能力与证据矩阵](../evidence/capability-matrix.md)

# 统一执行网关：让不同执行器使用同一任务与回执合同

用户把工作交给秘秘以后，不应再负责判断后台使用的是Hermes原生任务还是某个命令行执行器。对用户有意义的是同一组问题：这项工作是否已经接受、使用什么权限和工作区、重复点击会不会再跑一次、取消是否真正生效、结果从哪里回读。统一执行网关将不同执行器接到既有任务、身份、资源与回执机制上，使这些问题有一致的入口。[1] [2]

“统一”描述的是调用和观察合同，不表示所有执行器能力相同。一个脚本可能只接收一次输入并输出结果，原生Agent则可能支持运行中输入和更细的请求观察。当前实现明确声明这种差异，不能因为接口名称相同就把缺少的能力算作具备。这个原则与[MGRS](mgrs.md)对权限、版本、实际效果和恢复的要求一致，也保留了模型选择工作方法的空间。[2] [3]

## 为什么不是再建立一套调度系统

秘秘原有编排Runtime已经负责任务、attempt、资源声明与结果关系。PR15增加ExecutionPort和ExecutorRouter，保留原NativeExecutor；新的process执行器也使用现有持久绑定和事件回执。gateway.py直接取得Hermes SessionDB的连接与锁，编排Store和执行适配器复用它们，没有另建第二份任务队列或调度数据库。[1] [4]

这里需要区分Core与SessionDB。[Harness](harness.md)拥有Core业务权威，也拥有Hermes运行生命周期；Core提供当前能力授权，Hermes的SessionDB承载原生会话及复用它的编排记录。网关把这两者接在一起，不能把“复用Core权限”误写成“所有执行状态都存进core.db”。[4] [5]

ExecutionPort定义启动、观察、交付输入、请求停止和恢复快照等操作。ExecutorRouter按照已经持久化的execution_binding选择后端，新的调用若与原绑定冲突就拒绝。若某个process执行器缺失，也不会静默切到Hermes去重做任务。如此才能使“同一个attempt”的含义在重试、重启和回读中保持稳定。[2] [6]

## 启动边界由宿主明确配置

当前外部执行入口需要宿主私有execution-gateway.json。配置指定固定可执行文件与参数、环境、授权工作区、超时、输出上限、结果格式和资源容量。ProcessProfile在加载时核对可执行文件及其摘要，并把配置与文件指纹组成revision；运行前再次检查环境和可执行文件没有漂移。模型提供任务目标，但不能在普通任务参数中任意替换命令、环境或宿主授权。[2] [5]

这对工程的收益是可追溯：任务回执可以说明当时使用哪个执行器revision，而不必把真实命令、密钥或完整环境暴露给浏览器。缺少私有配置时，产品保持原有原生执行路径；明确请求了某个外部执行器却不具备它时，则返回等待或不可用状态。这两种情况应分别描述，不能把兼容旧配置当成失败后的自动降级。[5] [6]

| 执行类别 | 当前要求与用途 | 当前限制 |
|---|---|---|
| tool_exec | 有界工具过程，允许简单文本或结构化输出 | 退出码与输出仍需按合同核对 |
| agent_task | 要求结构化终态和独立私有home，适合任务型CLI | 不接受仅用普通文本宣称完成 |
| AGY infer_once | 受限的一次推理端口，校验socket及实际对端身份 | 不携带执行工具、shell或共享池上下文 |
| Hermes原生执行 | 复用既有原生任务、输入适配与观察 | 仍受当前profile、权限与资源约束 |

Codex、Claude和Gemini名称在源码中对应结构化结果解析器。例如，某种格式需要实际终态事件，失败事件不能被忽略；仅有退出码0也不必然形成合法Agent结果。这证明网关具有对应的解析逻辑，不证明每家供应商的所有版本、安装方式和真实账号已经验收。[2] [7]

## 生命周期比“成功启动”更长

ProcessBridge使用真实POSIX子进程，固定工作目录与显式环境，并同时读取输出、检查超时和持续授权。运行中的撤权、输出超限或超时会进入停止和错误处理。它还处理子孙进程持有管道等情形，避免一个已退出的父进程让宿主无限等待。[8]

取消有两个不同事实：用户已经提出停止意图，以及被宿主拥有的进程组已经安静退出。当前实现只有在获得quiet证据后才把相应生命周期事实写入回执。信号发送失败或无法确认停止时保留UNKNOWN，不能为了迅速给界面反馈就宣称资源已经释放。后续确认真正回收后，再对账推进状态。[8] [9]

同样，重启后发现旧attempt缺少可确认的进程句柄，不会按一个PID猜测那就是原进程，也不会直接再跑。旧执行是否产生外部效果可能仍未知。执行网关可以保存事实和禁止盲目重复，具体业务若需要判断邮件是否发出、文件是否发布，仍需相应业务系统的权威回读。模型输出中的“已完成”不能填补这个缺口。[6] [8]

进程组用于生命周期管理，不是操作系统安全沙箱。配置可以由可信宿主进一步进入经过验证的隔离环境，但本模块明确sandbox_verified=false。只要没有相应隔离与部署证据，就不能把命令固定、私有home或输出限制宣传为完整的系统级隔离。[2]

## 一个分析任务如何产生可核对结果

以下是说明性路径，不是本次新跑的实测。用户要求执行一个已经配置好的数据检查。编排层先保存任务要求与attempt，将其绑定到明确profile及资源；Router核对绑定，ProcessBridge在当前授权有效时启动固定过程。任务目标通过受限输入通道送入，模型不会因此获得任意修改宿主命令的权力。[2] [4] [8]

过程结束后，网关检查退出状态、停止原因和结构化结果，再把execution_finished与相关回执写入已有日志。界面上的进度从这些记录读取。如果同一个attempt再次到达，持久绑定用于识别重复；如果内容与原绑定冲突，就明确报冲突。刷新页面不需要重新启动过程来“找回结果”。[6] [8]

假设这份结果随后交给另一个Agent撰写解释。PR17进一步要求把上游回执中的结果摘要封装成带来源的必需输入，记录上游任务revision、result、attempt与receipt关系。下游结果只有在最终请求确实包含这些输入、对应模型step已被观察后，才可以确认使用了该basis。仅仅等到上游成功，或给下游一个artifact引用，都不能证明它已经读过正文。[10]

这一机制仍有明确能力边界：当前process执行器不能确认必需依赖输入的消费。PR17因此在预留资源之前将这类任务置为WAIT_CAPABILITY，避免无法执行的任务占住资源；独立process任务和process结果交给原生下游的路径可以继续运行。更完整的依赖与输入语义见[多Agent协作](multi-agent.md)和[上下文治理](context-governance.md)。[10] [11]

## 与其他执行方式的差别

直接从某个工具函数启动命令，代码路径可能更短，但如果每个调用者自行处理重试、取消与日志，就容易产生不一致的任务语义。当前网关把这些责任挂到已有Runtime，从而让原生任务和受管CLI都使用同一个attempt与结果关系。这是一种复用现有状态权威的实现取舍，不是新增通用工作流框架。[1] [4]

这个选择也意味着不支持的能力必须显式返回。当前process的live_input与resume为false，不能用“收到新输入”代替“执行器实际消费了新输入”。AGY infer_once也只表示一次受限推理，不是另一条可以绕开Core调用权限的全功能Agent路径。统一接口保留差异，才方便后续按证据扩展能力。[2] [7]

与[MCP](mcp.md)相比，网关集中处理任务执行器的生命周期，MCP主要处理工具连接及调用边界。两者都要复用当前授权，但当前PR并未完成所有terminal和MCP路径的全面收敛。团队可以说“受管CLI已进入既有Runtime合同”，不能说“所有执行入口已经由一个网关完全接管”。[1]

## 版本与实测范围

PR15最终head为dcda9e111727855f9c5eefec82c3089a03d8217c，已合入release/mimi-rc-20261105，merge为1dd86db66894ecabcd518be1e5cb1aac8d9fc462。本次独立读取其执行工作流三个环境日志，各为102 passed、5 skipped、4 subtests passed；实际测试对象是当时的临时合并提交94b26406104fe4f0ab811e096ee6551d2a96fb2f。[1] [12]

PR17仍open，head为2ef4555d3e28c4c5de454eb3ace7b71c02bec880。包含新依赖边界后的执行矩阵，在Ubuntu3.11、Ubuntu3.13和macOS3.13三个环境各111 passed、5 skipped、4 subtests passed，实际checkout为临时合并对象99a1929ba06ffa88faa4acd13d9aca66ed4d2502。五项原生环境跳过仍是跳过，不算通过。[13] [14]

这些测试使用真实子进程、SQLite和受控宿主协作者，能支持幂等、停止、授权、结果解析及安装包边界。它们不代表供应商真实账号、完整Hermes原生环境、OS沙箱或24小时宿主运行验收。本文没有新跑测试，也没有把PR合并、CI通过和生产部署合并成一种状态。[9] [12] [13]

## 证据与适用范围

| 来源 | 适用范围 |
|---|---|
| [1] PR15 | 合并记录、范围及未覆盖事项 |
| [2] execution_port.py | 类型、配置指纹、能力声明和结果解析 |
| [3] DECISIONS D15 | 方法自主性与效果治理的设计依据 |
| [4] gateway.py | SessionDB复用和执行器接线 |
| [5] mimi_execution.py | 私有配置、Core能力与默认兼容路径 |
| [6] executor_router.py | 持久绑定、后端选择与冲突 |
| [7] inference_port.py | AGY受限一次推理合同 |
| [8] process_bridge.py | 子进程、授权、取消、quiet与回执 |
| [9] 执行宿主测试 | 信号失败、接管和未知停止边界 |
| [10] runtime.py | PR17依赖输入与process能力等待 |
| [11] 依赖输入测试 | 引用不算已读、请求/step证据与重放 |
| [12] PR15执行日志 | 三平台既有102项通过范围 |
| [13] PR17执行日志 | 三平台既有111项通过范围 |
| [14] PR17 | 当前head/base和未合并状态 |

[1]: https://github.com/mor765504-gif/Mimi-Superagent/pull/15
[2]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/execution_port.py
[3]: https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/DECISIONS.md
[4]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/gateway.py
[5]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/mimi_execution.py
[6]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/executor_router.py
[7]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/inference_port.py
[8]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/process_bridge.py
[9]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/tests/test_execution_gateway_host.py
[10]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/runtime.py
[11]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/tests/test_dependency_inputs.py
[12]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42416426070
[13]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544156


[14]: https://github.com/mor765504-gif/Mimi-Superagent/pull/17
