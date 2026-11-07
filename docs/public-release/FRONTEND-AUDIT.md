# 前端公开导出审计

结论：可以在私有目录生成保留实际界面、全部产品 JavaScript/CSS 与 Python feature adapter 的中性化诊断树。不能把此次结果标为已批准公开；尚需对剩余示例叙事作人工检查，并补做真实浏览器渲染检查。没有执行发布、推送、历史改写或生产操作。

## 边界与依赖

已先读取 `frontend/AGENTS.md`，按当前任务只实施公开导出边界，不执行其中旧施工调度、部署或跨仓发布流程。远端树有 2,009 个前端文件，其中 `tests/features` 占 1,634 个，包含历史截图、回执、补丁、宿主材料和多轮验证记录，不能把整个目录当作普通单元测试发布。

| 范围 | 处理 | 原因 |
| --- | --- | --- |
| `frontend/index.html`、`web/**/*.js`、`web/**/*.mjs`、`web/**/*.css` | 保留，并实施下述有限变换 | 实际 UI、共享组件、运行时与交互 |
| `frontend/server/**/*.py` | 保留 | 实际 HTTP host、认证边界和 feature adapter |
| `frontend/contracts/seats.json`、`contracts/common/action-map.json`、`contracts/genui/*.json` | 保留 | 产品数据契约 |
| `frontend/prompts/genui/{capability.md,examples.json,catalog.generated.*}` | 保留 | 生成式 UI 运行和导出的输入 |
| 构建注册表、导出 GenUI、集成 host 三个工具 | 保留 | 产品构建与显式集成入口 |
| 任意深度 `LICENSE`、`LICENCE`、`NOTICE`、`AUTHORS`、`COPYING`、`COPYRIGHT` 及常见后缀 | 原文保留并由统一归属门禁检查 | 不能将归属信息当个人信息删改 |
| `frontend/docs/**`、`source-lock.json`、旧 README/AGENTS/调度提示词 | 不导出原文 | 内部施工、源引用、历史状态 |
| `frontend/contracts/common` 中回执、报告、补丁 | 不导出 | 不是运行契约 |
| `frontend/tests` 中历史证据、repair/native、宿主布置、CDP脚本 | 不导出 | 环境与会话泄露风险；不是产品实现 |
| 明确审核的 12 个既有 Node 测试文件 | 保留 | 仅依赖产品模块和 Node 内建库；运行通过 |

两个实际入口依赖 `docs/worklines/index.json`：`tools/build-feature-registry.mjs` 与 `server/app.py`。规则生成 `contracts/features.json`，只保留 30 项稳定的 `id` / `feature_id`，并同时重定向两个入口。内部 branch/guide/task/name 等字段不会进入候选。构建实际生成 28 个存在的 Web feature entry；其余项目为 server-only 或无独立 Web entry，未伪造缺失模块。

`server/features/gu_injection/feature.py` 在导入时需要后端共享模块；其它 adapter 也可能使用 Core 模块。新的 `tools/serve-public.py` 明确把同级 `backend` 和 `backend/core` 放入 import path，随后运行原 `server/app.py`。不能声称独立前端目录无需后端源码即可启动。

## 中性化变换

| 文件/位置 | 精确范围 | 替代内容与保证 |
| --- | --- | --- |
| `web/shell/prototype.js` 的组织根对象、组织根文字、首次欢迎语 | 按固定结构限定三个显示位置 | `演示用户` / `你好，演示用户`；不全局替换同字形的普通形容词 |
| 同文件 `SIDES`、`FEED`、`TRACK`、`GOALS`、`CONNECT`、`MEMORY`、`POOLS` 常量 | 逐个找到单一声明，做不执行 JS 的括号/引号平衡替换 | 使用明确合成样例，保留原 ID、字段 shape、状态与交互入口 |
| 同文件 `ATLAS_IMAGE` | 只接受审查过的一个 PNG SHA-256，变更则拒绝导出 | 替换成代码原创的九状态几何 SVG atlas，沿用原 crop 坐标；不删除 avatar DOM 或表情状态 |
| `web/features/preferences/feature.js` 字体加载分支 | 精确匹配单一动态 stylesheet 分支，形状改变则拒绝 | 删除远程字体请求，保留字体选择及既有系统字体 fallback |
| `web/shared/workshop/lanes.css` 首行源码来源注释 | 仅去掉指向内部文档的首行注释 | 保留所有 CSS 规则 |
| `package.json` / lock 根包名 | 仅公开包名与脚本 | 不新增产品依赖；`start:integrated` 仍保留原显式 backend/factory 启动器 |
| README | 重新生成公开使用说明 | 标明 fixture、后端依赖和验证局限，不复制内部状态记录 |

额外隐私规则由总导出器在原文 credential scan 之后统一执行。前端模块不按目录豁免 secret 检测，也不通过删除真实功能来解决敏感值。

## 媒体、字体和许可证

`prototype.js` 包含一个真正的内嵌 PNG data URL，而不仅是独立图片文件。解码后 278,957 字节，560×560，RGBA；DOM 中 image 声明的坐标系是 1254×1254。SHA-256 为 `61690db2f42d11ae5a8e3bf2d8d3952c40920ec104d0e135a230956f0924de8e`。

PNG chunk 类型为 IHDR、sRGB、eXIf、IDAT、IEND。PIL 读取到的 EXIF 字段名为 ExifOffset、ColorSpace、ExifImageWidth、ExifImageHeight。未发现作者/GPS/日期字段，不等于确认肖像、内容或再分发权。规则通过原图 exact-hash 替换消除这一未确认的原位图与元数据；原图仅留在私有输入。

`preferences/feature.js` 的运行时远程字体加载说明原 import manifest 的“移除远程字体”记录不完整。新导出没有该请求，系统字体 fallback 不分发字体文件。媒体和字体权利仍由独立许可证报告处理。原前端历史 native 目录中的法律文件亦须保留原文，不得因其处于测试目录而无声剥除归属。

## 已运行验证

诊断树位于 `frontend-smoke-monorepo/frontend`。该树用于私有技术验证，其相邻 backend 暂时指向当前私有源码，故不等同于最终公开候选验证。

| 命令/检查 | 结果 |
| --- | --- |
| `npm ci` | PASS，无产品 npm 依赖下载 |
| `npm run build` | PASS，实际注册表生成 28 个 Web feature entry |
| `npm test` | PASS，12 个既有文件，96 测试；0 fail/skip |
| `npm run test:host` | PASS，2 测试，真实 HTTP host 的 HTML/JS/CSS/health 与注册表一致性 |
| `npm run export:genui` | PASS，16 组件、3 个经 renderer 验证的例子 |
| `python3 tools/serve-public.py --fixture` | PASS，真实 loopback host 启动后已停止 |
| `node --check` 变换后的 prototype | PASS |
| 先统一 neutralize 再 frontend transform | PASS，兼容总导出器次序 |
| 164 个选定原文的 secret / opaque / 非示例 credential assignment 扫描 | 0 命中；未添加 synthetic literal 豁免 |
| Playwright 浏览器启动 | 未执行页面：环境缺少 Chromium 可执行文件；不记为 PASS |

`frontend-policy-additions.json` 给出空的、精确 literal 豁免表。未来如出现命中，必须逐文件逐 literal 复核，不能把 `tests/**` 一概加入安全名单。

## 尚未完成

1. 原 prototype 剩余合成任务/日志/组织叙事仍需人工复核；已替换发现的个人显示与高风险个人状态，但不作“无任何隐私”承诺。
2. 尚无真实浏览器页面渲染和鼠标交互证据；Node/HTTP 测试不能替代浏览器验收。
3. 最终导出树必须使用导出的 backend，再重跑上述前端冒烟。私有原 backend 上的 HTTP 成功不等于最终导出自包含成功。
4. 需要总导出器逐项验证原始 Git blob/mode、法律文件原文、依赖和全树 privacy scan；本报告不替代这些门禁。

交付实现：`frontend_rules.py`，并已同步至 `source/tools/public_release/frontend_rules.py`。公开候选生成器只导入该私有规则，不把规则和本报告复制到公开产品树。
