# AssistHub Owner-Controlled Release Guard Architecture

## 1. 概述与身份分离模型 (Identity Separation)

为了消除自托管 CI runner 与生产环境 root 权限之间的耦合，本方案建立明确的权限三权分立模型：

| 身份角色 | 权限边界 | 认证方式 | 说明 |
| :--- | :--- | :--- | :--- |
| **主人 (Owner)** | 完全不受限的 root / SSH 会话 | SSH 私钥 / 专用管理会话 | **保留完全操作自由**。不增加逐条命令审批，不受本业务权限机制约束。 |
| **普通 CI Runner** | 隔离的主机非特权执行器 | Actions Runner Token | 仅执行只读测试与构建。无 sudo，无 Docker 权限，无权访问主人私钥与生产 Secrets。 |
| **受控发布执行器** | 有限的白名单服务部署管道 | OpenSSH 签名验签 (`assisthub-release-v1`) | 仅执行服务端策略 (`release_policy.json`) 允许的受限动作，拒绝任意路径与任意 unit。 |

> [!IMPORTANT]
> **绝对不可破坏的边界**：
> 1. 仓库内可修改的代码、工作流或脚本绝对不能继承任意 root 权限。
> 2. 主人交互式 root 会话不受本权限限制，保持全权控制与带外恢复能力。

---

## 2. 批准凭据规范 (ReleaseApprovalV1)

所有具有副作用的发布操作（`install`、`activate`、`rollback`）必须附带合法的 `ReleaseApprovalV1` 凭据及其 OpenSSH 签名。

```json
{
  "version": 1,
  "target_ref": "refs/heads/main",
  "commit_sha": "3e33f8b538c568ef3266dc621add19f5eddcbd11",
  "artifact_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "actions": ["install", "activate"],
  "service_ids": ["assisthub-core", "assisthub-lean"],
  "expires_at": 1791532800,
  "nonce": "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
}
```

### 字段约束
- `version`: 固定整数 `1`。
- `target_ref`: 必须匹配服务端只读策略中的 `allowed_target_refs`。
- `commit_sha`: 精确 40 位十六进制 commit 哈希。
- `artifact_sha256`: 精确 64 位十六进制产物哈希。
- `actions`: 动作子集，仅允许 `install`、`activate`、`rollback`、`status`。
- `service_ids`: 服务列表，必须全部存在于服务端只读策略配置中。
- `expires_at`: 过期时间戳（秒）。过期批次自动失效拒绝。
- `nonce`: 一次性标识符（8-128位字符），防止重放攻击。

---

## 3. 密码学签名与验签机制 (OpenSSH Verification)

- **命名空间 (Namespace)**: 固定为 `assisthub-release-v1`。
- **签名命令 (由主人在受信任工作站执行)**:
  ```bash
  ssh-keygen -Y sign -f ~/.ssh/id_ed25519 -n assisthub-release-v1 approval.json
  ```
  生成签名文件 `approval.json.sig`。
- **服务端验签**:
  通过 `ssh-keygen -Y verify -f /etc/assisthub/release/allowed_signers -I owner@assisthub -n assisthub-release-v1 -s approval.json.sig` 验签。
  - 验签通过前不解包、不执行任何受限动作。
  - 模型自报或 CI 自签名一律在验签阶段拒绝。

---

## 4. 产物安全与解包防护 (Artifact Hardening)

`release_guard.py` 内置严格的防御性解包逻辑：
1. **哈希匹配**: 验证解压前的产物文件 SHA-256 与 `artifact_sha256` 完全一致。
2. **路径穿越拦截**: 拒绝包含 `..`、根绝对路径 `/` 或驱动器前缀的文件条目。
3. **拒绝非常规文件**: 拒绝包含软链接 (symlink)、硬链接 (hardlink)、FIFO、块设备及字符设备。
4. **解压炸弹防御**:
   - 单包大小限制：`max_artifact_size_bytes`
   - 累计解压大小限制：`max_extracted_size_bytes`
   - 最大文件数量限制：`max_file_count`
5. **非 root 执行**: 解包以标准文件权限 (0644 / 0755) 写入目标目录，绝不赋予 setuid/setgid。
6. **无自带脚本执行**: 严禁执行工件中自带的安装脚本、钩子、动态模块或 systemd unit 文件。

---

## 5. 防重放与幂等机制 (Replay Prevention)

- 每个 `nonce` 记录于 `<state_dir>/nonces/<nonce>.json`。
- **重试幂等**: 若同一 `nonce` 且签名载荷哈希完全一致，直接返回已记录的幂等回执，不重复执行破坏性步骤。
- **重放攻击防御**: 若同一 `nonce` 携带不同载荷，立即抛出 `ValueError` 告警并拒绝执行。

---

## 6. 操作手册与回滚流程 (Runbook)

### 6.1 预检 (Dry-run)
```bash
python3 deploy/ci/release_guard.py \
  --policy /etc/assisthub/release/policy.json \
  --approval /tmp/approval.json \
  --signature /tmp/approval.json.sig \
  --artifact /tmp/artifact.tar.gz
```
默认以 dry-run 模式输出执行计划，不产生任何副作用。

### 6.2 正式发布 (Execution)
```bash
python3 deploy/ci/release_guard.py \
  --policy /etc/assisthub/release/policy.json \
  --approval /tmp/approval.json \
  --signature /tmp/approval.json.sig \
  --artifact /tmp/artifact.tar.gz \
  --execute
```

### 6.3 快速回滚 (Rollback)
当新版本出现异常时，可通过签署包含 `rollback` 动作的批准凭据执行原子回滚：
```json
{
  "version": 1,
  "target_ref": "refs/heads/main",
  "commit_sha": "3e33f8b538c568ef3266dc621add19f5eddcbd11",
  "artifact_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "actions": ["rollback"],
  "service_ids": ["assisthub-core"],
  "expires_at": 1791532800,
  "nonce": "rollback-20261009-001"
}
```
执行后，`release_guard.py` 将原子性地把 `current` 软链接切换回上一版本目标并重启服务。
此外，主人的交互式 SSH/root 通道随时保持畅通，可直接进行带外干预与应急恢复。
