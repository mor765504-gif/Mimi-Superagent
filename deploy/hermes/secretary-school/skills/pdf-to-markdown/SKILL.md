---
name: pdf-to-markdown
description: 指定 PDF 教材入学前的内置离线转换与缓存学习流程。
---

用户上传 PDF 并明确授权学习目标后，可信学校入口必须先完成 PDF→Markdown，才创建本次入学授权。仅上传、普通聊天或模型建议不构成授权。此步骤由 Core 进程的 reader 自动执行，不需要你调用 terminal、skill_manage、外网转换器或新增模型工具。

内置转换使用固定 `markitdown[pdf]==0.1.8` 的 `PdfConverter.convert`，仅接收 pypdf 拆出的单个物理页 BytesIO。不用 URL、通用文件检测、插件、Azure 或 llm_client。pypdf 负责加密/文本预检和物理页定位；表格及版面转换使用库实现，不自行猜测结构。

转换后的 Markdown 按物理页和 part 分块，存入现有 Core blobs/units。`page_index`、`part` 都从 0 开始；文本标题的 PDF page 从 1 开始，绝不代表印刷页码。原始 PDF 字节 SHA-256、转换版本、页 Markdown hash、原提取文本 hash 和缓存 unit hash 保持可追溯。模型只学习被授权、被选定的缓存 Markdown 单元；后续 study 不再转换原 PDF、不发送 PDF 字节或页面图片。

旧纯文本 PDF 缓存、授权及已学记录保留；继续学习需要用户重新上传并明确授权，生成独立的转换缓存版本。不得重写旧 manifest、抹除进度或将旧笔记冒充新转换验收。

扫描/空页、加密、转换失败或缺依赖必须停止入学，明确说明不支持，不能假装已读。没有 OCR。转换能改变空白、阅读顺序或表格表达，不代表人工逐字校对完成；发现缺失、乱序或歧义应保留 unknown，引用必须匹配实际缓存原文。不要声称固定 token 节省倍数。

继续使用现有五工具：enroll_learning_book、study_book、get_learning_progress、query_learned_material、manage_learning。默认一次最多三个单元，选定范围完成不等于整本完成。学习授权、撤回、取消及引用验证仍由既有 Core 边界执行。
