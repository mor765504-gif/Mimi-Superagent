# 契约索引：沿用D0.1编号

完整字段与失败/兼容语义在[contracts.csv](contracts.csv)，论证在[DESIGN.md](DESIGN.md)。本文件是导航，不重新定义第二套契约；未冻结的新字段仍允许被Flash反证。

| ID | 边界 | 设计章节 | 候选实施归属 |
|---|---|---|---|
| C01 | 身份、授权与结果封套 | 第5节 | I0与各可信入口 |
| C02 | 来源观测与事项身份 | 第6节 | Mail/Student，I0管共同映射 |
| C03 | 语义候选到业务提交 | 第6节 | State，I0管schema/registry |
| C04 | 规划输入与差量计划 | 第7节 | Planner与持久化两侧 |
| C05 | 记忆快照、修正与撤回 | 第8节 | Core Context与MemoryProvider共同验证 |
| C06 | 统一检索与研究桥 | 第9节 | Search与单一Research桥owner |
| C07 | 链接解析、媒体与材料生命周期 | 第10节 | Intake，I0管adopt和公共类型 |
| C08 | 模型执行、预算与长任务 | 第11节 | 现有runner/jobs/usage及真实consumer |
| C09 | 投影、通知与交付 | 第7、12节 | Calendar/Lark各自持有映射和回执 |
| C10 | 配置、部署、备份与发行 | 第12节 | Release，经I0集成 |

每个边界必须回答：producer与consumer是谁，哪个状态谁拥有，输入来自哪个可信层，结果处于什么阶段，版本如何比较，失败是否发生副作用，旧consumer怎样保持可用，以及是否有更小的现成端口可复用。

Core socket v1、Core contract 1.0、capability/v1不是可随手合并的三个名字。新增外围容器不能静默扩写严格解码的MaterialRef；候选来源不等于已经取得的bytes；scope字段不自动构成多租户认证。

契约变更建议写入本包REPORT，引用C编号、DESIGN章节、最小反例和受影响consumer。不得为让测试通过直接改共享类型或占用schema_v19。保留现有明确的composition root；不要把合法宿主组装误报为所有模块必须互相不知道。
