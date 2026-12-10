"""Interactive, local operator window over the existing reviewed Core CLI.

This is intentionally not a model chat, a product starter, or a privileged
Core host tunnel. Every operation is freshly dispatched through backend_ops.
No history, credentials, or command transcript is stored.
"""
import io
import json
import sys

from . import backend_ops

_MAX_COMMAND = 1024 * 1024 + 256
_MAX_DISPLAY = 24000

_HELP = """命令 / Commands
  list                       查看当前 Core 授权的工具
  status                     检查当前 Core 连接和授权
  nodes                      查看节点/环境注册、心跳与租约状态
  catalog                    查看源码登记的工具（不代表可用）
  call <name>                 调用已授权工具，不传参数
  call <name> {JSON}          使用 JSON 对象传参
  call <name> @/absolute.json 从本机文件读取参数
  help                       显示本说明
  exit                       退出窗口

此窗口只连接已运行的 Mimi Core；不会启动模型、联网登录或开放新权限。
如需完整机器 JSON，请使用 mimi backend list/call/nodes。
"""


def _invoke(args, *, client_factory=None):
    buffer = io.StringIO()
    code = backend_ops.main(args, client_factory=client_factory, out=buffer)
    try:
        data = json.loads(buffer.getvalue())
    except (TypeError, ValueError):
        return 3, {'state': 'unavailable', 'reason': 'invalid_cli_output'}
    return code, data


def _render_response(code, data, *, output):
    if code:
        reason = data.get('reason', 'unsuccessful_business_outcome') if isinstance(data, dict) else 'invalid_response'
        output.write(f'[{ "未完成" if code == 1 else "拒绝" if code == 2 else "不可用" }] {reason}\n')
        # A valid Core response may be an unsuccessful business outcome. Preserve
        # its visible record without turning it into a claimed success.
        if isinstance(data, dict) and 'response' in data:
            _display_json(data['response'], output=output)
        return
    if not isinstance(data, dict):
        output.write('[不可用] invalid_response\n')
        return
    if 'operations' in data:
        names = data['operations']
        output.write(f'当前授权工具：{len(names)} 项\n')
        for name in names:
            output.write('  ' + name + '\n')
        if not names:
            output.write('  （当前没有可用的已审核工具）\n')
    elif 'core_tools' in data:
        reviewed = [item['name'] for item in data['core_tools'] if item.get('cli_policy') == 'reviewed']
        output.write(f'源码中已审核的 Core 工具：{len(reviewed)} 项（仅库存，不代表当前授权）\n')
        for name in reviewed:
            output.write('  ' + name + '\n')
        output.write(f'仍未提供 CLI 入口的宿主领域：{len(data.get("host_only", []))} 项\n')
    elif 'nodes' in data and isinstance(data.get('nodes'), dict):
        nodes = data['nodes']
        leases = data.get('leases') if isinstance(data.get('leases'), dict) else {}
        active_leases = sum(1 for item in leases.values() if isinstance(item, dict) and item.get('state') == 'active')
        output.write(f'当前节点登记：{len(nodes)} 个 · 活跃租约：{active_leases} 个\n')
        for nid, node in sorted(nodes.items()):
            envs = node.get('environments') if isinstance(node.get('environments'), dict) else {}
            output.write(f"  {nid} ({node.get('status', 'unknown')}, {node.get('transport', 'unknown')}) · envs={len(envs)}\n")
        if not nodes:
            output.write('  （当前未登记任何节点）\n')
    elif 'response' in data:
        output.write(f'[已返回] {data.get("operation", "Core 工具")}\n')
        _display_json(data['response'], output=output)
    else:
        _display_json(data, output=output)


def _display_json(value, *, output):
    rendered = json.dumps(value, ensure_ascii=False, indent=2)
    if len(rendered) > _MAX_DISPLAY:
        output.write(rendered[:_MAX_DISPLAY] + '\n… 内容过长；请使用非交互 CLI 获取完整 JSON。\n')
    else:
        output.write(rendered + '\n')


def _parse_call(tail):
    name, _, raw = tail.strip().partition(' ')
    if not name:
        return None
    raw = raw.strip()
    args = ['call', name]
    if not raw:
        return args
    if raw.startswith('@') and len(raw) > 1 and not any(c.isspace() for c in raw):
        return args + ['--args-file', raw[1:]]
    if raw.startswith('{'):
        return args + ['--args-json', raw]
    return None


def run(state_root, *, input_stream=None, output=None, client_factory=None,
        require_tty=True):
    """Run a human-operated window; refuses unattended streams by default."""
    input_stream = input_stream if input_stream is not None else sys.stdin
    output = output if output is not None else sys.stdout
    if require_tty and not (getattr(input_stream, 'isatty', lambda: False)()
                            and getattr(output, 'isatty', lambda: False)()):
        output.write('mimi console 需要交互式终端（TTY）；脚本请使用 backend list/call。\n')
        return 2

    output.write('Mimi CLI  ·  本地操作窗口\n')
    output.write('────────────────────────────\n')
    output.write('连接已有 Core · 当前权限实时核对 · 不保存命令历史\n')
    output.write('输入 help 查看命令，exit 退出。\n')
    while True:
        output.write('\nmimi › ')
        output.flush()
        try:
            line = input_stream.readline(_MAX_COMMAND + 1)
        except KeyboardInterrupt:
            output.write('\n使用 exit 退出。\n')
            continue
        if not line:
            output.write('\n已退出。\n')
            return 0
        if len(line) > _MAX_COMMAND:
            # Do not treat any fragment of a too-long command as a new command.
            while line and not line.endswith('\n'):
                line = input_stream.readline(_MAX_COMMAND + 1)
            output.write('[拒绝] command_too_large\n')
            continue
        command, _, tail = line.strip().partition(' ')
        command = command.lower()
        if not command:
            continue
        if command in ('exit', 'quit', 'q'):
            output.write('已退出。\n')
            return 0
        if command in ('help', '?'):
            output.write(_HELP)
            continue
        if command in ('list', 'status', 'catalog', 'nodes'):
            if tail.strip():
                output.write('[拒绝] unexpected_arguments\n')
                continue
            args = ['catalog'] if command == 'catalog' else [command if command == 'nodes' else 'list', '--state-root', str(state_root)]
            code, data = _invoke(args, client_factory=client_factory)
            if command == 'status' and code == 0:
                output.write('[可用] Core 已响应，当前授权可查询。\n')
            elif command == 'status':
                _render_response(code, data, output=output)
            else:
                _render_response(code, data, output=output)
            continue
        if command == 'call':
            args = _parse_call(tail)
            if args is None:
                output.write('[拒绝] 用法：call <name> [JSON | @/absolute.json]\n')
                continue
            args += ['--state-root', str(state_root)]
            code, data = _invoke(args, client_factory=client_factory)
            _render_response(code, data, output=output)
            continue
        output.write('[未知命令] 输入 help 查看支持的命令。\n')


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', required=True)
    args = parser.parse_args(argv)
    return run(args.state_root)


if __name__ == '__main__':
    raise SystemExit(main())
