"""Official `@modelcontextprotocol/ext-apps` 15-Example Built-in Catalog & On-Demand Launcher Spec.

Pins exact release versions (`@modelcontextprotocol/ext-apps@2.0.4` + 13 Node.js `@modelcontextprotocol/server-*@2.0.4`
packages + 2 pinned Python `uv` servers) grouped into the 5 user-confirmed categories:
- 可视化 (`visualization`): `map`, `threejs`, `shadertoy`
- 数据分析 (`analytics`): `cohort-heatmap`, `customer-segmentation`, `scenario-modeler`, `budget-allocator`
- 知识与文档 (`knowledge`): `wiki-explorer`, `pdf`
- 多媒体 (`multimedia`): `sheet-music`, `video-resource`, `say`, `transcript`
- 工具 (`tools`): `qr`, `system-monitor`

Design invariants:
1. On-demand startup ONLY (`按需启动`): listing the catalog spawns ZERO subprocesses.
2. Honest data nature labeling: built-in demo datasets are explicitly marked `demo_dataset` and never
   impersonate real business records.
3. Official visual appearance preserved: served through standard `@modelcontextprotocol/ext-apps/app-bridge`
   inside Mimi GenUI & MGRS authority.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
from typing import Any

OFFICIAL_EXT_APPS_BUNDLE_VERSION = "2.0.4"
OFFICIAL_EXT_APPS_NPM_REGISTRY = "https://registry.npmjs.org/"
REPO_ROOT = Path(__file__).resolve().parents[2]
OFFICIAL_BUNDLE_DIR = REPO_ROOT / "plugins" / "mcp-apps-official"

EXT_APP_CATEGORIES = (
    {"id": "visualization", "label_zh": "可视化", "label_en": "Visualization"},
    {"id": "analytics", "label_zh": "数据分析", "label_en": "Analytics"},
    {"id": "knowledge", "label_zh": "知识与文档", "label_en": "Knowledge & Docs"},
    {"id": "multimedia", "label_zh": "多媒体", "label_en": "Multimedia"},
    {"id": "tools", "label_zh": "工具", "label_en": "Tools"},
)

OFFICIAL_SKILLS = (
    {
        "id": "add-app-to-server",
        "path": ".claude/skills/add-app-to-server/SKILL.md",
        "bundle_path": "plugins/mcp-apps-official/skills/add-app-to-server/SKILL.md",
        "purpose_zh": "为现有无 UI 的 MCP Server 补充标准交互界面",
        "purpose_en": "Add MCP Apps UI resources and tools to an existing MCP server",
    },
    {
        "id": "convert-web-app",
        "path": ".claude/skills/convert-web-app/SKILL.md",
        "bundle_path": "plugins/mcp-apps-official/skills/convert-web-app/SKILL.md",
        "purpose_zh": "将已有 Web 应用转换为独立运行兼 MCP App 混合形态",
        "purpose_en": "Convert an existing web SPA into a hybrid standalone + MCP App",
    },
    {
        "id": "create-mcp-app",
        "path": ".claude/skills/create-mcp-app/SKILL.md",
        "bundle_path": "plugins/mcp-apps-official/skills/create-mcp-app/SKILL.md",
        "purpose_zh": "从零构建带交互界面的标准 MCP App",
        "purpose_en": "Scaffold a new MCP App with tool + UI resource lifecycle",
    },
    {
        "id": "migrate-oai-app",
        "path": ".claude/skills/migrate-oai-app/SKILL.md",
        "bundle_path": "plugins/mcp-apps-official/skills/migrate-oai-app/SKILL.md",
        "purpose_zh": "将 OpenAI Apps SDK 应用迁移至标准 MCP Apps SDK",
        "purpose_en": "Migrate an OpenAI Apps SDK view to @modelcontextprotocol/ext-apps",
    },
)


@dataclass(frozen=True)
class OfficialExtAppSpec:
    app_id: str
    plugin_id: str
    raw_server_id: str
    category: str
    category_zh: str
    name_zh: str
    name_en: str
    description_zh: str
    description_en: str
    runner_kind: str  # "npm" | "uv"
    package_or_script: str
    bin_name: str | None
    pinned_version: str
    entry_tool: str
    default_args: dict[str, Any]
    ui_resource_uri: str
    required_grants: tuple[str, ...]
    data_nature: str  # "demo_dataset" | "live_local" | "public_sample_or_api"
    data_disclaimer_zh: str
    data_disclaimer_en: str
    env_allowlist: tuple[str, ...] = ()

    @property
    def is_demo_dataset(self) -> bool:
        return self.data_nature == "demo_dataset"

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "plugin_id": self.plugin_id,
            "raw_server_id": self.raw_server_id,
            "category": self.category,
            "category_zh": self.category_zh,
            "name_zh": self.name_zh,
            "name_en": self.name_en,
            "description_zh": self.description_zh,
            "description_en": self.description_en,
            "runner_kind": self.runner_kind,
            "package_or_script": self.package_or_script,
            "bin_name": self.bin_name,
            "pinned_version": self.pinned_version,
            "entry_tool": self.entry_tool,
            "default_args": dict(self.default_args),
            "ui_resource_uri": self.ui_resource_uri,
            "required_grants": list(self.required_grants),
            "data_nature": self.data_nature,
            "is_demo_dataset": self.is_demo_dataset,
            "data_disclaimer_zh": self.data_disclaimer_zh,
            "data_disclaimer_en": self.data_disclaimer_en,
            "protocol": "ext-apps/2.0",
            "startup_mode": "on_demand",
        }


_DEMO_DISCLAIMER_ZH = "官方演示数据集（Demo Data）：用于组件交互演示，不代表真实业务数据。"
_DEMO_DISCLAIMER_EN = "Official Demo Dataset: synthetic sample data for UI preview only, not live business data."
_LIVE_LOCAL_ZH = "本机实时输入/系统执行输出，仅在 MGRS 授权作用域内按需运行。"
_LIVE_LOCAL_EN = "Live local computation/input inside MGRS-governed on-demand sandbox."
_PUBLIC_API_ZH = "公开示例/公共 API 数据视图，非内部私有业务库。"
_PUBLIC_API_EN = "Public sample/API dataset, not private enterprise data."


OFFICIAL_EXT_APPS: tuple[OfficialExtAppSpec, ...] = (
    # 1. 可视化 (3)
    OfficialExtAppSpec(
        app_id="map",
        plugin_id="mcp.ext-map",
        raw_server_id="map",
        category="visualization",
        category_zh="可视化",
        name_zh="3D 地图 (CesiumJS)",
        name_en="Map (CesiumJS)",
        description_zh="基于 CesiumJS 与 Nominatim 的 3D 交互地理视图。",
        description_en="Interactive 3D globe and geocoding view powered by CesiumJS.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-map",
        bin_name="mcp-map-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="show-map",
        default_args={"west": 116.2, "south": 39.8, "east": 116.6, "north": 40.0, "label": "Beijing (Demo View)"},
        ui_resource_uri="ui://cesium-map/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render", "network.egress"),
        data_nature="public_sample_or_api",
        data_disclaimer_zh=_PUBLIC_API_ZH,
        data_disclaimer_en=_PUBLIC_API_EN,
    ),
    OfficialExtAppSpec(
        app_id="threejs",
        plugin_id="mcp.ext-threejs",
        raw_server_id="threejs",
        category="visualization",
        category_zh="可视化",
        name_zh="Three.js 3D 场景",
        name_en="Three.js Scene",
        description_zh="实时 Three.js 三维模型与着色器场景交互视图。",
        description_en="Interactive Three.js 3D scene viewport rendered via MCP App.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-threejs",
        bin_name="mcp-threejs-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="show_threejs_scene",
        default_args={
            "code": "const g=new THREE.TorusKnotGeometry(1,0.32,96,24);const m=new THREE.MeshNormalMaterial();scene.add(new THREE.Mesh(g,m));camera.position.z=4;return ()=>{renderer.render(scene,camera);};",
            "height": 420,
        },
        ui_resource_uri="ui://threejs/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="live_local",
        data_disclaimer_zh=_LIVE_LOCAL_ZH,
        data_disclaimer_en=_LIVE_LOCAL_EN,
    ),
    OfficialExtAppSpec(
        app_id="shadertoy",
        plugin_id="mcp.ext-shadertoy",
        raw_server_id="shadertoy",
        category="visualization",
        category_zh="可视化",
        name_zh="ShaderToy 着色器",
        name_en="ShaderToy",
        description_zh="实时 WebGL GLSL 片段着色器渲染画布。",
        description_en="Real-time WebGL GLSL fragment shader viewer.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-shadertoy",
        bin_name="mcp-shadertoy-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="render-shadertoy",
        default_args={
            "fragmentCode": "void mainImage(out vec4 fragColor, in vec2 fragCoord){vec2 uv=fragCoord/iResolution.xy;fragColor=vec4(0.36+0.4*cos(iTime+uv.xyx+vec3(0,2,4)),1.0);}",
        },
        ui_resource_uri="ui://shadertoy/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="live_local",
        data_disclaimer_zh=_LIVE_LOCAL_ZH,
        data_disclaimer_en=_LIVE_LOCAL_EN,
    ),
    # 2. 数据分析 (4)
    OfficialExtAppSpec(
        app_id="cohort-heatmap",
        plugin_id="mcp.ext-cohort-heatmap",
        raw_server_id="cohort-heatmap",
        category="analytics",
        category_zh="数据分析",
        name_zh="留存热力图",
        name_en="Cohort Heatmap",
        description_zh="同期群用户留存矩阵与指标下钻热力图。",
        description_en="Interactive cohort retention heatmap matrix and period drilldown.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-cohort-heatmap",
        bin_name="mcp-cohort-heatmap-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="get-cohort-data",
        default_args={},
        ui_resource_uri="ui://get-cohort-data/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="demo_dataset",
        data_disclaimer_zh=_DEMO_DISCLAIMER_ZH,
        data_disclaimer_en=_DEMO_DISCLAIMER_EN,
    ),
    OfficialExtAppSpec(
        app_id="customer-segmentation",
        plugin_id="mcp.ext-customer-segmentation",
        raw_server_id="customer-segmentation",
        category="analytics",
        category_zh="数据分析",
        name_zh="客户分群洞察",
        name_en="Customer Segmentation",
        description_zh="交互式客户分群散点图、聚类与特征对比。",
        description_en="Interactive customer segmentation clusters and breakdown explorer.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-customer-segmentation",
        bin_name="mcp-customer-segmentation-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="get-customer-data",
        default_args={},
        ui_resource_uri="ui://customer-segmentation/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="demo_dataset",
        data_disclaimer_zh=_DEMO_DISCLAIMER_ZH,
        data_disclaimer_en=_DEMO_DISCLAIMER_EN,
    ),
    OfficialExtAppSpec(
        app_id="scenario-modeler",
        plugin_id="mcp.ext-scenario-modeler",
        raw_server_id="scenario-modeler",
        category="analytics",
        category_zh="数据分析",
        name_zh="情景建模推演",
        name_en="Scenario Modeler",
        description_zh="SaaS 财务预测情景推演与敏感性滑块面板。",
        description_en="Interactive SaaS scenario modeling and sensitivity simulator.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-scenario-modeler",
        bin_name="mcp-scenario-modeler-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="get-scenario-data",
        default_args={},
        ui_resource_uri="ui://scenario-modeler/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="demo_dataset",
        data_disclaimer_zh=_DEMO_DISCLAIMER_ZH,
        data_disclaimer_en=_DEMO_DISCLAIMER_EN,
    ),
    OfficialExtAppSpec(
        app_id="budget-allocator",
        plugin_id="mcp.ext-budget-allocator",
        raw_server_id="budget-allocator",
        category="analytics",
        category_zh="数据分析",
        name_zh="预算分配看板",
        name_en="Budget Allocator",
        description_zh="部门预算分配比例、历史趋势与行业分位基准对比。",
        description_en="Interactive department budget allocation and stage benchmark planner.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-budget-allocator",
        bin_name="mcp-budget-allocator-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="get-budget-data",
        default_args={},
        ui_resource_uri="ui://budget-allocator/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="demo_dataset",
        data_disclaimer_zh=_DEMO_DISCLAIMER_ZH,
        data_disclaimer_en=_DEMO_DISCLAIMER_EN,
    ),
    # 3. 知识与文档 (2)
    OfficialExtAppSpec(
        app_id="wiki-explorer",
        plugin_id="mcp.ext-wiki-explorer",
        raw_server_id="wiki-explorer",
        category="knowledge",
        category_zh="知识与文档",
        name_zh="Wiki Explorer 图谱",
        name_en="Wiki Explorer",
        description_zh="交互式维基词条关联网络浏览与逐层展开。",
        description_en="Interactive Wikipedia knowledge graph link explorer.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-wiki-explorer",
        bin_name="mcp-wiki-explorer-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="get-first-degree-links",
        default_args={"url": "https://en.wikipedia.org/wiki/Model_Context_Protocol"},
        ui_resource_uri="ui://wiki-explorer/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render", "network.egress"),
        data_nature="public_sample_or_api",
        data_disclaimer_zh=_PUBLIC_API_ZH,
        data_disclaimer_en=_PUBLIC_API_EN,
    ),
    OfficialExtAppSpec(
        app_id="pdf",
        plugin_id="mcp.ext-pdf",
        raw_server_id="pdf",
        category="knowledge",
        category_zh="知识与文档",
        name_zh="PDF 阅读器",
        name_en="PDF Viewer",
        description_zh="分页渲染、文本摘录与交互式 PDF 文档阅读器。",
        description_en="Interactive PDF reader with chunked range loading and annotations.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-pdf",
        bin_name="mcp-pdf-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="display_pdf",
        default_args={"url": "https://arxiv.org/pdf/1706.03762"},
        ui_resource_uri="ui://pdf-viewer/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render", "fs.read"),
        data_nature="public_sample_or_api",
        data_disclaimer_zh="公开学术样例 PDF 或本机授权读取文档。",
        data_disclaimer_en="Public sample PDF or user-authorized local document.",
    ),
    # 4. 多媒体 (4)
    OfficialExtAppSpec(
        app_id="sheet-music",
        plugin_id="mcp.ext-sheet-music",
        raw_server_id="sheet-music",
        category="multimedia",
        category_zh="多媒体",
        name_zh="ABC 乐谱演奏",
        name_en="Sheet Music",
        description_zh="标准 ABC 记谱法五线谱排版与合成演奏播放器。",
        description_en="Interactive ABC notation sheet music renderer and MIDI/WebAudio player.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-sheet-music",
        bin_name="mcp-sheet-music-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="play-sheet-music",
        default_args={"abcNotation": "X:1\nT:Mimi Scale\nM:4/4\nL:1/4\nK:C\nC D E F | G A B c |"},
        ui_resource_uri="ui://sheet-music/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="live_local",
        data_disclaimer_zh=_LIVE_LOCAL_ZH,
        data_disclaimer_en=_LIVE_LOCAL_EN,
    ),
    OfficialExtAppSpec(
        app_id="video-resource",
        plugin_id="mcp.ext-video-resource",
        raw_server_id="video-resource",
        category="multimedia",
        category_zh="多媒体",
        name_zh="视频资源播放器",
        name_en="Video Player",
        description_zh="通过 MCP Resources (`videos://`) 分块传输与播放视频。",
        description_en="Video player loading binary MP4 chunks via MCP resources/read.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-video-resource",
        bin_name="mcp-video-resource-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="play_video",
        default_args={"video": "bunny-1mb"},
        ui_resource_uri="ui://video-player/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="demo_dataset",
        data_disclaimer_zh=_DEMO_DISCLAIMER_ZH,
        data_disclaimer_en=_DEMO_DISCLAIMER_EN,
    ),
    OfficialExtAppSpec(
        app_id="say",
        plugin_id="mcp.ext-say",
        raw_server_id="say",
        category="multimedia",
        category_zh="多媒体",
        name_zh="语音合成 (Say TTS)",
        name_en="Say (TTS)",
        description_zh="基于 Python `uv` + Pocket-TTS 的流式本地语音合成视图。",
        description_en="Streaming text-to-speech MCP App powered by Python uv + Pocket-TTS.",
        runner_kind="uv",
        package_or_script="plugins/mcp-apps-official/python/say-server/server.py",
        bin_name=None,
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="say",
        default_args={"text": "你好，我是秘秘。"},
        ui_resource_uri="ui://say-demo/view.html",
        required_grants=("tool.invoke", "resource.read", "ui.render", "process.spawn"),
        data_nature="live_local",
        data_disclaimer_zh=_LIVE_LOCAL_ZH,
        data_disclaimer_en=_LIVE_LOCAL_EN,
    ),
    OfficialExtAppSpec(
        app_id="transcript",
        plugin_id="mcp.ext-transcript",
        raw_server_id="transcript",
        category="multimedia",
        category_zh="多媒体",
        name_zh="语音转录与上下文同步",
        name_en="Transcript",
        description_zh="支持语音转录流、时间轴联动与模型上下文同步。",
        description_en="Live speech transcription view synchronized with model context.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-transcript",
        bin_name="mcp-transcript-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="transcribe",
        default_args={},
        ui_resource_uri="ui://transcript/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="demo_dataset",
        data_disclaimer_zh="官方转录 UI（支持实时上下文传输；示例会话文本标注为演示数据）。",
        data_disclaimer_en="Official transcript UI (supports live context sync; built-in sample clips are demo data).",
    ),
    # 5. 工具 (2)
    OfficialExtAppSpec(
        app_id="qr",
        plugin_id="mcp.ext-qr",
        raw_server_id="qr",
        category="tools",
        category_zh="工具",
        name_zh="二维码生成器 (QR)",
        name_en="QR Code Generator",
        description_zh="基于 Python `uv` + qrcode/PIL 实时生成高清二维码图像。",
        description_en="QR code generator MCP App executed via Python uv + qrcode[pil].",
        runner_kind="uv",
        package_or_script="plugins/mcp-apps-official/python/qr-server/server.py",
        bin_name=None,
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="generate_qr",
        default_args={"text": "https://modelcontextprotocol.io"},
        ui_resource_uri="ui://qr-server/view.html",
        required_grants=("tool.invoke", "resource.read", "ui.render", "process.spawn"),
        data_nature="live_local",
        data_disclaimer_zh=_LIVE_LOCAL_ZH,
        data_disclaimer_en=_LIVE_LOCAL_EN,
    ),
    OfficialExtAppSpec(
        app_id="system-monitor",
        plugin_id="mcp.ext-system-monitor",
        raw_server_id="system-monitor",
        category="tools",
        category_zh="工具",
        name_zh="系统监控面板",
        name_en="System Monitor",
        description_zh="实时采集本机多核 CPU、内存与运行时长的系统监控图表。",
        description_en="Live host CPU core, memory, and uptime monitor via MCP App polling.",
        runner_kind="npm",
        package_or_script="@modelcontextprotocol/server-system-monitor",
        bin_name="mcp-system-monitor-server",
        pinned_version=OFFICIAL_EXT_APPS_BUNDLE_VERSION,
        entry_tool="get-system-info",
        default_args={},
        ui_resource_uri="ui://system-monitor/mcp-app.html",
        required_grants=("tool.invoke", "resource.read", "ui.render"),
        data_nature="live_local",
        data_disclaimer_zh="实时采集当前宿主硬件与内存指标，非静态演示数据。",
        data_disclaimer_en="Reads live host CPU, memory, and uptime metrics (not synthetic demo data).",
    ),
)

OFFICIAL_EXT_APPS_BY_ID: dict[str, OfficialExtAppSpec] = {
    spec.app_id: spec for spec in OFFICIAL_EXT_APPS
}
OFFICIAL_EXT_APPS_BY_PLUGIN_ID: dict[str, OfficialExtAppSpec] = {
    spec.plugin_id: spec for spec in OFFICIAL_EXT_APPS
}


def resolve_ext_app_spec(identifier: str) -> OfficialExtAppSpec | None:
    key = str(identifier or "").strip()
    return OFFICIAL_EXT_APPS_BY_ID.get(key) or OFFICIAL_EXT_APPS_BY_PLUGIN_ID.get(key)


def bundle_digest() -> str:
    bundle_dir = OFFICIAL_BUNDLE_DIR / "bundle"
    if bundle_dir.is_dir():
        items: list[tuple[str, Path, bool]] = []
        for entry in bundle_dir.rglob("*"):
            rel = entry.relative_to(bundle_dir).as_posix()
            items.append((rel, entry, entry.is_dir()))
        items.sort(key=lambda t: t[0])
        h = hashlib.sha256()
        for rel, entry, is_dir in items:
            if is_dir:
                h.update(f"D:{rel}\n".encode("utf-8"))
            else:
                data = entry.read_bytes()
                fhash = hashlib.sha256(data).hexdigest()
                h.update(f"F:{rel}:{len(data)}:{fhash}\n".encode("utf-8"))
        return "sha256:" + h.hexdigest()
    raw = json.dumps([s.to_dict() for s in OFFICIAL_EXT_APPS], sort_keys=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def resolve_ext_app_stdio_command(spec: OfficialExtAppSpec) -> list[str]:
    """Resolve pinned deterministic stdio launch argv for an official ext-app server.

    Prefers pre-installed local pinned node_modules binary (`node <bin> --stdio`) when
    present; otherwise falls back to pinned `npx -y --silent @modelcontextprotocol/server-*@2.0.4 --stdio`.
    Python servers use pinned `uv run ... --stdio` scripts.
    """
    if spec.runner_kind == "npm":
        local_bin = (
            OFFICIAL_BUNDLE_DIR / "node_modules" / ".bin" / (spec.bin_name or "")
        )
        node_bin = shutil.which("node") or "node"
        if spec.bin_name and local_bin.exists():
            return [node_bin, str(local_bin.resolve()), "--stdio"]
        npx_bin = shutil.which("npx") or "npx"
        return [
            npx_bin,
            "-y",
            "--silent",
            f"--registry={OFFICIAL_EXT_APPS_NPM_REGISTRY}",
            f"{spec.package_or_script}@{spec.pinned_version}",
            "--stdio",
        ]

    if spec.runner_kind == "uv":
        script_path = (REPO_ROOT / spec.package_or_script).resolve()
        if not script_path.is_file():
            raise FileNotFoundError(f"Missing official Python MCP server script: {script_path}")
        uv_bin = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv") or "uv"
        return [uv_bin, "run", str(script_path), "--stdio"]

    raise ValueError(f"Unsupported runner_kind: {spec.runner_kind}")


def build_ext_app_descriptor(spec: OfficialExtAppSpec) -> dict[str, Any]:
    """Build a valid W02 PluginDescriptor dict for lazy on-demand registration."""
    return {
        "schema_version": "v17p-plugin-contract/1",
        "plugin_id": spec.plugin_id,
        "version": spec.pinned_version,
        "publisher": "modelcontextprotocol-official",
        "source_kind": "first_party",
        "source_ref": {
            "kind": "first_party",
            "path": "plugins/mcp-apps-official/bundle",
            "digest": bundle_digest(),
        },
        "runtime_kind": "mcp",
        "platforms": ["darwin", "linux"],
        "capabilities": [
            {
                "raw_name": spec.entry_tool,
                "display_alias": spec.name_zh,
                "kind": "tool",
                "description": spec.description_zh,
                "input_schema": {"type": "object"},
            }
        ],
        "required_grants": list(spec.required_grants),
        "credential_refs": [],
        "required_host_features": [],
    }
