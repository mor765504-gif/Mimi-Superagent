# 2026-12-18 · fafedab 真实验证

固定安装版 fafedabd56e72eb925369972b98ef9bc628bf7b6。运行前冻结 [题目](plan.txt)、[靶窗源码](Scenes.swift)和[哈希](freeze)。每项仅一次，12 秒上限，单窗口、按钮名留空，Flash None。复用钥匙串。见[脱敏诊断](events.csv)。

A 四次 mouseDown 均来自 Mimi Dev 进程 34052，独立靶窗依次记录四次 hit true。业务 PASS。工具为四次普通 click 及 done。持续语义 FAIL。没有触发 check_goal，终态复核 NOT_RUN。

B 新 TextEdit 空白文档。typeText 首包失败，down=0，keyboard_failure=window_occluded。文档仍为空，关闭未保存。业务 FAIL。只启动一次请求，没有额外预取。遮挡判断命中窗口范围相交分支，没有记录遮挡者身份，无法判定是否误拦。

合计 6 次 HTTP 200，27316 输入 tokens、238 输出 tokens，推理用量均为 0。按每百万输入 2 元及输出 8 元且忽略缓存优惠估算约 0.057 元，账单未核实。
