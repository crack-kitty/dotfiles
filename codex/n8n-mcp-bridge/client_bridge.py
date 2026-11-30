#!/usr/bin/env python3
"""Stdio MCP transport with bounded POST-only upstream session recovery."""
from contextlib import contextmanager
import signal
import email.utils
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

URL = 'https://n8n-mcp.ckcompute.xyz/mcp'
TOKEN = Path.home() / '.config/autotrader-watchd/n8n-mcp-token'
COOLDOWN = Path.home() / '.local/state/n8n-mcp-stdio-bridge/cooldown.json'


class BridgeError(Exception):
    pass


class Expired(BridgeError):
    pass


def read_token(path=TOKEN):
    if 'N8N_MCP_TOKEN' in os.environ:
        token = os.environ['N8N_MCP_TOKEN'].strip()
        if not token:
            raise BridgeError('Credential unavailable')
        return token
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
            raise BridgeError('Credential file must be owner-only')
        token = source.read().strip()
    if not token:
        raise BridgeError('Credential unavailable')
    return token


def retry_delay(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            seconds = email.utils.parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return 30
    return max(0, seconds) if math.isfinite(seconds) else 30


@contextmanager
def total_deadline(seconds=20):
    """The single-thread stdio process must not extend a POST via slow body reads."""
    started = time.monotonic()
    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    def expired(signum, frame):
        raise BridgeError('Upstream total request deadline exceeded')
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, min(seconds, previous_timer[0]) if previous_timer[0] else seconds)
    try:
        yield started + seconds
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, max(0.000001, previous_timer[0] - (time.monotonic() - started)), previous_timer[1])


class Bridge:
    def __init__(self, token, cooldown=COOLDOWN):
        self.token = token
        self.cooldown = Path(cooldown)
        self.session = None
        self.initialize_params = None
        self.protocol_version = None

    def cooldown_deadline(self, extend=None):
        self.cooldown.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(str(self.cooldown) + '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                deadline = json.loads(self.cooldown.read_text())['until']
                if not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
                    raise BridgeError('Invalid cooldown state')
            except FileNotFoundError:
                deadline = 0
            if extend is not None:
                deadline = max(deadline, extend)
                temp_fd, temporary = tempfile.mkstemp(dir=self.cooldown.parent)
                try:
                    with os.fdopen(temp_fd, 'w') as out:
                        json.dump({'until': deadline}, out)
                        out.flush()
                        os.fsync(out.fileno())
                    os.replace(temporary, self.cooldown)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            return deadline

    @staticmethod
    def decode(body, content_type, message):
        if not body.strip():
            if 'id' in message:
                raise BridgeError('Upstream response missing')
            return None
        if 'text/event-stream' in content_type:
            events = []
            for event in body.replace('\r\n', '\n').split('\n\n'):
                data = '\n'.join(line[5:].lstrip() for line in event.splitlines() if line.startswith('data:'))
                if data:
                    events.append(json.loads(data))
        else:
            events = [json.loads(body)]
        matches = []
        for event in events:
            if not isinstance(event, dict):
                raise BridgeError('Invalid upstream response')
            if 'method' in event and 'id' in event:
                raise BridgeError('Server-to-client requests are unsupported')
            if 'method' not in event and 'id' in message and event.get('id') == message['id']:
                if ('result' in event) == ('error' in event):
                    raise BridgeError('Invalid upstream response')
                matches.append(event)
        if 'id' not in message:
            return None
        if len(matches) != 1:
            raise BridgeError('Upstream response identity mismatch')
        return matches[0]

    def post(self, message):
        with total_deadline() as deadline:
            return self._post(message, deadline)

    def _post(self, message, deadline):
        if self.cooldown_deadline() > time.time():
            raise BridgeError('Upstream rate-limit cooldown active')
        headers = {'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json',
                   'Accept': 'application/json, text/event-stream'}
        if self.session:
            headers['Mcp-Session-Id'] = self.session
        if self.protocol_version:
            headers['MCP-Protocol-Version'] = self.protocol_version
        request = Request(URL, data=json.dumps(message).encode(), headers=headers, method='POST')
        try:
            with urlopen(request, timeout=20) as response:
                content_type = response.headers.get('Content-Type', '')
                if 'text/event-stream' in content_type:
                    event_lines = []
                    result = None
                    for raw_line in response:
                        if time.monotonic() >= deadline:
                            raise BridgeError('Upstream total request deadline exceeded')
                        line = raw_line.decode().rstrip('\r\n')
                        if line:
                            event_lines.append(line)
                            continue
                        data = '\n'.join(line[5:].lstrip() for line in event_lines if line.startswith('data:'))
                        event_lines = []
                        if not data:
                            continue
                        event = json.loads(data)
                        if isinstance(event, dict) and 'method' in event and 'id' not in event:
                            continue
                        if isinstance(event, dict) and 'method' not in event and event.get('id') != message.get('id'):
                            continue
                        result = self.decode(data, 'application/json', message)
                        if result is not None:
                            break
                    if 'id' in message and result is None:
                        raise BridgeError('Upstream response missing')
                else:
                    result = self.decode(response.read().decode(), content_type, message)
                session = response.headers.get('Mcp-Session-Id')
                if message.get('method') == 'initialize':
                    if result is None or 'result' not in result or not session:
                        raise BridgeError('Initialization did not establish a session')
                    negotiated = result['result'].get('protocolVersion')
                    if not isinstance(negotiated, str) or not negotiated:
                        raise BridgeError('Initialization omitted negotiated protocol version')
                    self.protocol_version = negotiated
                    self.session = session
                return result
        except HTTPError as error:
            try:
                if error.code == 429:
                    self.cooldown_deadline(time.time() + retry_delay(error.headers.get('Retry-After')))
                    raise BridgeError('Upstream rate limited') from None
                if error.code == 404 and self.session:
                    try:
                        payload = json.loads(error.read())
                        failure = payload.get('error', {})
                        known = (failure.get('code'), failure.get('message')) in {
                            (-32000, 'Session not found or expired'), (-32001, 'Session not found'),
                            (-32001, 'Session not found; initialize a new session')}
                        if known and payload.get('id') == message.get('id'):
                            raise Expired('Upstream session expired')
                    except (ValueError, AttributeError, TypeError):
                        pass
                raise BridgeError('Upstream HTTP failure; request not replayed') from None
            finally:
                error.close()

    def handle(self, message):
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
            raise BridgeError('Invalid JSON-RPC request')
        method = message['method']
        if method == 'initialize':
            self.session = None
            result = self.post(message)
            self.initialize_params = message.get('params', {})
            return result
        if self.initialize_params is None:
            raise BridgeError('Initialize before sending requests')
        if not self.session:
            self.reinitialize()
            return self.post(message)
        try:
            return self.post(message)
        except Expired:
            self.reinitialize()
            return self.post(message)

    def reinitialize(self):
        self.session = None
        self.protocol_version = None
        try:
            self.post({'jsonrpc': '2.0', 'id': 'bridge-reinitialize', 'method': 'initialize',
                       'params': self.initialize_params})
            self.post({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        except Exception:
            self.session = None
            raise


def main(source=sys.stdin, sink=sys.stdout):
    bridge = None
    for line in source:
        if not line.strip():
            continue
        message = None
        try:
            message = json.loads(line)
            if bridge is None:
                bridge = Bridge(read_token())
            result = bridge.handle(message)
        except Exception:
            # Never leak HTTP bodies, URLs, credentials, or arguments via exceptions.
            if isinstance(message, dict) and 'id' not in message:
                continue
            result = {'jsonrpc': '2.0', 'id': message.get('id') if isinstance(message, dict) else None,
                      'error': {'code': -32603, 'message': 'MCP bridge request failed; outcome may be unknown. Request not automatically replayed except confirmed expired session.'}}
        if result is not None:
            sink.write(json.dumps(result) + '\n')
            sink.flush()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
