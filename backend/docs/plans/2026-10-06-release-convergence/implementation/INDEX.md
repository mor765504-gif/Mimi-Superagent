> 2026-10-19 更正：本文为历史记录，状态标签停留在原日期。当前入口见 [docs/program/NEXT.md](../../../program/NEXT.md) 和 [docs/plans/2026-10-18-vnext18/CONTROL.md](../../2026-10-18-vnext18/CONTROL.md)。

# D0.2 Implementation Plan Index

状态：**PLAN_READY — PRODUCT CODE NOT STARTED**

本目录把 D0.2 拆成 14 个可独立审阅的 implementation plans。不要把整个收敛项目交给一个 worker。每个 worker只读自己的计划、D0.2施工设计和它明确依赖的前置接口。

## 1. 第一波：Baseline Repair Wave

这七个包在 D0.2 批准后可以并行，但共享文件仍遵守单 owner。

| 包 | 计划 | 候选施工分支 | 依赖 |
|---|---|---|---|
| R1 | [Context idempotency](R1-context-idempotency.md) | `repair/rc-context-idempotency` | 无 |
| R2 | [Mail safety](R2-mail-safety.md) | `repair/rc-mail-safety` | 无 |
| R3 | [Scheduler deadline](R3-scheduler-deadline.md) | `repair/rc-scheduler-deadline` | 无 |
| R4 | [GCal If-Match](R4-gcal-if-match.md) | `repair/rc-gcal-if-match` | 无 |
| R5 | [Memory consistency](R5-memory-consistency.md) | `repair/rc-memory-consistency` | Core context；shared wiring交I0 |
| R6 | [Delivery truth](R6-delivery-truth.md) | `repair/rc-delivery-truth` | 无 |
| R7 | [Backup integrity](R7-backup-integrity.md) | `repair/rc-backup-integrity` | 无 |

### Wave R acceptance

每包必须：
1. 新 regression 先 RED；
2. 最小实现后 GREEN；
3. 跑计划内 focused suites；
4. 跑受影响 required suite；
5. fresh reviewer 只审该包目标；
6. controller 检查没有越过 path ownership。

R1–R7 全部合入 convergence integration base 后，才允许 I0 以最新 schema/contract 基线占下一个 schema 号。

## 2. 第二波：Shared Contract Owner

| 包 | 计划 | 候选施工分支 |
|---|---|---|
| I0 | [Shared contracts/schema](I0-shared-contracts.md) | `impl/rc-i0-contracts` |

I0 是唯一 owner：
- `core/assisthub_core/contracts.py`
- `core/assisthub_core/store.py` migration registry / shared command wiring
- `schema_v*.sql`
- Core named tool registry / protocol public list
- capability shared mapping/version boundary

当前计划以 Wave R 不占 schema 为前提，I0 使用下一可用 schema（基线18，因此预期为19；若执行时主线已由其他已批准工作推进，重新分配，不硬覆盖）。

## 3. 第三波：Domain lanes

| Lane | 计划 | 候选施工分支 | 关键前置 |
|---|---|---|---|
| S | [State Convergence + Mail](S-state-convergence.md) | `impl/rc-state-mail` | I0 Case/interpretation primitives |
| P | [Stable Planner + Brief](P-stable-planner.md) | `impl/rc-planner` | R3；I0如需shared tool wiring |
| Q | [Mimi Search](Q-mimi-search.md) | `impl/rc-search` | I0 outcome semantics |
| L | [Universal Link Intake](L-universal-intake.md) | `impl/rc-intake` | I0 material/outcome boundary；R6 |
| U | [Student Pack](U-student-pack.md) | `impl/rc-student` | S thin Case；school identity |
| E | [Release Engineering](E-release-engineering.md) | `impl/rc-release` | capability manifests from landed lanes；R7 |

推荐并发：
- S/P/Q/L 在 I0 接口冻结后并行；
- U 等 S1 thin Case；
- E 的 config/doctor 可以先做，最终 installer/cutover 等 lane manifests；
- L 的 12 provider leaves 只在 LinkResolution/service freeze 后并行。

## 4. Integration order

```text
R1-R7
  ↓
convergence integration base
  ↓
I0
  ↓
S ─┬─ U
P  │
Q  │
L  │
E (partial)
  └─────────────┐
                ↓
          cross-boundary RC
                ↓
       clean-room release gate
                ↓
        public extraction
```

## 5. Controller rules

- Worker不得把自己的计划扩成相邻 lane。
- Worker需要改 I0-owned 文件：提交最小 integration patch/说明，由 I0/controller 落。
- 任何新 schema 只有 I0 分配。
- 一个测试用 synthetic target 证明设计可行，不算产品通过。
- 两轮失败无新证据：BLOCKED，不继续烧模型。
- 每包结束报告只写：changed / verified / uncovered / rollback。
- 不创建重复证据账本；Git commit + test output + PR 是工程记录。

## 6. Final RC checks

RC 必须使用**真实实现**重跑：
- Mail + School + Planner + Calendar；
- Memory + Intake + GC + Restore；
- Search + Research OS + Usage；
- Installer + Hermes + long job + delivery。

然后运行：
```bash
python .github/scripts/run_required_tests.py
```
并在 clean HOME / clean runner 运行 install → doctor → update → backup → restore(quarantine) → uninstall。

## 7. Execution method

推荐 **subagent-driven / fresh-worker-per-package**，原因是 R1–R7 独立、后续 lane 有明确共享接口，而且 persistence / permissions / external effects 的错误成本较高。

实际施工前，controller 先为对应计划创建隔离 worktree/branch，并把：
- 当前 integration base SHA；
- 该计划文件 SHA；
- owned paths；
- 禁止路径；
- exact test commands

写入 worker prompt。不要让 worker从聊天历史自行猜范围。
