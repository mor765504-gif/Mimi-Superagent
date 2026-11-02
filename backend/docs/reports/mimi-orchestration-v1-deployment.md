# Mimi 原生调度 v1 部署记录

状态：网关安装与启用完成，已安装代码的独立 scope 真实 DS A→C canary 通过；生产网页/API真实收单和外部消息交付未计为已验证。

## 已执行的部署

用户明确授权部署。[PR451](https://github.com/mor765504-gif/assisthub/pull/451)已正常合入main `7dd188106c7bf9a50b45dc885c036b3b8f7a0fe0`。部署前补充了子会话 context 清除 C0 `_TURN` 的最小修复（`8006087`），保留 profile/session 上下文；独立定向回归1项通过。没有重跑已接受的69项fixture或此前真实DS差量。

[部署运行41484950382](https://github.com/mor765504-gif/assisthub/actions/runs/41484950382)使用 `42ae2f526b11e828bedee63efbc6accfb6df384c` 归档：安装mimi_orchestration插件、venv专用.pth、11个已预检原生源文件的四组patch；仅在现有default配置追加插件、当前启用平台工具及managed profile/environment/resource配置。实际安装内容包含已合并产品源码和live_prototype实际容量证据字段修正。

部署前实时API、control socket、当前PID持久原生记录及后台工具检查均为0。使用原生drain暂停新入站，确认安静后停止服务；检查cgroup为空及新clean_shutdown标记，再原子安装。原PID1457756，新PID1787235。服务hermes-gateway-7944f2ae.service重新active；原enabled状态不变。

DS主路由保持deepseek-official/deepseek-flash；原生委派保持openrouter/deepseek/deepseek-v4.1-flash；生产容量沿用1，没有照搬原隔离并行测试的容量2。人物、原工具范围、Core、其他业务配置及D0.3账本未被替换。六个mimi控制工具注册成功，当前启用的wecom/api_server平台allowlist包含该工具集；工具可见不等于对应HTTP路径已具备trusted C0上下文。

## 实际验证及边界

canary直接导入已部署的Hermes源文件和插件，在独立home/锁/状态库中使用生产DS配置与容量1；只在内存借用现有DS凭据，原生dotenv加载限于私有scope，不加载生产渠道token。真实MessageEvent进入GatewayRunner/TurnRunner，由真实DS C0提交A→C；driver不派工、不替换provider回复。A和C均generation1、SATISFIED，C在A结果后自动启动。驱动计时18.462秒至成功，不代表部署总耗时。

[后置只读检查41487433782](https://github.com/mor765504-gif/assisthub/actions/runs/41487433782)核对同一新PID、gateway状态running、drain标记已移除、API健康及当前原生/managed在途计数，详见[脱敏证据](mimi-orchestration-v1-deployment-evidence.json)。没有向真实企业微信/Lark用户发送测试消息，也没有把独立scope canary称作生产用户收件验证。

生产API adapter的直接会话路径与TurnRunner可信上下文不同。本次仅确认API工具可见，**production_api_intake仍为UNVERIFIED**；不据此宣称网页/API调度链已贯通。原真实DS差量中B精确输出未满足的失败继续保留，不放宽verifier。

## 备份与恢复

本次私有备份目录为`/root/runcaihub-backups/mimi-vnext-20261103T004818-rej_ad3t`，含仅本次文件的备份、manifest和原unit状态；配置原文/凭据不入Git。回滚只恢复本次实际写入且未被别人并发改变的文件，保留所有追加SQLite表、输入、原始回执和既有业务数据。回滚前保持drain并收取在途至quiet，不能先移除唯一收取器。该次部署未触发回滚。

## CI环境事实

部署前Linux runner的三个失败均在pip安装依赖时Errno28，相关产品suite未开始；Mac/engineering相关检查成功。实际preflight磁盘389MB可用、inode使用17%，本次小范围安装成功，没有开展无关缓存/数据库清理。没有把这些CI未执行检查改称通过。正常PR合并和已观测部署分别记录，不声称所有CI均绿。
