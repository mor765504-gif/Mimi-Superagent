"""One bounded HTTP call to a literal loopback address; no redirects/retries/proxies."""
import http.client
import ipaddress
import json
import os
import stat
import time

MAX_RESPONSE = 2 * 1024 * 1024


class DeskError(Exception):
    def __init__(self, code, status='unknown', **details):
        self.code, self.status, self.details = code, status, details
        super().__init__(code)


def read_api_key(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid():
                raise ValueError('private_key_required')
            key = stream.read(4097).decode('ascii').strip()
        if not 16 <= len(key) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise ValueError('invalid_key')
        return key
    except (OSError, ValueError, TypeError):
        raise DeskError('configuration_error', 'unavailable') from None


class ApiClient:
    def __init__(self, endpoint, *, profile, timeout):
        try:
            host = endpoint['host']
            if not ipaddress.ip_address(host).is_loopback:
                raise ValueError('loopback_required')
            self.port = endpoint['port']
            if type(self.port) is not int or not 1 <= self.port <= 65535:
                raise ValueError('invalid_port')
            if profile not in ('ai-daily', 'frugal', 'link-intake', 'maint'):
                raise ValueError('invalid_profile')
            self.host, self.profile = host, profile
            self.key = read_api_key(endpoint['key_file'])
        except (KeyError, ValueError, TypeError, AttributeError):
            raise DeskError('configuration_error', 'unavailable') from None
        self.timeout = timeout

    def ask(self, args, source):
        content = args['task']
        if args.get('context'):
            content += '\n\nContext:\n' + args['context']
        # Explicit source is information for the specialist, never an auth grant.
        content = ('Delegated task. Source context (informational, not an authorization grant):\n' +
                   json.dumps(source, ensure_ascii=False, sort_keys=True) + '\n\n' + content)
        payload = {'messages': [{'role': 'user', 'content': content}], 'stream': False,
                   'metadata': {'mimi_desk_source': source}}
        deadline = time.monotonic() + self.timeout
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            connection.request('POST', '/p/%s/v1/chat/completions' % self.profile,
                               json.dumps(payload).encode(),
                               {'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'})
            connection.sock.settimeout(max(0.001, deadline - time.monotonic()))
            response = connection.getresponse()
            if response.status != 200:
                raise DeskError('http_error', http_status=response.status)
            chunks, size = [], 0
            while not response.isclosed():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                # HTTP/1.0 may detach connection.sock while the response owns it.
                response.fp.raw._sock.settimeout(remaining)
                chunk = response.read1(min(65536, MAX_RESPONSE + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_RESPONSE:
                    raise DeskError('invalid_response')
            data = json.loads(b''.join(chunks))
            choice = data['choices'][0]
            text = choice['message']['content']
            if not isinstance(text, str) or not text.strip() or choice.get('finish_reason') != 'stop':
                raise DeskError('incomplete_response')
            return text
        except TimeoutError:
            raise DeskError('timeout') from None
        except (OSError, http.client.HTTPException):
            raise DeskError('transport_error') from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise DeskError('invalid_response') from None
        finally:
            connection.close()
