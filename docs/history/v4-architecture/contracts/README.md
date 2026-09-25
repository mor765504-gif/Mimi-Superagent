# 边界Schema与样例

六份JSON Schema采用2020-12方言。examples全为人工构造的契约样例，没有调用真实日历、模型或数据库；其中的ID/时间均不代表用户当前事实。

- query-envelope：读取结果及新鲜度/覆盖。
- command-request：用户命令；不接受principal/role自授权。
- candidate：候选与证据，不直接写正式事实。
- health-observation：探针观测，展示颜色由服务端另算。
- plan-snapshot：规划候选及验收/接受，实际约束需算法验证。
- action-record：内部规范执行记录，绝不能由外部客户端直接写入。

外层包络中的data/proposed_fields不是授权绕过口；对应具体路由必须在K01补强类型schema。角色、证据真实性、时间顺序、lease有效期、Google权限、候选支持度及计划可行性无法仅靠JSON Schema证明。

完整语义见[公共契约](../CONTRACTS.md)。本包只执行Schema和样例校验；118条业务验收合同仍是not_run。
