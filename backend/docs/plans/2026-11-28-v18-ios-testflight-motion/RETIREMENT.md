# VNext18 · 权威源码收敛、架构退役与私有归档
2026-11-29。STATIC_GUIDANCE / NOT_RUN。增量接续 [FULL_CLOSURE](FULL_CLOSURE.md)、[FULL_CLOSURE_GATES](FULL_CLOSURE_GATES.json)、[EXECUTION_HANDOFF](EXECUTION_HANDOFF.md)、原全部产品/可靠性/交互/发行合同及根 [AGENTS](../../../AGENTS.md)。原32席、唯一T0=C0=秘秘、原账本、已有预算和授权均不变。不新开VNext19，不为清理再立一套动态真值或产品架构。本文件针对用户提供的开发仓全量树审计，要求直接施工、逐批验证并收敛，不单独开展一轮只产报告的整理工程。

## 1. 基线及明确范围
- 当次实际读回 [AssistHub #481](https://github.com/mor765504-gif/assisthub/pull/481) head a983dab38a6269a72c1bc71174ba56f28ba18dfb，#483已合流。实际开工核对最新source/release refs、原任务与工作树、in-flight写集和owner/epoch，保留独有后续修改；不在旧main重新施工。
- 用户提供的此基线全树审计：15,190 tracked paths，原始blob文件体积697.8MB；incoming 7,495 paths/253.5MB，projects 774/249.3MB，frontend 2,331/99.9MB，research 762/27.7MB，docs 440/19.6MB，adapters 1,037/12.7MB，materials 12/12.2MB，deploy 728/9.5MB，其他1,611。incoming/mimi-product 5,486路径（4,959同字节、431差异、96现行路径不存在），incoming/mimi-ui-original 2,009（1,835同字节、174差异）；同字节合计6,794。审计估算9,791候选路径、最多约614.8MB迁出、余约83MB，非安全可删除数量、非历史Git压缩占用，也不是必须达到的体积KPI。本次指导只定向复核代码，不声称重新统计完整树。以最新实际清单、独有内容和消费者判定为准，不为凑数字删任何仍需的资产。
- 最终活跃树只保留当前秘秘实际实现、必要依赖、工具/接线、测试/fixture、正式设计与有效工程合同、可访问历史索引。历史研究仍能经受权KB按需取得实际正文；日常agent查找默认限当前产品/具体任务写集；历史资料不作为现行指导或默认上下文。历史记录和源代码的归档不是事实或要求的删除，任何仍有效的旧要求继续验收。
- 优先实施无争议且已核实的独立叶子；局部归档目标不可达只阻塞那部分，不停止浏览器、真产品、KB、UX及其余清理。不要逐文件等待人工确认已授权正常开发动作。禁止擅自删独有数据、跨仓公开私有内容、扩大权限、强推/重写共享历史或实际VPS部署。需要新仓/私有存储权限且现有授权不足时，仅登记具体恢复条件。

## 2. 真实消费者分析及批次清理
以实际Git tree+blob、动态配置、构建/安装/发行/部署清单、import/require、字符串/插件发现、资源URL、migration、生成脚本、测试及跨仓消费者为依据，建立可复用的路径处置清单。每条包括旧path/blob、canonical path/blob或归档locator/hash、类别（active/required fixture/required evidence/duplicate/superseded/unique/independent project/generated/unresolved）、实际消费者、迁移与验证证据、保留原因、owner。文件名、grep未命中、相同内容、目录名或年龄不单独证明可删；核实动态加载、历史回退、子模块/LFS、文件mode/符号链接、许可证/NOTICE及外部部署和用户资料。相同blob的冗余路径经消费者和恢复核查即可直接退役，不为相同字节再复制一套备份。差异和独有项做实际三方/版本比较、保留有效实现和资产，原固定Git引用及私有归档验证读回。独有非Git资产、必要LFS、许可、未合并有效成果及回执不得丢。原路径清理在确认新引用、检索、restore成功后进行；按可回滚的真实变更组提交，不整仓覆盖、盲删或洗历史。

### RT-A：两套incoming历史快照（P0）
原根AGENTS规定incoming不是运行权威。逐路径更新前次blob对照，修复仍从旧快照加载、测试/生成/文档引用的路径，迁出/删除所有已证实非活跃重复路径，独有差异按当前目标合入、历史归档或明确不适用。历史版本可按固定commit/path和私有权限读回；不要在另一个活跃目录重新放整套快照。对用户真实工作流及发布包做干净构建/启动和反证测试：隐藏旧树仍能工作，旧路径误命中或被重新加载必须被发现；任何未验证依赖独立保留待处理。

### RT-B：独立项目和大资产（P0）
projects/asli-video-pipeline（用户审计760/247.1MB）、freecast-ios（13/2.1MB）、publishing-helper、research/research-os（469/24.5MB）、research/jeon（293/3.2MB）、materials（12/12.2MB）分别核对真实归属、现有私有独立项目仓/知识库/资产位置及权限，不按名称猜目标仓或盲覆盖其中现有版本。独立仓迁入保持实际源码、历史/许可/必要数据、LFS及消费者兼容，核对读回/恢复后移出活跃树；历史引用保持locator。秘秘实际用的研究检索模块、评测、必要样例、原始视觉基准和KB接口仍在唯一正确入口；无需要的实验帧/中间视频不默认随产品安装、部署或Agent上下文加载。不得把另一个项目或原研究数据发布到公开仓。

### RT-C：唯一正式Agent Browser（P0，直接与RC03/B18合流）
已定向核实 a983dab3 [engine.py#L619-L725](https://github.com/mor765504-gif/assisthub/blob/a983dab3/adapters/browser_runtime/engine.py#L619-L725) 仍有WPE和legacy EgoLite/Playwright Chromium分支；[mimi_vm_runtime.py#L198-L225](https://github.com/mor765504-gif/assisthub/blob/a983dab3/deploy/mimi_cli/mimi_vm_runtime.py#L198-L225) 仍探测多种浏览器，非WPE可被归类Chromium；requirements-convergence.txt有playwright==1.64.1，是否由正式安装入口消费需查实际清单。继续原#483 RC03而非另造浏览器。WPE为唯一用户产品的Agent Browser运行内核；实际宿主/guest启动、environment binding、配置/能力探测、工具发现、browser transport、依赖、包、升级/回滚及用户交互均同一权威。先使真实WPE贯通并独立验收，随后移除正式runtime中的Chromium/CDP/EgoLite/Playwright旧分支、fallback、探针、环境变量/配置默认、文档指引及不用的运行依赖；旧配置显式迁移/不支持，不静默选择其它内核。只安装Chrome/Firefox/EgoLite/空WPE文件或伪后端绝不能显示WPE ready；WPE缺失/错误版本/不可握手/真实输入无效分别真实未就绪，其他能力继续。不误删macOS/iOS产品壳使用的系统WebKit/WKWebView或受权Computer Use系统应用。仅用于前端开发测试的Chromium/Playwright保留隔离的dev/test依赖和明确标签，不进入正式Agent Browser安装、产品能力统计或用户运行fallback；原浏览器评测历史分母及适用断言迁到WPE实测，不以删除旧测试换绿。必要隔离历史对照不进入正常运行。浏览器profile/登录态、权限、下载、旧任务、外部效果按已有迁移和对账规则保护；不强称不兼容会话可无损迁移。真WPE还未闭合的对应能力不得宣告完成或靠旧引擎假通过。

### RT-D：测试、研究、证据和施工历史（P1）
用户审计frontend/tests 1,885路径/94.4MB，evidence 748/72.0MB，必须区别可执行回归/必要fixture、不可重建历史原始结果、可重建中间产物、未修失败/当前验收输入。前两类分别保留实际测试与受权证据存储；可重建中间产物退出跟踪并由生成工具在隔离工作区重建。所有771条三轮档案、1106来源/1402关联、原24/22/120/12/历史2000/未完成真实评测、用户设计素材和前期研究与旧失败必须可检索和定位；迁移更新KB实际正文查询、任务/验收引用、source record IDs、原hash和权限，验证秘秘实际调用找到并消费，而非只索引名称。不得把原始盲题泄漏给实施者、删除失败或用生成样例替代真实历史。docs保留单一NEXT当前入口和有效合同；归档superseded/completed合同前映射尚未满足需求及验收ID到当前权威账本，明确生效范围、代替关系、历史路径/版本，独立回查；不要重写、截断原要求或宣告过期即完成。研究不因年龄自动无效。

### RT-E：VPS、发行与部署（P1）
已核实[export_candidate.py#L207-L223](https://github.com/mor765504-gif/assisthub/blob/a983dab3/tools/public_release/export_candidate.py#L207-L223) 明确依赖vps/opt-assisthub/intelligence-production/releases/30b6e21b3c940165/中64个兼容源码/迁移文件及app/Collector相关文件。先逐项核对安装/外部服务/迁移/部署真实消费者并提取唯一权威代码，迁移exporter/private-runtime-inventory、源映射、Docker和依赖锁、payload/SBOM、必要配置模板/回滚与测试，验证独立洁净安装及兼容性；历史部署副本/状态/密钥不得带入产品包，不允许直接删整个vps目录或自行覆盖生产数据库。原回滚目标和旧迁移仍必要时明确隔离引用。
已核实[.github/workflows/vps-run.yml#L46-L54](https://github.com/mor765504-gif/assisthub/blob/a983dab3/.github/workflows/vps-run.yml#L46-L54) 使用git archive HEAD并上传；它由ops/mimi-deploy触发，核对实际触发分支及deploy/gha脚本所需文件，改为与固定候选/内容hash绑定的显式最小部署allowlist，缺必要文件/意外条目/私有数据则fail。以本地CI构建/枚举/解包检查、真实安装和模拟受权目标环境核验，不触发实际部署或绕过required checks。开发测试依赖与生产安装、开发树与发行源严格区分；配对Mimi-Superagent候选同步变更映射、独立验证。不要仅靠.gitignore掩盖tracked文件或把旧副本换个名继续随发行。

## 3. RET01–RET10：永久防止架构复活
以下是原AC/RC/KB/REL/UX门禁的增量，全部仍有效；实现于已有CI/发布/晋级/KB接口和原权威账本，不能以静态清单存在判定PASS。
- RET01：每项能力/共享模块声明唯一权威源码、实际producer/consumer与真实入口；允许有边界清晰的兼容adapter和独立测试对照，但禁止第二活跃实现。独立测试实际加载路径。
- RET02：废弃架构无正常产品调用链/自动fallback/虚假ready。断开/移除旧路径、缺WPE/错误浏览器/假backend时测试必须检测错误状态；真实WPE闭合。
- RET03：废弃生产依赖、配置、构建项从真实安装及配对发布清单退役；开发测试依赖隔离。实际安装环境与包内容核对，不仅grep。
- RET04：归档前逐路径验证重复/差异/独有内容及所有实际消费者；唯一资产、授权、许可、必要历史/LFS可恢复；用读回和restore演练证明。
- RET05：历史证据的记录ID、原始正文、hash、版本、源链接、失败/未验、权限及receipt关联全部可检索恢复；真实KB查询、模型请求及回归引用保持有效。
- RET06：所有被移动/替代测试及有效历史需求与验收断言双向映射；保留原分母、负例和实际故障/效果、不得删除失败或缩小标准；适用变异反证有效。
- RET07：在洁净checkout及对应实际宿主/guest从明确依赖安装构建、恢复数据、真实用户任务、关键功能及受影响下游回归；独立T席观察实际目标结果，旧树缺失不影响。原完整产品/可靠性/设备门禁仍适用，外部条件未就绪按原状态。
- RET08：在原本地CI增加增量退役检查（canonical owner、禁用运行路径/依赖、预期生产内容、非预期重复源和旧指令复活），为合法fixture/镜像/许可复制显式有限例外及验证；人为重新引入旧runtime、旧入口、全仓打包或重复权威的非等价变异必须导致门禁失败。不能把正常相同文本/双平台adapter误判为缺陷。
- RET09：发布与部署仅显式允许清单，固定候选和manifest hash、来源锁、包内实际文件、许可证/隐私；插入非允许文件、漏必需文件、错版本时独立验收拒绝。保持现有真实release policy。
- RET10：默认工作区检索、Agent上下文、构建和发布排除归档历史与独立项目；具体研究/恢复任务通过授权明确引用按需取回正确版本。验证当前规则不被旧合同/旧实现污染、归档仍能从实际KB检索到原件，而非隐藏研究。

## 4. 派工、合流与实际交付
不增加固定席位，不让清理阻塞#483。T0沿32席、现有write set与共享接口owner，滚动分派：
- W05–13接RT-C（WPE先真实闭合及去旧运行路径），W18/W16/W20复验工具/权限/业务消费者；T02/T03独立验证。与已派RC03/B18共用写集，不派竞争修复席。
- W24/释放W席处理RT-A、RT-B、RT-E的独立迁移批次及最小部署清单；W09/W13/W22及相关原模块owner负责VPS/环境/配置消费者；T04/T02独立干净安装、发行、归档恢复。
- W03/W04、E01–03与相关W处理RT-D、KB真实检索/历史门禁映射；T01/T04独立复核。W17/W21/W23保护设计原件、GenUI/交互/原视觉与实际人体工学，不因清理中断当前UX。共享CI/exporter/registry由T0指定单owner。
- T0按原协议冻结每批实际清单与目标，已核实重复及可重建项直接施工；迁移批次先验证新消费者与恢复，再退旧路径；每批固定candidate、写集、证据及独立验收、可回滚，保留原在途工作，不另建ledger。依赖分析、归档、真正运行接线、原UX/REL并行，缺局部授权继续其余。
最终报告：当前固定源与候选、实际保留/迁移/归档/删除重复路径数与字节（不重复计）、各批次内容hash/真实可访问locator及恢复证据、差异项与独有资产处置、旧runtime/配置/生产依赖的实际退役、原验收映射与RET01–10逐项真实回执、配对发布/部署包allowlist和本地CI结果、剩余阻塞与回滚；不以体积下降、Git成功、静态清单或测试数量代替可运行产品。原698MB附近/83MB只是审计估计，不强行完成。全部新增门禁NOT_RUN；本次仅指导提交，不执行产品代码、归档、删除、迁仓、合并、部署或测试。
