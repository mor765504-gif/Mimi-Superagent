# 验证结果目录

本次只有准备文件，尚无任何实际Flash报告。不要把本README当作验证成功回执。

每包只拥有`Fxx/`：REPORT.md、findings.json、repro/、logs/。允许的内容是最小合成fixture、复现脚本和脱敏输出。禁止真实账户内容、数据库快照、凭据、OAuth状态、个人HOME、VPS配置、完整日志倾倒和大型媒体。

逐例JSON沿用[原总控格式](../FLASH_CONTROL.md)；另记录文档commit和结果commit定位。没有实际执行的字段为null/NOT_RUN；TARGET_UNIMPLEMENTED和BLOCKED_ENV不能填作PASS。static_only观察只支持静态结论，不冒充已复现。

每份REPORT包括：本包与版本、结果摘要、逐用例当前/目标结论、最小repro与阳性对照、违反的不变量、真实环境/命令/退出码、剩余缺口和最小修订建议。高影响问题应能被独立验证者重跑。

总控将包内结果PR合入设计分支，不允许worker互改结果、修改原设计或共享CSV。综合裁决由总控在所有可执行包回传后生成；此处不预写假的总报告。
