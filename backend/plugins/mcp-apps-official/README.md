# Mimi 内置官方 MCP UI 扩展包 (`modelcontextprotocol/ext-apps@2.0.4`)

本扩展包直接纳入官方 `modelcontextprotocol/ext-apps` 的 **15 套可运行 MCP Server 示例**与 **4 套官方 Skills**，通过官方 `@modelcontextprotocol/ext-apps/app-bridge` 接入 Mimi 现有 GenUI（与 25 个 `mimi-ui/1` 基础组件协同）及 MGRS 权限/执行链路：

```text
15 套官方 MCP Apps -> 标准 @modelcontextprotocol/ext-apps/app-bridge -> Mimi 现有 GenUI -> MGRS 权限与工具执行
```

## 15 套官方内置 MCP Servers（锁定版本 & 按需启动）
- **可视化 (3)**：`map` (`@modelcontextprotocol/server-map@2.0.4`)、`threejs`、`shadertoy`
- **数据分析 (4)**：`cohort-heatmap`、`customer-segmentation`、`scenario-modeler`、`budget-allocator`
- **知识与文档 (2)**：`wiki-explorer`、`pdf`
- **多媒体 (4)**：`sheet-music`、`video-resource`、`say` (`uv`, `mcp==1.26.0`, `pocket-tts==1.1.1`)、`transcript`
- **工具 (2)**：`qr` (`uv`, `mcp==1.26.0`, `qrcode[pil]==8.2`)、`system-monitor`

## 4 套官方 Skills（已安装到 `.claude/skills/` 与本扩展包）
- `add-app-to-server`
- `convert-web-app`
- `create-mcp-app`
- `migrate-oai-app`
