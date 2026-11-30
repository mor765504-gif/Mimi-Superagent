# Safety notice · 安全说明 · 安全說明

Mimi is an agent harness that may interact with user-selected tools, local files and configured external services. Treat model output as fallible. Review permissions, proposed actions and actual receipts, especially for irreversible or externally visible operations. A successful approval is not a delivery receipt. Use a separate test workspace for experimental features, and verify backups before relying on recovery.

External model and tool calls may transmit selected data to the configured providers. Ordinary encryption is not a guarantee of zero-access inference. Do not publish API keys, cookies, session databases, private materials or unredacted logs. See [publication boundaries](docs/PUBLICATION.md) and [operations](docs/OPERATIONS.md).

## 简体中文

秘秘可能访问用户所选工具、本地文件和已配置的外部服务。模型输出并非必然正确；尤其对不可逆或对外可见的操作，应核对权限、执行方案及实际回执。审批成功不等于交付成功。实验功能宜在独立测试工作空间中使用，恢复前应核实备份。外部模型与工具可能接收所选数据；普通加密不构成零访问推理保证。不要公开密钥、Cookie、会话数据库、私人材料或未脱敏日志。

## 繁體中文

秘秘可能存取使用者所選工具、本機檔案及已設定的外部服務。模型輸出並非必然正確；涉及不可逆或對外可見的操作，應核對權限、執行方案及實際回執。審批成功並不等於交付成功。實驗功能宜在獨立測試工作空間使用，並於依賴復原功能前核實備份。外部模型及工具可能接收所選資料；一般加密並不構成零存取推理保證。切勿公開金鑰、Cookie、工作階段資料庫、私人資料或未移除敏感資訊的日誌。
