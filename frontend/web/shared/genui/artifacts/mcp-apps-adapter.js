// VNext17 W06 · Minimal MCP Apps Compatibility Boundary & Native GenUI Adapter
// Keeps `mimi-ui/1` and native GenUI (`frontend/web/shared/genui/*`) authoritative.
// Never replaces native GenUI with an external React/Electron host or unverified iframe bridge.

import {
  isSafeApiUrl,
  isSafeHttpUrl,
  isRawHostPath,
} from '../../workshop/artifacts.js';
import {
  evaluateAppCompatibility,
  renderAppArtifact,
  renderArtifactCard,
} from './index.js';
import {
  resolveTemplateId,
  renderToolTemplate,
} from '../templates/index.js';

const MCP_APPS_EXT_ID = 'io.modelcontextprotocol/ui';
const MCP_APPS_MIME_RE = /^text\/html\s*;\s*profile\s*=\s*"?mcp-app"?$/i;
const UI_RESOURCE_URI_RE = /^ui:\/\/([a-zA-Z0-9._-]+)(\/[^\s\u0000-\u001f\u007f]*)?$/;
const JSON_RPC_BRIDGE_RE = /(?:\bjsonrpc\s*:\s*["']2\.0["']|\btools\/call\b|\bui\/initialize\b|\bui\/notifications\b|\bmcp-apps\b|\bAppBridge\b|\bpostMessage\s*\()/i;

export const MCP_APPS_COMPATIBILITY_BOUNDARY = Object.freeze({
  contract_version: 'vnext17-seam3-mcp-apps/1',
  authoritative_protocol: 'mimi-ui/1',
  upstream_reference: Object.freeze({
    extension_id: MCP_APPS_EXT_ID,
    spec_revision: 'SEP-1865 (2026-01-26)',
    package: '@modelcontextprotocol/ext-apps',
    package_version_assessed: '1.1.x',
    license: 'Apache-2.0',
    copied_lines: 0,
  }),
  artifact_ux_reference: Object.freeze({
    project: 'open-webui/open-webui',
    component: 'Artifacts.svelte (iterative version history & preview/source toggle)',
    copied_lines: 0,
  }),
  supported_subset: Object.freeze([
    'structured_tool_result_to_native_ToolCard',
    'verified_material_or_capsule_to_native_Artifact',
    'self_contained_static_ui_html_in_strict_allow_scripts_sandbox',
  ]),
  rejected_capabilities: Object.freeze([
    'allow-same-origin_iframe_privilege',
    'bidirectional_jsonrpc_postMessage_tool_invocation',
    'external_network_fetch_xhr_websocket_cdn_scripts',
    'raw_host_filesystem_or_file_uri_access',
    'unverified_live_third_party_mcp_ui_server_execution',
  ]),
  sandbox_policy: Object.freeze({
    iframe_sandbox: 'allow-scripts',
    referrer_policy: 'no-referrer',
    csp: "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; font-src data:",
    allowed_post_message: "{ gu: 'h', h: <finite number 48..640> }",
  }),
});

function extractUiMeta(descriptor = {}) {
  const meta = descriptor?._meta && typeof descriptor._meta === 'object' ? descriptor._meta : {};
  const uiObj = meta.ui && typeof meta.ui === 'object' ? meta.ui : {};
  const legacyUri = typeof meta['ui/resourceUri'] === 'string' ? meta['ui/resourceUri'].trim() : '';
  const resourceUri = typeof uiObj.resourceUri === 'string'
    ? uiObj.resourceUri.trim()
    : typeof descriptor?.resourceUri === 'string'
      ? descriptor.resourceUri.trim()
      : legacyUri;
  const permissions = uiObj.permissions && typeof uiObj.permissions === 'object'
    ? uiObj.permissions
    : descriptor?.permissions && typeof descriptor.permissions === 'object'
      ? descriptor.permissions
      : null;
  const csp = uiObj.csp && typeof uiObj.csp === 'object'
    ? uiObj.csp
    : descriptor?.csp && typeof descriptor.csp === 'object'
      ? descriptor.csp
      : null;
  return { resourceUri, permissions, csp, visibility: uiObj.visibility || null };
}

/**
 * Deterministically assess an MCP Apps tool/resource descriptor against Mimi's
 * native `mimi-ui/1` authority and strict static sandbox boundary.
 */
export function assessMcpAppResource(descriptor = {}, options = {}) {
  if (!descriptor || typeof descriptor !== 'object') {
    return {
      compatible: false,
      target: 'none',
      status: 'INVALID_DESCRIPTOR',
      reason_code: 'INVALID_DESCRIPTOR',
      reasons: ['descriptor_not_object'],
      authoritative_protocol: 'mimi-ui/1',
      live_server_verification: 'NOT_RUN',
    };
  }

  const { resourceUri, permissions, csp } = extractUiMeta(descriptor);
  const resource = descriptor.resource && typeof descriptor.resource === 'object' ? descriptor.resource : descriptor;
  const mimeType = String(resource.mimeType || descriptor.mimeType || '').trim();
  const html = typeof resource.text === 'string'
    ? resource.text
    : typeof descriptor.html === 'string'
      ? descriptor.html
      : '';
  const reasons = [];

  if (isRawHostPath(resourceUri) || isRawHostPath(resource?.uri) || isRawHostPath(descriptor?.url)) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'BLOCKED_BY_SANDBOX_POLICY',
      reason_code: 'RAW_HOST_PATH_FORBIDDEN',
      reasons: ['raw_host_path_forbidden'],
      resource_uri: null,
      authoritative_protocol: 'mimi-ui/1',
      live_server_verification: 'NOT_RUN',
    };
  }

  if (descriptor.sandbox && String(descriptor.sandbox).includes('allow-same-origin')) {
    reasons.push('allow_same_origin_forbidden');
  }
  if (permissions && Object.keys(permissions).some(k => Boolean(permissions[k]))) {
    reasons.push(`elevated_permissions:${Object.keys(permissions).filter(k => permissions[k]).join(',')}`);
  }
  if (csp && (
    (Array.isArray(csp.connectDomains) && csp.connectDomains.length > 0) ||
    (Array.isArray(csp.resourceDomains) && csp.resourceDomains.length > 0) ||
    (Array.isArray(csp.frameDomains) && csp.frameDomains.length > 0)
  )) {
    reasons.push('external_csp_domains_requested');
  }
  if (descriptor.requires_rpc_bridge === true || descriptor.bidirectional === true) {
    reasons.push('requires_jsonrpc_host_bridge');
  }

  // Case 1: Native structured tool output maps cleanly to native `<ToolCard>` without iframe.
  const toolName = String(descriptor.tool_name || descriptor.tool || descriptor.template || '').trim();
  const structuredData = descriptor.structuredContent ?? descriptor.data ?? null;
  const canonicalTemplate = toolName ? resolveTemplateId(toolName) : null;
  if (canonicalTemplate && structuredData && typeof structuredData === 'object' && !html.trim()) {
    return {
      compatible: true,
      target: 'native_tool_template',
      template_id: canonicalTemplate,
      status: 'ADAPTED_NATIVE_TEMPLATE',
      reason_code: 'OK',
      reasons: [],
      resource_uri: resourceUri || null,
      authoritative_protocol: 'mimi-ui/1',
      live_server_verification: options.liveServerVerified === true ? 'PASS' : 'NOT_RUN',
    };
  }

  // Case 2: Verified MaterialRef / ResultCapsule maps cleanly to native `<Artifact>`.
  if ((descriptor.material_ref || descriptor.result_capsule) && !html.trim()) {
    return {
      compatible: true,
      target: 'native_artifact_card',
      status: 'ADAPTED_NATIVE_ARTIFACT',
      reason_code: 'OK',
      reasons: [],
      resource_uri: resourceUri || null,
      authoritative_protocol: 'mimi-ui/1',
      live_server_verification: options.liveServerVerified === true ? 'PASS' : 'NOT_RUN',
    };
  }

  // Case 3: MCP Apps `ui://` resource or `text/html;profile=mcp-app` HTML payload.
  if (resourceUri && !UI_RESOURCE_URI_RE.test(resourceUri) && !isSafeApiUrl(resourceUri)) {
    reasons.push('invalid_ui_resource_uri');
  }
  if (mimeType && !MCP_APPS_MIME_RE.test(mimeType) && !/^text\/html\b/i.test(mimeType)) {
    reasons.push(`unsupported_mime:${mimeType}`);
  }

  if (reasons.length > 0) {
    const rpcBlocked = reasons.some(r => r.includes('jsonrpc') || r.includes('bridge'));
    return {
      compatible: false,
      target: 'degraded_summary',
      status: rpcBlocked ? 'REQUIRES_HOST_RPC_BRIDGE' : 'BLOCKED_BY_SANDBOX_POLICY',
      reason_code: rpcBlocked ? 'REQUIRES_HOST_RPC_BRIDGE' : 'BLOCKED_BY_SANDBOX_POLICY',
      reasons,
      resource_uri: resourceUri || null,
      authoritative_protocol: 'mimi-ui/1',
      live_server_verification: 'NOT_RUN',
    };
  }

  if (html.trim()) {
    if (JSON_RPC_BRIDGE_RE.test(html)) {
      return {
        compatible: false,
        target: 'degraded_summary',
        status: 'REQUIRES_HOST_RPC_BRIDGE',
        reason_code: 'REQUIRES_HOST_RPC_BRIDGE',
        reasons: ['mcp_apps_jsonrpc_bridge_not_granted'],
        resource_uri: resourceUri || null,
        authoritative_protocol: 'mimi-ui/1',
        live_server_verification: 'NOT_RUN',
      };
    }

    const appCompat = evaluateAppCompatibility({
      title: descriptor.title || descriptor.name || 'MCP App View',
      html,
      css: typeof resource.css === 'string' ? resource.css : (descriptor.css || ''),
      js: typeof resource.js === 'string' ? resource.js : (descriptor.js || ''),
    });
    if (!appCompat.runnable) {
      return {
        compatible: false,
        target: 'degraded_summary',
        status: 'BLOCKED_BY_SANDBOX_POLICY',
        reason_code: appCompat.reason_code,
        reasons: appCompat.reasons,
        resource_uri: resourceUri || null,
        authoritative_protocol: 'mimi-ui/1',
        live_server_verification: 'NOT_RUN',
      };
    }

    return {
      compatible: true,
      target: 'sandboxed_static_app',
      status: 'ADAPTED_STATIC_SANDBOX',
      reason_code: 'OK',
      reasons: [],
      resource_uri: resourceUri || null,
      authoritative_protocol: 'mimi-ui/1',
      live_server_verification: options.liveServerVerified === true ? 'PASS' : 'NOT_RUN',
    };
  }

  return {
    compatible: false,
    target: 'degraded_summary',
    status: 'UNVERIFIED_MCP_RESOURCE',
    reason_code: 'MISSING_RESOURCE_CONTENT',
    reasons: ['ui_resource_content_unavailable'],
    resource_uri: resourceUri || null,
    authoritative_protocol: 'mimi-ui/1',
    live_server_verification: 'NOT_RUN',
  };
}

/**
 * Minimal read-only adapter from an MCP Apps descriptor into Mimi's native GenUI
 * primitives (`renderToolTemplate`, `renderArtifactCard`, or `renderAppArtifact`).
 * `mimi-ui/1` remains sole UI authority; incompatible MCP Apps degrade honestly to summary cards.
 */
export function adaptMcpAppToNativeGenui(descriptor = {}, ctx = {}) {
  const assessment = assessMcpAppResource(descriptor);
  const title = String(descriptor?.title || descriptor?.name || descriptor?.tool_name || 'MCP App').trim();
  const summary = typeof descriptor?.summary === 'string'
    ? descriptor.summary
    : typeof descriptor?.description === 'string'
      ? descriptor.description
      : '';
  const safeUrl = isSafeHttpUrl(descriptor?.url) ? descriptor.url : null;

  if (assessment.compatible && assessment.target === 'native_tool_template') {
    const html = renderToolTemplate(
      {
        template: assessment.template_id,
        title,
        status: descriptor.status || 'ok',
        ref: descriptor.ref || null,
        data: descriptor.structuredContent ?? descriptor.data,
      },
      ctx,
    );
    return { assessment, html, kind: 'tool_template' };
  }

  if (assessment.compatible && assessment.target === 'native_artifact_card') {
    const html = renderArtifactCard(
      {
        name: title,
        ref: descriptor.ref || null,
        material_ref: descriptor.material_ref || null,
        result_capsule: descriptor.result_capsule || null,
        preview_url: isSafeApiUrl(descriptor.preview_url) ? descriptor.preview_url : null,
        download_url: isSafeApiUrl(descriptor.download_url) ? descriptor.download_url : null,
        summary,
      },
      ctx,
    );
    return { assessment, html, kind: 'artifact_card' };
  }

  const resource = descriptor?.resource && typeof descriptor.resource === 'object' ? descriptor.resource : descriptor;
  if (assessment.compatible && assessment.target === 'sandboxed_static_app') {
    const html = renderAppArtifact(
      {
        title,
        summary,
        height: descriptor?.height,
        url: safeUrl,
        source_ref: descriptor?.source_ref || null,
        html: typeof resource?.text === 'string' ? resource.text : (descriptor?.html || ''),
        css: typeof resource?.css === 'string' ? resource.css : (descriptor?.css || ''),
        js: typeof resource?.js === 'string' ? resource.js : (descriptor?.js || ''),
      },
      ctx,
    );
    return { assessment, html, kind: 'static_app_sandbox' };
  }

  // Degraded summary card via `renderAppArtifact` out-of-scope / policy-blocked path (zero iframe).
  const html = renderAppArtifact(
    {
      title,
      summary: summary || `MCP Apps resource (${assessment.reason_code})`,
      url: safeUrl,
      source_ref: descriptor?.source_ref || null,
      requires_build: assessment.reason_code !== 'REQUIRES_HOST_RPC_BRIDGE' && assessment.reason_code !== 'BLOCKED_BY_SANDBOX_POLICY',
      js: assessment.reason_code === 'REQUIRES_HOST_RPC_BRIDGE' || assessment.reason_code === 'BLOCKED_BY_SANDBOX_POLICY'
        ? 'parent.postMessage({blocked:true},"*")'
        : '',
      runtime: assessment.reason_code === 'MISSING_RESOURCE_CONTENT' ? 'mcp-ui-remote' : '',
    },
    ctx,
  );
  return { assessment, html, kind: 'degraded_summary' };
}
