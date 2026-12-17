# 5583543 实机复测 · 2026-12-18

[运行前本地固定的任务](plan.txt)及[哈希](freeze)随结果提交。产品使用原证书原位安装，Flash None，按钮名留空，两个新任务各一次，各 12 秒上限。未重跑。

A 绘图程序独立记录 4 次 mouseDown，均来自 Mimi Dev，四轮均选中黄色目标，随后模型 done。业务 PASS，持续语义 FAIL。5 次 HTTP 200，4 次普通 click，无策略注册或 SLQ 证据。

B 新建 TextEdit 空白文档，直接 typeText，失败后正文读回为空，随后关闭测试空文档。业务 FAIL。首包 down=0，keyboard_failure=window_scope。该阶段位于焦点检查之后，包含路由、窗口边界、遮挡和窗口命中检查。没有证据判定具体哪一子项。第二次 lookahead 在发送前取消。

[脱敏诊断](events.csv)共 6 次 HTTP 200，推理用量均为零。另有一次未发送。没有证明泛化或修复成功。
