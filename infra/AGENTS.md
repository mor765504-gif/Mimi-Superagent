# RuncaiHub 接手约定

先读 `docs/production-state.md`、`docs/architecture.md`、`clients/README.md` 和 `docs/runbook.md`。历史文档按其日期、组件和设备范围使用。

- 默认分支 HEAD 不等于全部组件的实机版本。每次说明“当前”状态时列明来源和最后验证时间；没有现场读取就注明依据部署记录。
- 区分 GitHub 代码、VPS checkout、安装模块、运行配置、正式订阅和客户端最终配置。基础 V2 订阅末尾 DIRECT，u1 Mac 持久覆写后末尾 HK；不可外推到其他设备。
- 先核对现有分支、提交关系与部署记录，再改仓库；不丢弃并发修改，不使用 force push、reset 或 rebase 重写既有历史。
- 仓库整理不触发 VPS/Mac 操作。安装、生成、发布、刷新、服务重启及系统变更各自需要明确任务范围。
- 不重跑初始化覆盖凭据；不删除在用的 AI 身份或旧 8444；不擅改 IP、DNS、netplan、WireGuard、SSH、Caddy 443 或 AssistHub。
- 真实私钥、UUID、password、私有覆写及完整订阅 URL 不复制到一般文档、测试、日志或答复。原订阅登记表按既有私有授权保留。
- 测试 fixture 不等于设备配置；服务器回环测试不等于设备入口验收；历史通过不等于本次复测。报告实际执行的检查及未执行项。
- 更新生产说明时同步入口和客户端差异。方案、已实现、已安装、已发布、已启用、已验证分别标注。
