# 功能冒烟回执

对象：`TRANSFORMED_DIAGNOSTIC`，不是正式公开候选。执行目录：`/workspace/scratch/d35b6f827bef/functional-diagnostic`。输入来源：Mimi-Superagent `7ed2a2ecfa87fd874e339b324308dfe3127ca04a`，commit time `2026-11-02T21:21:02Z`。实跑日期：2026-11-03。

诊断树按当次 `export_candidate.included_backend`、`frontend_rules.include/transform/generated_files` 选取和变换；后端应用原 Privacy/neutralize，中性模板替换；前端原始输入先 transform，再 neutralize。2103 个后端源文件、164 个前端源文件，选中输入缺失 0。诊断树另外生成运行索引、说明、HTTP测试和启动包装器。17 个二进制仅存在私有诊断副本中，未取得公开许可。此副本没有通过隐私/许可证门禁，不得发布。没有复制原 Git 历史。

产品源码未被测试修改。`npm run build`、`export:genui` 的生成输出仅写入诊断副本。所有业务状态在新建临时目录内，HTTP监听仅在loopback；统一app测试关闭后重开同一临时SQLite并从HTTP读回。测试环境使用临时HOME，移除继承凭据；没有真实provider、消息外发、调度器、安装或部署动作。

## 实测结果

| 项目 | 结果 | 范围/证据 |
|---|---|---|
| `npm run build` | PASS | 运行索引来自 `contracts/features.json`；28个前端feature entry；`smoke-build.log` |
| `npm test` | PASS | 精选12个真实前端测试文件，96 tests、0 fail、0 skip；`smoke-frontend-node.log` |
| `npm run test:host` | PASS | 2项真实loopback HTTP测试：HTML/JS/CSS及功能注册/fixture标记；`smoke-frontend-host.log` |
| `npm run export:genui` | PASS | 16组件、3个U13验证示例；`smoke-genui-export.log` |
| 外置 unified app / Core smoke | PASS | 真实schema41、30项HTTP注册功能；115个导入产品module全来自本诊断树；`smoke-unified.log` |
| 外置原财报跨边界测试 | PASS | 3项：真实SQLite revision/edit和幂等；answer/export协议和证据；权限撤销后的事务回滚。provider为测试内合成实现；`smoke-finance-contract.log` |
| 后端财报6项定向测试 | FAIL / ENVIRONMENT | 前3项SQLite拒绝/回滚/重开重放和scope断言PASS；后3项在setUp创建AF_UNIX socket时Errno1，未进入行为断言；`smoke-core-finance.log` |
| `python -m deploy.mimi_cli --help` | PASS | CLI入口可导入并列出install/update/doctor/status/uninstall/backup/restore；不等于安装或服务通过；`smoke-cli-help.log` |

统一app smoke的7组实际检查：真实App与HTML；匿名401、Host/Origin403与已绑定preferences；任务创建幂等/完成/读回；目标创建幂等/读回；当前身份撤销后401；关闭/重开数据库后HTTP任务/目标读回；所有产品模块来源与未调用native provider。测试驱动 `candidate_unified_smoke.py` 不改产品代码。

AF_UNIX障碍已由独立标准库最小探针确认：`socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)` 在本环境同样返回 `PermissionError(errno=1)`。没有改为TCP、改产品实现或绕过限制来伪造通过。

## 复现入口

Python：`/workspace/scratch/d35b6f827bef/smoke-venv/bin/python`。环境Python3.12.14、Node24.22.1、PyYAML6.0.3。一次标准有界pip安装成功取得仓库pin `httpx==0.28.1`，放在独立smoke-deps并通过venv .pth加载；未改系统包或proxy。pypdf原环境已有。

`run_smoke_command.py` 为私有任务驱动，清理继承环境、使用新临时HOME、180秒上限并输出日志和JSON回执。各 `smoke-*.json` 保存准确命令/cwd/退出码。

统一app：

```sh
/workspace/scratch/d35b6f827bef/smoke-venv/bin/python -s -B /workspace/scratch/d35b6f827bef/candidate_unified_smoke.py /workspace/scratch/d35b6f827bef/functional-diagnostic --label TRANSFORMED_DIAGNOSTIC
```

后端定向检查（cwd为诊断树backend，PYTHONPATH仅该backend/core和backend）：

```sh
python -B -m unittest core.tests.test_finance_initial_import core.tests.test_finance_import_scope core.tests.test_finance_native_action_portable -v
```

财报跨边界驱动由原文件原样复制到 `smoke-test-inputs/tests/integration/d03_finance_backend_contract.py`，作为外置测试输入；`D03_BACKEND_ROOT` 和PYTHONPATH均指向诊断树，没有导入原source产品代码。

## 未执行/不能推断

- 正式公开候选没有在本轮被测试；不能把这些诊断PASS改写为候选PASS或公开安全。
- 浏览器视觉/真实DOM交互未执行：没有本地Chrome/Chromium可执行文件。Node测试不是浏览器渲染证据。
- 完整UI26、真实Hermes/provider、客户工作流、生产部署均未执行。
- `deploy/mimi_cli`的安装/服务/UDS生命周期未执行；本环境AF_UNIX不可用。CLI help不替代生命周期测试。
- 原 `tools/smoke_fixture.py` 和完整历史integration目录未纳入新公开规则，未用于诊断树入口；当前选用新的生成host测试和外置统一app驱动。旧test_candidate.py的schema35/features26硬编码未作为当前门禁。

以上结果只证明列明的前后端组件在这个私有、经过变换的诊断副本中的有界行为。
