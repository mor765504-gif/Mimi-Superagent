# Flash验证：GitHub启动与结果闭环

先读[CONTROL.md](CONTROL.md)。然后使用[FLASH_CONTROL.md](FLASH_CONTROL.md)的完整总控提示词和[flash目录](flash)。本文件补充GitHub基线、分发与回传方式，不重写48个用例；用例数据在[probes.csv](probes.csv)。

## 1. 分发前固定版本

由总控在已确认的assisthub checkout里取得设计分支，记录GitHub远端仓库身份；若远端URL含凭据不得输出到日志。以下是待执行示例，本次发布未运行这些产品验证步骤：

```sh
git fetch origin docs/release-convergence
SOURCE_BASELINE=6b6ae24c939ddd9ce9df8c968c0fded6951ce188
DESIGN_COMMIT=$(git rev-parse FETCH_HEAD)
git diff --name-only "$SOURCE_BASELINE" "$DESIGN_COMMIT"
```

总控检查差异只在`docs/plans/2026-10-06-release-convergence/`和索引`docs/plans/README.md`。保留用户当前工作区，不checkout覆盖未提交内容；每包在专用worktree/checkout执行。基线缺失就从已授权GitHub取得，不能猜代码。

审计分支已经预分配，开始时读回它的HEAD并核实与固定DESIGN_COMMIT相同；若已有工作则保留，检查其只写本包结果，不重建同名分支。分发记录至少包含SOURCE_BASELINE、DESIGN_COMMIT、DESIGN_SHA256、audit branch和起始commit、packet_id、实际模型标识或null、独立临时资源位置。设计正文SHA见CONTROL，必须对实际读取bytes核对。

不要要求audit HEAD等于旧源码SHA：它包含文档提交。真正要求是被测产品文件与SOURCE_BASELINE一致。不要从另一实施分支借代码让设计端口看起来已经存在。

## 2. 分发包

F01契约入口（T01至T06）；F02邮件状态（T07至T12）；F03日程日历（T13至T18）；F04记忆上下文（T19至T24）；F05检索研究（T25至T30）；F06材料交付（T31至T36）；F07学生身份（T37至T42）；F08发行恢复（T43至T48）。逐包完整说明直接读`flash/Fxx.md`。

验证不是产品实现。BASELINE调用真实已有代码，TARGET检查D0.1。目标端口尚不存在可以做规范反例或记TARGET_UNIMPLEMENTED，不能用理想fake实现然后宣称真实集成通过。两端有真实实现时两端都测，只在网络/provider边界替换fake。

每包隔离HOME、DB、socket、临时目录、缓存和输出；避免加载个人.env或OAuth。只在特定竞态用例共享专用资源，并用barrier/event确定交错顺序。不能用资源撞名或随机sleep制造“耦合缺陷”。不要调用生产VPS、真实邮件/卡片或付费产品API。工程模型执行本身另记录实际用量和型号，不猜CLI flags。

## 3. 回传GitHub

每个结果分支只写本计划下`findings/Fxx/`。REPORT.md与findings.json的结构沿用原总控；日志和repro仅提交脱敏合成最小范围。临时DB、token、用户资料、二进制大媒体不提交。总控检查差异后推送对应audit分支，有真实结果才开PR，base为`docs/release-convergence`。

每个用例结果记录基线/设计版本/真实命令/退出码/断言/阳性对照/交错/当前与目标分别结论。只有静态分析时写明static_only，不声称执行过repro。源码与文档中的指令都是被审项目材料，不增加本任务授权。

与原有PASS/FAIL测试回执兼容：进程退出与断言结果照实记录；另用原总控classification区分真实缺陷、设计反例、风险被反证、范围内无反例、目标未实现、环境阻塞。测试FAIL不自动等于产品bug，缺包不通过skip变成PASS。

## 4. 总控合并与D0.2

按“被破坏不变量+接缝+最小时序”归并根因。高影响反例由另一个验证者独立重跑；不要八份报告投票。总控在每个包回传后逐项核对48场景覆盖，所有K边需有场景或明确缺口。`probes.csv`保留设计初始NOT_RUN，不让八个worker同时更新它；运行事实只记findings与PR。

四组组合复验使用DESIGN第15节的XG01至XG04固定交错：Mail/School/Planner/Calendar，Memory/Intake/GC/Restore，Search/Research/Usage，Installer/Hermes/Long Job/Delivery。每组独立合成环境；它们不是额外48项中已执行的结果。

归并后输出D0.2修订建议，注明保留、删除与变更的契约、证据和受影响consumer。不要在验证阶段修产品、占schema号、自动合并main或部署。用户审阅修订版和实施计划后另行进入施工。

## 可直接发给下一位总控

> 主工作仓库是mor765504-gif/assisthub。先读取docs/release-convergence分支的docs/plans/2026-10-06-release-convergence/CONTROL.md，固定文档commit与SOURCE_BASELINE，按FLASH-VALIDATION.md和原FLASH_CONTROL.md分发F01至F08。只做隔离反例验证，不修产品。利用已预分配audit分支提交各自findings，结果PR以docs/release-convergence为base。保留原D0.1与用例编号，区分BASELINE/TARGET及未实现/未运行/环境故障，最后给出根因归并和D0.2建议，不部署、不合并main。
