# 正式候选有界功能冒烟回执

结果：**PASS，限本回执列出的范围。** 对象为正式 `SEALED_UNAPPROVED` 候选的逐文件校验副本，不是之前的诊断树。

- 输入源码提交：`aa965a1e4d26cc2a0547f667b985a1866f02add5`
- 候选独立根提交：`5ab81d813dc2a1f3f6aa3a1594d40c171448f23a`
- 外置manifest：2280个文件；SHA256 `231df5c0c8ea3bb7b1a53b941bd1791727fc7ddadfb7f19dbbbf9b662d62812b`
- 原候选：`/workspace/scratch/d35b6f827bef/candidate`
- 实测副本：`/workspace/scratch/d35b6f827bef/candidate-smoke`
- 执行日期：2026-11-03 UTC

## 完整性与隔离

复制前验证原候选全部manifest文件的SHA256、执行mode及文件集合；复制时不含 `.git`；复制后复验源与副本。全部测试结束后再验证原候选2280文件，完全一致。测试副本经过build/catalog再生成后也与manifest完全一致：0内容/mode变化、0额外文件。原候选未修改。

新runner没有设置HOME；使用固定必要环境、明确TMPDIR/npm临时cache及全新业务状态目录。统一app的native provider入口一旦调用即令检查失败；本次未调用。没有真实外发、调度器、安装或部署。

## 实测结果

| 检查 | 结果 | 实际范围 |
|---|---|---|
| `npm run build` | PASS | 28个前端feature entry，运行索引和生成结果可重现 |
| `npm test` | PASS | 96项精选真实前端行为测试，0fail、0skip |
| `npm run test:host` | PASS | 2项真实loopback HTTP检查，覆盖HTML/JS/CSS、功能注册及fixture标记 |
| `npm run export:genui` | PASS | 16组件、3个U13验证示例 |
| 外置统一App/Core smoke | PASS | 7组真实HTTP/SQLite边界与持久化检查，schema41、30项注册功能 |
| 外置财报契约测试 | PASS | 3项真实SQLite/前端路由契约测试，answer/export provider为合成函数 |

统一App/Core的7组检查：主页/真实宿主；匿名401、Host/Origin403与已绑定preferences；任务创建幂等、完成及读回；目标创建幂等及读回；当前身份撤销后401；关闭/重开SQLite后HTTP读回；全部115个产品module导入来自候选副本，且没有native provider调用。

财报检查覆盖：真实revision/edit及幂等；answer/export证据契约；权限撤销导致事务回滚。外置原测试驱动未修改，PYTHONPATH和D03_BACKEND_ROOT仅指向候选副本。

## 环境与证据

Python3.12.14，Node24.22.1，httpx0.28.1，PyYAML6.0.3；依赖来自既有隔离smoke-venv。本轮没有再安装依赖。

机器总回执：`candidate-smoke-receipt.json`。复制校验：`candidate-smoke-copy.json`。测试后完整性：`candidate-smoke-preservation.json`。逐项准确命令、cwd、退出码与日志在 `candidate-smoke-{build,node,host,genui,unified,finance}.json/.log`。

## 未覆盖

浏览器视觉/真实浏览器交互、真实Hermes/provider、安装部署及完整产品验收未执行。已知宿主AF_UNIX不可用的测试没有重复运行，不能宣称该生命周期通过。

这些PASS只证明此候选的列明功能范围。候选仍为 `SEALED_UNAPPROVED`，没有取得公开、分发或生产验收许可。
