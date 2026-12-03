import test from 'node:test';
import assert from 'node:assert/strict';
import { renderPluginManagementHTML } from '../../../web/features/plugins/panel.js';

test('MCP capability center keeps approval, status and demo labels, not implementation copy', () => {
  for (const en of [false, true]) {
    const html = renderPluginManagementHTML({
      plugins: [], connectors: [], activeTab: 'installed', preset: 'cn',
      startupComplete: true, showConnectors: false,
      extApps: { bundle_version:'2.0.4', items:[{
        app_id:'mimi-qa', plugin_id:'mcp.demo-mimi-qa', entry_tool:'fixture-operation',
        name_zh:'项目面板', name_en:'Project overview', category:'project', category_zh:'项目',
        runner_kind:'npm', pinned_version:'2.0.4', runtime_state:'stopped', is_demo_dataset:true,
      }] },
    }, { en, say:(zh, enText)=> en ? enText : zh, showConnectors:false });
    const visible = html.replace(/<[^>]*>/g, ' ');
    assert.doesNotMatch(visible, /@modelcontextprotocol|AppBridge|MGRS|npm@|installed_disabled|package_state|runtime_state|fixture-operation|mcp\.demo-mimi-qa/);
    assert.match(visible, en ? /Demo data|Demo Data/ : /演示数据/);
    assert.match(visible, en ? /Authorize and open/ : /授权并打开/);
    assert.match(visible, en ? /Opens on demand/ : /未启动/);
  }
});

