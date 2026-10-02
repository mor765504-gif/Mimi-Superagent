# 秘秘 Lark UI 施工方案

日期：2026-10-02  
状态：已批准设计，待施工  
视觉权威：[VISUAL_SPEC.md](VISUAL_SPEC.md)

## 1. 目标

只改秘秘在飞书里的呈现层：

1. 结果卡片；
2. 工具进度卡片；
3. 普通回复与系统提示；
4. 结果卡片按钮的原地状态更新。

不重写 Core，不改变业务工具、模型路由、权限、审批语义或人物卡。GitHub 合入不等于部署。

## 2. 当前基线

设计读取时 main 基线为 `371972892012bec7d1dcc0dc20faaa674bfef935`。施工开始必须以最新 main 为准，比较该基线之后与 `deploy/hermes/`、飞书 adapter、相关 patch/test 的变化，不 reset、不覆盖新工作。

现有可复用资产：

- `deploy/hermes/feishu_task_cards.py`：现有进度卡纯渲染、Turn 状态、同一 message 原地 patch、品牌 logo 与工具中文名。
- `deploy/hermes/patch_hermes_feishu_task_cards.py`：Hermes Feishu native task-card 接线，带 `--check` 与源码漂移拒绝。
- `deploy/hermes/test_feishu_task_cards.py`：已有进度卡测试。
- Hermes 原生 Feishu adapter / card action 链：必须复用，不另建 webhook 或第二套消息服务。

## 3. 工程结构

只在 `area/secretary` 施工，一个主要 writer。

建议新增：

- `deploy/hermes/feishu_card_style.py`
  - 设计令牌
  - 深浅色
  - 稳定 tile 颜色映射
  - 公共小构件

- `deploy/hermes/feishu_result_cards.py`
  - ResultView 校验
  - 结果卡纯 JSON 渲染
  - 统计、分组、折叠、按钮布局

- `deploy/hermes/feishu_ui_delivery.py`
  - 一轮最多一张进度卡 + 一条结果
  - 结果卡 message_id / revision
  - 按钮 available / selected / text_replied 状态
  - 重复点击、迟到回调、重启恢复
  - 不拥有业务权限

- `deploy/hermes/patch_hermes_feishu_ui.py`
  - 最小接线到当前 Hermes 源码
  - 安装上述模块
  - 复用原 card action / final send
  - `--check`、重复执行安全、源码漂移拒绝

对应新增定向测试，不新建服务、不新建数据库。

## 4. 数据边界

模型只提交语义结构，不提交任意 Card JSON、chat_id、权限或 action command。

最小结构：

```
ResultView
  conclusion
  groups[]
    title?
    rows[]
      title
      subtitle?
      tile?
      status_class: ok|maybe|todo|bad|info
      status_text
      source_url?
  question?
  buttons[]?
  detail_document_url?
```

统计数字由程序从 rows 计算，不能让模型自己填。

同一 tile 文本必须跨卡片稳定映射颜色，不使用 Python 随机 hash。

按钮点击只等价于“用户发送了该按钮文字”，不得因此获得 P2/P3、Core approval、shell 或其他额外权限。现有批准卡继续走原链。

## 5. 三个施工包

### U1：结果卡片 + 公共样式

先测试后实现：

- 原规范全部颜色、字号、圆角、间距；
- ≥3 同属性条目才走结果卡，按钮场景例外；
- 五类状态；
- 1–2 个按钮横排、3 个竖排；
- 关注项 maybe/bad/todo 永不折叠；
- 超过 6 行时折普通项；
- 30/31 行边界；
- 长标题、长 URL、深色模式；
- 非法 URL / 状态 / 超长状态词拒绝或安全降级。

原规范有一个样例数字冲突：标题写 11 门，但 9+1+2=12。不要擅自改用户原稿。自动测试用自洽的合成数据，真机验收时再按用户最终确认的课程数据看视觉。

### U2：工具进度卡原地重做

复用现有 `Turn` 和发送链，只换视觉：

- 去掉 wathet/green/orange header；
- collapsible panel 标题直接做状态行；
- 默认折叠；
- 展开后灰色分组，每步一行；
- logo / standard_icon 20×20；
- 右侧耗时或状态胶囊；
- summary 与状态行同步；
- 完成且有错固定为 warning 样式。

必须有精确回归：

`完成 · 4 步 · 1 步出错`

并验证 gateway 最近任务窗口之外的步骤仍不会丢。

### U3：按钮、最终发送和恢复

接到 Hermes 当前版本已有的 final-send 与 card-action 链，不另建 agent runtime。

必须覆盖：

- 首次点击；
- 重复点击；
- 两个按钮竞争；
- 用户直接打字使上一张卡变 `text_replied`；
- 旧 revision；
- 跨用户 / 跨会话；
- 接纳后 UI 更新失败；
- 接纳后进程崩溃；
- 重启后重复回调；
- 原生 approval / 其他 card namespace 不被截走。

按钮状态必须先可靠接纳再更新 UI。不能因为 UI 更新失败而重复把同一个选择喂给 Hermes。

## 6. 普通回复与系统提示

这部分是 Lark 呈现规则，不改人物卡。

- 不出卡片时最多 3 段，每段 ≤3 句；
- ≥3 条且属性相同则优先结果卡；
- 过程零碎话不单独发；
- 一轮只有第一条消息引用用户；
- 原规范三条系统提示原文保留；
- “还在做”只能用于任务实际上仍在运行的软超时，不能在任务已经终止时撒谎。

## 7. 开关和测试群

增加：

- `HERMES_FEISHU_UI_MODE=legacy|test|enabled`
- `HERMES_FEISHU_UI_TEST_CHAT_IDS`

默认 `legacy`。

`test` 只允许发到 allowlist 测试群；测试群未配置、目标不是 allowlist、或误指工作私聊时直接拒绝，不 fallback 到工作私聊。

生产部署前必须经过：

1. 本地/离线定向测试；
2. 单独测试群；
3. 电脑浅色、电脑深色、手机浅色、手机深色；
4. VISUAL_SPEC §7 八项逐条真机确认；
5. 用户确认最终视觉；
6. 另行确认部署/重启权限。

## 8. 验收状态

- `CODE_VERIFIED`：代码 + 定向测试通过；
- `DEVICE_VERIFIED`：测试群四种客户端/主题组合通过；
- `USER_ACCEPTED`：润确认视觉；
- `LIVE_VERIFIED`：获准生产启用后真实读回。

前一个状态不能冒充后一个。

## 9. 回滚

第一层回滚：`HERMES_FEISHU_UI_MODE=legacy`。

代码回滚使用本轮单一可回退 PR/commit group。Git 回滚不能删除已经产生的业务回执，也不能让已经消费过的按钮再次执行。

## 10. 最小测试命令

按实际文件存在情况执行受影响测试，不机械跑全仓：

```bash
python3 -m unittest deploy/hermes/test_feishu_card_style.py -v
python3 -m unittest deploy/hermes/test_feishu_result_cards.py -v
python3 -m unittest deploy/hermes/test_feishu_task_cards.py -v
python3 -m unittest deploy/hermes/test_feishu_ui_delivery.py -v
python3 -m unittest deploy/hermes/test_patch_hermes_feishu_ui.py -v
```

施工者必须报告真实命令和结果；本文中的命令不是测试通过证明。
