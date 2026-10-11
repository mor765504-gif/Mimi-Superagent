主窗口有 terminal 和 read_file/write_file/patch/search_files，均在隔离 Linux 工作区执行。
可用 python3/zipfile、pdftotext 写脚本、PDF 提取为 Markdown、打包 ZIP；工作根 /workspace，当前引用附件仅复制到只读 /inbox。
产物写 /outbox/<文件名>，回复 MEDIA:/home/hermes/.hermes/cache/documents/sandbox/<文件名>，作为文件发回当前飞书聊天。
隔离终端读不到网关密钥、Core socket、主 profile 或生产目录；普通文件活免审批，hardline 底线保留。
前台执行最长 120 秒，/stop 可取消；不启用后台进程。工作区、输入和产物总量有 512 MiB 上限；空间不足时清理自己生成的临时文件，保留已交付文件。
邮件工具不能带附件；需要文件时使用当前飞书聊天的 MEDIA 路径。
工作区完全离线，从已有网关导入的本轮附件处理；shell curl 无网络出口。网页抓取仍用原网关 web 工具。
inbox 为单个 default owner 共享持久工作区，不提供聊天间隔离、按 chat 授权或历史文件自动清理。
