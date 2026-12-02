# T0 / AGy 交接指令（V4.5 Continuous Sweep 05）

直接施工，不再做新一轮光学设计和架构选型。先读取根 AGENTS.md、现有 NEXT、当前真实 worktree 和未合并修复。保护本地未推送成果。该提交是设计参考，不是生产补丁；从当前有效集成分支合入，仅限本轮作用域，禁止用旧分支覆盖正在进行的架构收敛。现有单一 T0 负责合流和状态，Worker 通过已授权宿主 dispatcher，禁止递归派工、平行进度账本和重开大工程。

**冻结视觉**：Computer Use 采用本目录 reference.py + parameters.json + runtime-contract.json 的紫/蓝深色 Continuous Sweep 05。原派工 V4.1 保持。禁止塑料球、固定弧、微动叶片、暂停细线、独立焦点、历史脏像素、低速长尾、高速笔直死板。禁止擅自重新生成材质、减少细节或硬编码演示路径。点击仅真实确认，保留现有无环无波纹的行为；新材质点击待实测。浅色版待用户验收，不拿深色通过替代。

**施工包 A（指针与渲染）**：定位真实消费链 frontend/web/shared/browser_runtime/pointer-beam.js、共享 optical/motion-v4.js、Mac/WKWebView 及适用客户端；只替换 Computer Use 光学路径，不破坏 V4.1。以执行参考为像素基准，复用有界材质系数和局部曲线渲染，避免逐帧布局读写、大规模 SVG 字符串、JIT 首帧阻塞、隐藏动画和重复合成。适配真实刷新率，60Hz 优先；取消位置/方向慢速缓动。高刷不乘速度，按单调时间保持光强和220ms窗口。实际显示帧数和输入延迟分别记录。Worker A 不写遥测生产者。

**施工包 B（真实输入事件）**：定位 adapters/browser_runtime/wpe_driver.py、actions.py、selkies_stream.py、lima_webdriver.py、wpe_guest_agent.py、前端 preview/通信真实接线；核实当前分支文件路径而不是复制旧分支。替换只保留最新状态的66ms轮询瓶颈，使用现有权威事件流/增量推送。真实输入坐标、单调时间戳、seq、generation、session、owner、确认状态；有限环形缓冲、按弧长采样，普通 move 合并不丢失必要轨迹，绝不合并丢弃确认点击、拖拽起终点、所有权事件。真实事件缺失时仅作标记为表现层的插值，不用算术中点或假造历史充当实际输入。不改变真实操作时序、不等待动画、不新造第二套事件权威。Worker B 不写共享光学材质。

**T0 集成**：共享边界和调用接口由 T0 先冻结；合并 A/B 到现有工作线。检查原生接管后 Web 隐藏流光仍耗 CPU 的问题；如属派工渲染，单独做不改变 V4.1 视觉的性能修复并复测。通过原有 release sync 将固定集成源同步到 Mimi-Superagent，核对 source lock 和消费者实际加载文件，禁止双仓各维护一套动画。

**独立验收**：先重新运行 reference.py 的两种调色板，核对 evidence.json 的原始 RGB 序列或明确平台像素误差。随后在实际产品窗口运行所有 runtime-contract.json 场景。保存真实连续录屏、原始帧时序、源事件与呈现时序、实际 DPR、刷新率及环境，分别测量冷启动、单路、四路压力、流式聊天、Liquid Glass 和 Computer Use。60Hz 目标整帧16.67ms，动画内部 P95 目标2ms；高刷按实际刷新率缩放预算，不把建议目标写成已通过。检查坐标权威、零人为位置等待、热点、曲线方向、长尾弧长、停顿及人工接管。使用原有回归系统和收据，禁止截图拼帧、mock、Chrome 代替 WPE 实机验收。已通过的旧非冲突 gate 不重测；受本变更影响的 gate 重开。缺少真机、浅色视觉批准或执行证据则准确标记 WAIT/UNVERIFIED，不阻塞无关可施工项。

完成后 T0 在唯一 NEXT/原验收台账记录固定提交、真实安装包、消费者、环境、实测与失败/待验项。只向用户提交实际业务截图、连续视频、实测结果、剩余问题；不能只提交设计文档或口头 PASS。
