# 可编辑架构图

所有文件为Mermaid源，可在支持Mermaid的Markdown环境查看。每个框表示逻辑责任，不表示独立常驻进程。图内没有当前健康状态或运行数量的断言。

- [architecture.mmd](architecture.mmd)：全局架构。
- [calendar_flow.mmd](calendar_flow.mmd)：日程闭环、回读与异常。
- [control_plane.mmd](control_plane.mmd)：112条需求到运行健康、事故与处置。
- [release_dependencies.mmd](release_dependencies.mmd)：发布主线与并行支线。
- [work_package_dag.mmd](work_package_dag.mmd)：86个工作包的完整依赖；机器权威来自WORK_PACKAGES.json。

发布图用于概览。程序校验使用WORK_PACKAGES.json的细粒度依赖，不按图的版面位置推断可立即开工。Mermaid源本包未在浏览器中渲染验收。
