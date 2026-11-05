# 秘秘 RC3 可体验工作区

入口：http://127.0.0.1:18280/login

配套前端/Core/宿主源码：06f3bf4cec61f090cf7039920bf349ea8336f9cc。复用 Hermes 内核：c07501ec411b5364e5b12b7258c25a6a4c758545。秘秘自行启动和管理内核，无须另开 Hermes 服务。

已观察到真实模型派工接单并走到 SATISFIED，实际结果 valid/verified；新合成财务文档的中文收入、英文资产问题返回引用，两处引用实际打开并读取 PDF。新界面修复工具空泡、窄屏重叠和 Today 旧日期，保留旧数据与同一工作区；具体实际完整回执还在汇总。

尚未通过：旧文档“打开原文位置”单元格按钮仍禁用（答案引用查看器已通过，两者不能混同）。工程三端剩余失败正在定点处理；Mac 物理及完整发布包验收尚未完成。本交付是可体验中间候选，不是整体完成。

本目录启动器：python3 mimi-rc info / start / stop。登录码保存在本机私有 state/authority/local-password，不含在交付文件中。旧快照保留；请使用这个版本的启动器。

English: RC3 owns its Core and pinned Hermes kernel. The paired source is 06f3bf4c. Actual model delegation reached a verified result and two new synthetic finance citations opened their PDF sources. The old document cell-source button remains disabled; final engineering, physical Mac and release-package acceptance remain open.
