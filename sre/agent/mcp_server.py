"""MCP stdio server for the 「维修利亚的秘秘」 Hermes profile.

Each tool forwards one request to the root sre-agent daemon over its unix
socket (group hermes). The daemon decides what is allowed; this process holds
no privilege and no secret. Same framing as the other assisthub MCP servers:
newline-delimited JSON-RPC 2.0, stdlib only.
"""
import json
import os
import socket
import sys

PROTOCOL_VERSION = '2025-03-26'
SOCKET = os.environ.get('SRE_AGENT_SOCKET', '/run/sre-agent/agent.sock')


def _schema(props=None, required=()):
    return {'type': 'object', 'properties': props or {}, 'required': list(required), 'additionalProperties': False}


UNIT = {'type': 'string', 'description': 'systemd unit, e.g. sing-box.service, caddy.service, '
        'hermes-gateway-7944f2ae.service, assisthub-core.service, runcaihub-healthcheck.service'}
TOOLS = [
    ('ops_overview', 'overview', 'Current VPS status: health summary, node self-test, services, Core health, '
     'VPN connection and rejection counts, certificates (from the state mirror, refreshed every 1-5 min). '
     'Call this first for any operations question.', _schema()),
    ('ops_service_status', 'service_status', 'systemctl status of any unit.', _schema({'unit': UNIT}, ['unit'])),
    ('ops_logs', 'logs', 'Recent journal lines of any unit; secret values appear as <secret>.',
     _schema({'unit': UNIT, 'minutes': {'type': 'integer', 'description': '1-720, default 30'},
              'grep': {'type': 'string', 'description': 'case-insensitive substring filter'},
              'lines': {'type': 'integer', 'description': '10-300, default 80'}}, ['unit'])),
    ('ops_vpn_check', 'vpn_check', 'Run the node self-test now (every node of the Shadowrocket subscription, '
     'from the VPS itself) plus 10-minute connection and REALITY-rejection counts per source.', _schema()),
    ('ops_drift', 'drift', 'Which server files differ from GitHub main (deployed from an unmerged branch, or '
     'changed on the server directly).', _schema()),
    ('ops_changes', 'changes', 'Configuration changes recorded by the state mirror (git log of state/).',
     _schema({'hours': {'type': 'integer', 'description': '1-336, default 24'}})),
    ('ops_netlog', 'netlog', 'Hourly network performance table from the 5-minute log (kept 7 days): Korea '
     'upstream request time dialled directly (kr_*) and via WARP (warp_*), ping and loss to the upstream, '
     'HK direct baseline, AI connections and sing-box error classes. Use it for "slow / laggy" questions '
     'and to compare with earlier hours or days.',
     _schema({'hours': {'type': 'integer', 'description': '1-168, default 24'}})),
    ('ops_subscription_check', 'subscription_check', 'Validate every published subscription file.', _schema()),
    ('ops_read_file', 'read_file', 'Read any file on the VPS as root (configs, units, drop-ins, scripts, '
     'backups, logs). Numbered lines; secret values appear as <secret>.',
     _schema({'path': {'type': 'string', 'description': 'absolute path'},
              'start_line': {'type': 'integer', 'description': 'default 1'},
              'lines': {'type': 'integer', 'description': '1-3000, default 400'}}, ['path'])),
    ('ops_list_dir', 'list_dir', 'ls -la of any directory on the VPS.',
     _schema({'path': {'type': 'string', 'description': 'absolute path'}}, ['path'])),
    ('ops_inspect', 'inspect', 'Run a read-only command as root, argv form (no shell, no pipes): ls stat cat head '
     'tail grep find du df free ps ss lsof ip dig getent md5sum sha256sum diff readlink date id, systemctl '
     'status|show|cat|list-*, journalctl, nft list, ufw status, iptables -S/-L, docker ps|inspect|logs|images, '
     'git log|show|diff|status (use -C <dir>), sing-box check|version, caddy validate|adapt, crontab -l, '
     'timedatectl, resolvectl. Anything that changes the machine goes through request_action run_command.',
     _schema({'argv': {'type': 'array', 'items': {'type': 'string'},
                       'description': 'e.g. ["grep", "-rn", "hy2", "/etc/sing-box/config.json"]'}}, ['argv'])),
    ('ops_pending', 'pending', 'Write actions waiting for the user\'s approval code.', _schema()),
    ('ops_request_action', 'request_action', 'Ask the user to approve anything that changes the VPS. Sends '
     'the exact command or diff plus a 6-digit code to the user\'s Lark DM (you never see the code). Actions: '
     'restart_service (unit: any unit), run_command (command: any bash command run as root; timeout 5-900 s), '
     'write_file (path + the whole new content; the old file is backed up under /var/lib/sre-agent/backups), '
     'republish_subscriptions, run_healthcheck, sync_state_now.',
     _schema({'action': {'type': 'string', 'enum': ['restart_service', 'run_command', 'write_file',
                                                     'republish_subscriptions', 'run_healthcheck', 'sync_state_now']},
              'unit': UNIT, 'command': {'type': 'string'}, 'timeout': {'type': 'integer'},
              'path': {'type': 'string'}, 'content': {'type': 'string'}}, ['action'])),
    ('ops_confirm_action', 'confirm_action', 'Execute an approved action with the code the user sent back. '
     'Only call it with a code the user actually typed.',
     _schema({'pending_id': {'type': 'string'}, 'code': {'type': 'string'}}, ['pending_id', 'code'])),
]
BY_NAME = {name: (op, desc, schema) for name, op, desc, schema in TOOLS}


def call_daemon(op, args, path=SOCKET, timeout=240):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall((json.dumps({'op': op, 'args': args}) + '\n').encode())
        data = b''
        while not data.endswith(b'\n'):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode())
    except (OSError, ValueError) as exc:
        return {'ok': False, 'error': 'sre-agent daemon unreachable (%s): do not guess, say the tool is down' % type(exc).__name__}
    finally:
        s.close()


def handle_message(msg, caller=call_daemon):
    msg_id, method, params = msg.get('id'), msg.get('method'), msg.get('params') or {}
    if method == 'initialize':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'protocolVersion': PROTOCOL_VERSION, 'capabilities': {'tools': {}},
                                                            'serverInfo': {'name': 'sre-agent', 'version': '0.1'}}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'tools': [
            {'name': n, 'description': d, 'inputSchema': s} for n, (_, d, s) in BY_NAME.items()]}}
    if method == 'tools/call':
        name = params.get('name')
        if name not in BY_NAME:
            return {'jsonrpc': '2.0', 'id': msg_id, 'error': {'code': -32602, 'message': 'unknown tool %r' % (name,)}}
        resp = caller(BY_NAME[name][0], params.get('arguments') or {})
        text = resp.get('result') if resp.get('ok') else 'ERROR: ' + str(resp.get('error'))
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'content': [{'type': 'text', 'text': text}],
                                                            'isError': not resp.get('ok')}}
    if msg_id is None:
        return None
    return {'jsonrpc': '2.0', 'id': msg_id, 'error': {'code': -32601, 'message': 'method not found: %s' % method}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            resp = handle_message(json.loads(line))
        except ValueError:
            resp = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    main()
