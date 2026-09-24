# PostgreSQL迁移、切换与恢复运行手册

性质：执行方案，不是已经运行的shell脚本。本包没有登录VPS、读取secret或操作数据库。只在批准的维护窗口执行生产切换。

## 1. 目标和禁止事项

目标是从当前Neon实例迁到用户控制的PostgreSQL，同时保留既有WA/Moodle/Attendance/Ops业务。不要在同一变更中重写模型桥、拆所有表、升级多个主版本或启用新业务。

禁止：基于旧聊天counts认定迁移完整；旧库不可读时用LLM重建；新旧同时各自接受业务写入；在新库有业务写入后直接换回旧DSN；用生产schema做会删除真实对象的数据库测试。

## 2. B01必须生成的真实清单

准确登记：源PG版本/扩展/角色/RLS/函数/视图/sequence/large object；应用使用的数据库与schema；全部DB客户端的unit/container/环境文件引用；timer、cron、外部worker、当前release与队列水位；WA/Moodle会话目录的权限；原备份和恢复能力；source是否还有可用导出窗口。

实际机器资源、磁盘、数据库大小、增长率、网络和备份介质必须实测。不要继承两天前的空闲内存比例。输出引用和统计，不把密码、聊天正文和session目录打包。

## 3. 迁移前的独立工作

1. 本机PG先建隔离恢复库，采用与源相同受支持主版本；版本差异必须单独验证。
2. 分开建migrator、业务writer、reader、collector、ops角色；无默认public写权限；secret经安全env/service配置加载。
3. 各collector具备有界持久spool及ack-after-durable-write。保留source ID、版本、接收时间、cursor；spool满了报警而非丢弃。
4. source暂不可用时先验证手头dump的日期与覆盖范围；若可能缺新数据必须记录gap并阻塞无损验收。
5. 用源版本兼容的pg_dump/pg_restore完成演练。官方工具支持一致快照及分项恢复，但外部对象、角色和应用密钥需独立处理。[S15][S16]

示意执行命令仅在已配置的测试service上使用：

```bash
# PGSERVICEFILE由部署环境提供；其中目标必须是已验证的源和隔离恢复库。
# 文件不得进入Git或打印。service名在基线阶段建立。
pg_dump --dbname='service=ah_migration_source' --format=custom --no-owner \
  --file='/var/lib/assisthub/migration/source.dump'
pg_restore --dbname='service=ah_migration_restore_test' --no-owner \
  --exit-on-error '/var/lib/assisthub/migration/source.dump'
```

本例未覆盖角色/RLS/扩展的安装与授权，因此不是可直接对生产执行的“完整一键迁移”。roles/grants逐项经审阅，不能直接恢复Neon平台专有账号。pg_restore退出成功只是一个检查点。

## 4. 迁移校验

同一snapshot范围比较：表行数、主键集合、关键字段摘要、sequence当前值、外键孤儿、视图定义、关键函数及权限、资产数量/字节与引用可读性、队列pending/attempt/receipt。哈希只在此迁移边界使用，正常报告短ID与MATCH/MISMATCH。

运行实际业务读与写测试在隔离库：attendance查询、重复WA消息、Moodle变更、ops过期降unknown、candidate/promote与既有API响应兼容。模型默认fake adapter；需要真实小样本时用已授权额度并标真实范围。

不要为验证删除测试以外schema；测试账号只拥有临时数据库。单独证明重新登录无需丢失已有会话，或明确需要人类MFA。

## 5. 正式切换顺序

- 建立维护记录，确认可回滚应用版本与批准；保留当前采集进程在线并进入spool-only。已接收事件写本地持久缓冲。
- 暂停旧DB上的业务writer、语义writer、calendar sender、通知sender、ops writer及所有未登记写入源；确认活跃写连接/水位，禁止只停一个API。
- 等待已经发出的外部动作完成回读；仍不确定的attempt保存unknown_effect，不能清成pending。
- 得到最终一致dump/增量，恢复目标，完成第4节全部校验。允许只读旧库做核对，不允许写。
- 切全部DB连接引用，启动新库reader/ops后验证；再逐个启动writer。外部sender最后启动，先dry-run检查去重状态。
- 幂等重放spool；用源revision/cursor核对缺口及重放数量。用户命令同样纳入切换缓冲，不能只顾collector。
- 验证WA/Moodle/Attendance/Ops/API以及一条新事件的实际新库写入；记录cutover时间、last_old_commit、first_new_commit、active writer generation。
- 旧库保留只读恢复副本，到保留期限经批准再关闭/删除。不要在切换成功的同一命令中drop旧库。

## 6. 回滚规则

新库尚未接受新的业务写入：停止新worker、恢复旧连接、重放独立spool，校验后恢复。

新库已有写入：优先回滚应用到旧兼容release，继续使用新DB。确需回源时，先暂停全部writer，把cutover后的修订及动作回执迁回或恢复新库全量副本到回滚目标，通过校验才切。不能因为应用回滚而丢掉新任务或重复发送已发送消息。

## 7. 备份和恢复

目标RPO≤15min、RTO≤60min是本设计建议的恢复门槛，须实测。实现可采用受控base backup+WAL归档到异地加密存储；独立逻辑dump用于移植和检查。只做每日dump应明确RPO约24h，不能宣称满足15min。

restic适合加密与异地文件备份，但不能替代PG一致性备份流程。备份DB、配置、附件、凭据采用不同访问与留存策略。解密密钥不只放主机。恢复演练先隔离网络和真实sender，避免恢复副本给用户/外部对象重发旧通知。

恢复完成后检查：DB版本/扩展、权限、sequence、引用、业务API、队列resume、secret安装、旧删除墓碑、告警；再开放外部sender。演练记录测得RPO/RTO和未覆盖部分。

## 8. 退出门槛

所有已提交源数据可证明存在，或已明确并获接受的coverage gap；不存在双主写；现有功能回归；独立异地恢复通过；新库容量监控有效；文档记录实际部署。任何一项不满足时保持旧环境/缓冲，不把“数据库装好了”记为migration complete。
