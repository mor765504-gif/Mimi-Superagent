# Core18 隔离迁移演练 / Synthetic Core18 migration rehearsal

2026-11-04。固定测试候选 / Fixed tested candidate: `ae10143de89502627c81f28b8daa16b22a0248f1`。针对 S0 观察到的生产 schema18，复用真实 Store、迁移1..41及备份/恢复代码，在合成临时数据库上补齐验证。没有读取、复制或升级生产数据库。 / This preparation uses actual Store, migrations and backup/restore on synthetic temporary databases. No production dataset was read, copied or upgraded.

| 场景 / Case | 实际结果 / Observed outcome |
|---|---|
| populated18→41 | 原有表、全部已填数据、ID、scope、version、request key 和 sentinel 保留；只允许明确列出的新增字段；重开一致 / Original data and constraints preserved with explicitly pinned additions |
| blob | 合成真实文件的内容、长度、SHA256 在迁移和重开后不变 / Actual synthetic blob bytes, size and hash retained |
| 晚期迁移失败 / Late failure | 在实际 v41 表创建制造冲突；观察 v19..v40 已执行后 ROLLBACK，完整 DDL/索引/触发器/行数据恢复为原18状态 / Actual late-chain rollback preserves original state |
| 快照恢复 / Restore | 使用现有一致性 snapshot/restore，在独立目标恢复原18数据和 blob；失败候选与快照分开保留并核验 / Existing snapshot/restore exercised at separate paths |
| 旧版拒绝新版 / Old contract rejection | 新版库被18契约 reader/writer 拒绝且数据不变；恢复副本可由18契约模拟读取和打开 / Rejection without downgrade; restored18 opens under simulated old contract |

迁移模块全部7项通过，其中保留原5项并新增2项。只修改测试文件，未修改 Store、迁移SQL或 schema版本。SQLite 测试连接显式关闭，最终运行无 ResourceWarning。 / All7 tests passed (5 retained,2 added). Only tests changed; no Store/schema changes.

“旧版兼容”使用当前实现配合历史注册表和版本契约进行模拟，没有执行生产安装的旧二进制；不得把它表述为生产旧运行时验收。 / Old compatibility is a contract/registry simulation, not execution of the installed production binary.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python -m unittest discover \
  -s core/tests -p test_integration_migrations.py -v
```

生产数据兼容性、实际备份空间、UID/权限、依赖服务排空、崩溃恢复和恢复提升仍待现场方案与验证。演练通过不授权或证明生产升级。 / Real data, disk, permissions, drains, crash recovery and restore promotion remain separate work. This result does not establish a production upgrade.
