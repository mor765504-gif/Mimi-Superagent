# 会议文本域授权与恢复：验收记录

2026-11-05。产品提交 db794bb6d18de1365b842dbf994ff8f1590223b3，叠加在 PR9 的72f846a之上；不合并、不部署、不公开仓库。[English](VALIDATION.en.md)

## 交付范围

六个公开操作 load_transcript/save_transcript/get_minutes/confirm_action/receipt/receipt_by_key 与后台 asr_archive_commit，使用当前 enterprise_meetings 操作授权，并与现有转录、行动、原始材料、处理审批及人工确认权限取交集。复用同一 Core、Store、Policy 和原生适配器，无新权限库或新 MCP 服务。

权限在保护读取前及原提交围栏内复核。confirm_action 已提交的任务、intent、receipt 不会被通用“提交后撤权”包装误报为未接单。receipt-only 权限可以独立恢复已接单结果，不要求重新生成纪要或重新确认。

前端区分配置可用和权限证明；缺证明禁用。纪要生成不再被当成离页可取消读取。关闭视图释放展示、watch、监听、播放器等资源，正在结算的确认保留 IndexedDB 租约直到回执写入。新 intent 名字空间含 profile；旧记录保留并标明需核对，不自动迁移到其他 profile、不自动重发。新状态文案提供中英文。

## 验证

| 范围 | 结果 |
| --- | --- |
| 后端支持路径 | 97 项通过；有限安装检查12项通过 |
| 前端相关路径 | 76 项与两组投影通过；独立新增聚焦复核11项通过 |
| 实际 Core/App/Chrome 文本链 | 转录保存→纪要持久化→用户确认→真实任务/回执，通过 |
| 后台 ASR 跨进程 | 31/31通过，零跳过：单 Core+Broker owner、独立 MM 进程、真实 FD guard |
| 检查入口 | 同步父分支后，完整 superagent check 退出0；八个必跑阶段和收集阶段全部通过 |

测试组有交集，不相加。文本浏览器结果中任务=1、intent=1、持久纪要=1；只读回执权限恢复未重提任务，最终 IDB 连接和 watch 均为0。覆盖权限拒绝、确认回包跨离页结算、同ID不同profile、旧记录保留及重复进出清理。

ASR 使用当前 PORT336 的实际 owner/FD 拓扑，保留进程死亡、重启、丢响应、单次POST、回执和重放断言，增加操作撤权、身份变化及提交时撤权。原旧夹具13/27失败源于未配置 delegated_factory，失败证据保留；没有放宽门禁、恢复 root MM 读路径或以固定成功替代它。ASR 与浏览器是分别验收的两条证据链。

原产品快照3acf8a04同步父分支后成为db794bb6；25个本包文件逐一一致，随后又实际重跑完整检查入口。PR9已接受的七模块首页、概览、素材和动效保持。

## 复现及界限

使用仓库要求的独立 Python 与 Chrome：

```sh
python tools/superagent.py check --python /path/to/venv/bin/python
```

该现有 CI 入口包含 meeting authority 聚焦检查、权限投影及实际候选浏览器；未改 workflow。详细本机证据保留在该工作树 .local/mcp-meetings-*、.local/meetings-asr-port336-acceptance.log 和 .local/root-meetings-rebased-check.log。

真实 Core writer/权限/转录/纪要/task/receipt 被执行；generator、外部模型及原生/provider 传输按场景使用 synthetic。这不证明生产、真实 provider、跨 UID 隔离或实时语音。生产 meeting_audio host 在基线中缺失，本包继续明确未配置；音频 host 建设仍未完成。

本包没有 schema 迁移。回退源码时保留已有任务、归档、intent、receipt 和历史，不自动重授权限或删除数据。生产行为切换须另行展示具体计划并等待批准。
