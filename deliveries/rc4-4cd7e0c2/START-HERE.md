# 秘秘 / Mimi — 4cd7e0c2 候选版

尚未批准公开；仅供 C0 私下验收。应用为 arm64、ad hoc 签名，未公证；Gatekeeper 可能拒绝。物理界面尚未验收。

从 `Mimi-Mac-4cd7e0c2.tar.gz` 解压到空目录，在该目录运行：

```sh
python3 mac/release.py verify --package "$PWD"
mkdir -p "$HOME/Applications"
python3 mac/release.py install --package "$PWD" --apps "$HOME/Applications" --setup --python /python3.13的绝对路径
```

需要 Python 3.11–3.13、pip、网络依赖及固定内核；可附加 `--kernel-archive /固定内核归档绝对路径`，安装器仍会校验固定哈希。首次安装拒绝覆盖已有状态。完整升级、回滚和工具说明见包内 `Mimi.app/Contents/Resources/source/docs/OPERATIONS.zh-CN.md`。外部工作目录须单独备份；跨目录／跨用户恢复不支持。

Not approved for public release. ARM64, ad hoc signed and not notarized; Gatekeeper may reject it. Physical UI acceptance is pending.

Extract `Mimi-Mac-4cd7e0c2.tar.gz` into an empty directory and run the commands above, replacing the Python placeholder with an absolute Python 3.11–3.13 path. Setup needs pip, network dependencies and the pinned kernel; `--kernel-archive /absolute/pinned-archive` is optional and remains digest-verified. Existing state is not overwritten. See `Mimi.app/Contents/Resources/source/docs/OPERATIONS.md` for upgrade, rollback and tools. Back up external workspaces separately; cross-home/cross-user restore is unsupported.
