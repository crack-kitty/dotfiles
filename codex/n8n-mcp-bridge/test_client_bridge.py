import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
import client_bridge as b

INIT = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26'}}
CALL = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'write_tool'}}


def response(payload, session=None, content_type='application/json'):
    r = MagicMock()
    r.__enter__.return_value = r
    r.headers = {'Content-Type': content_type}
    if session:
        r.headers['Mcp-Session-Id'] = session
    r.read.return_value = (payload if isinstance(payload, str) else json.dumps(payload)).encode()
    return r


def error(code, message='Session not found', rpc_code=-32001, headers=None):
    return HTTPError(b.URL, code, 'failure', headers or {},
                     io.BytesIO(json.dumps({'jsonrpc': '2.0', 'id': 2, 'error': {'code': rpc_code, 'message': message}}).encode()))


class BridgeTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(b.os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'cooldown.json'
        self.bridge = b.Bridge('fixture-only', self.path)
        self.bridge.session = 'old'
        self.bridge.initialize_params = INIT['params']

    def test_explicit_expiry_recovers_once_and_replays_once(self):
        replies = [error(404), response({'id': 'bridge-reinitialize', 'result': {'protocolVersion': '2025-03-26'}}, 'new'),
                   response(''), response({'id': 2, 'result': {'ok': True}})]
        with patch.object(b, 'urlopen', side_effect=replies) as send:
            self.assertEqual(self.bridge.handle(CALL)['result'], {'ok': True})
        self.assertEqual(send.call_count, 4)
        methods = [json.loads(c.args[0].data)['method'] for c in send.call_args_list]
        self.assertEqual(methods, ['tools/call', 'initialize', 'notifications/initialized', 'tools/call'])
        self.assertTrue(all(c.args[0].method == 'POST' and c.kwargs['timeout'] == 20 for c in send.call_args_list))
        self.assertIsNone(send.call_args_list[1].args[0].get_header('Mcp-session-id'))
        self.assertEqual(send.call_args_list[-1].args[0].get_header('Mcp-session-id'), 'new')

    def test_second_expiry_does_not_loop(self):
        with patch.object(b, 'urlopen', side_effect=[error(404), response({'id': 'bridge-reinitialize', 'result': {'protocolVersion': '2025-03-26'}}, 'new'), response(''), error(404)]) as send:
            with self.assertRaises(b.Expired):
                self.bridge.handle(CALL)
        self.assertEqual(send.call_count, 4)

    def test_other_404_never_replays(self):
        for e in [error(404, 'Not Found'), error(404, rpc_code=-32603)]:
            with patch.object(b, 'urlopen', side_effect=e) as send:
                with self.assertRaises(b.BridgeError):
                    self.bridge.handle(CALL)
            self.assertEqual(send.call_count, 1)

    def test_ambiguous_network_and_server_failures_never_replay_mutations(self):
        for failure in [TimeoutError('secret'), ConnectionResetError('secret'), error(503)]:
            with patch.object(b, 'urlopen', side_effect=failure) as send:
                with self.assertRaises(Exception):
                    self.bridge.handle(CALL)
            self.assertEqual(send.call_count, 1)

    def test_429_is_durable_across_bridge_instances_and_expires(self):
        with patch.object(b.time, 'time', return_value=100), patch.object(b, 'urlopen', side_effect=error(429, headers={'Retry-After': '120'})) as send:
            with self.assertRaises(b.BridgeError):
                self.bridge.handle(CALL)
        other = b.Bridge('fixture-only', self.path)
        other.session, other.initialize_params = 'new', INIT['params']
        with patch.object(b.time, 'time', return_value=200), patch.object(b, 'urlopen') as send:
            with self.assertRaises(b.BridgeError):
                other.handle(CALL)
            send.assert_not_called()
        with patch.object(b.time, 'time', return_value=221), patch.object(b, 'urlopen', return_value=response({'id': 2, 'result': {}})) as send:
            other.handle(CALL)
            send.assert_called_once()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('fixture-only', self.path.read_text())

    def test_retry_after_malformed_nonfinite_and_date(self):
        for value in [None, 'broken', 'NaN', 'inf']:
            self.assertEqual(b.retry_delay(value), 30)
        with patch.object(b.time, 'time', return_value=0):
            self.assertEqual(b.retry_delay('Thu, 01 Jan 1970 00:01:00 GMT'), 60)

    def test_sse_matching_response_and_server_request_rejected(self):
        body = 'data: {"method":"notifications/message"}\n\ndata: {"id":2,"result":{"ok":true}}\n\n'
        self.assertEqual(b.Bridge.decode(body, 'text/event-stream', CALL)['result'], {'ok': True})
        with self.assertRaisesRegex(b.BridgeError, 'Server-to-client'):
            b.Bridge.decode('data: {"id":9,"method":"sampling/createMessage"}\n\n', 'text/event-stream', CALL)

    def test_sse_response_returns_without_waiting_for_stream_eof(self):
        upstream = response('', content_type='text/event-stream')
        def lines():
            yield b'data: {"method":"notifications/message"}\n'
            yield b'\n'
            yield b'data: {"id":2,"result":{"ok":true}}\n'
            yield b'\n'
            raise AssertionError('Must stop before waiting on idle stream')
        upstream.__iter__.side_effect = lines
        with patch.object(b, 'urlopen', return_value=upstream):
            self.assertEqual(self.bridge.handle(CALL)['result'], {'ok': True})
        upstream.read.assert_not_called()
        upstream.__exit__.assert_called_once()

    def test_initialize_and_notification_no_response(self):
        with patch.object(b, 'urlopen', side_effect=[response({'id': 1, 'result': {'protocolVersion': '2025-03-26'}}, 'new'), response('')]):
            self.bridge.handle(INIT)
            self.assertIsNone(self.bridge.handle({'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
        self.assertEqual(self.bridge.initialize_params, INIT['params'])

    def test_closed_stdin_needs_no_credentials_or_network(self):
        with patch.object(b, 'read_token') as token, patch.object(b, 'urlopen') as send:
            self.assertEqual(b.main(io.StringIO(''), io.StringIO()), 0)
        token.assert_not_called()
        send.assert_not_called()

    def test_stdio_errors_are_sanitized(self):
        sink = io.StringIO()
        with patch.object(b, 'read_token', side_effect=RuntimeError('private-token-payload')):
            b.main(io.StringIO(json.dumps(CALL)+'\n'), sink)
        result = json.loads(sink.getvalue())
        self.assertEqual(result['id'], 2)
        self.assertNotIn('private-token', sink.getvalue())

    def test_total_deadline_interrupts_blocked_read_and_restores_alarm(self):
        original = b.signal.getsignal(b.signal.SIGALRM)
        with self.assertRaisesRegex(b.BridgeError, 'deadline'):
            with b.total_deadline(0.02):
                b.time.sleep(0.2)
        self.assertEqual(b.signal.getsignal(b.signal.SIGALRM), original)
        self.assertEqual(b.signal.getitimer(b.signal.ITIMER_REAL), (0, 0))

    def test_continuous_sse_notifications_cannot_extend_deadline(self):
        upstream = response('', content_type='text/event-stream')
        def lines():
            while True:
                yield b'data: {"method":"notifications/message"}\n'
                yield b'\n'
        upstream.__iter__.side_effect = lines
        with patch.object(b, 'urlopen', return_value=upstream) as send, \
                patch.object(b.time, 'monotonic', side_effect=[0, 1, 2, 21]):
            with self.assertRaisesRegex(b.BridgeError, 'deadline'):
                self.bridge.handle(CALL)
        self.assertEqual(send.call_count, 1)
        upstream.__exit__.assert_called_once()

    def test_reinit_failure_next_request_recovers_without_replaying_previous(self):
        newer = dict(CALL, id=3)
        replies = [error(404), TimeoutError('ambiguous handshake'),
                   response({'id': 'bridge-reinitialize', 'result': {'protocolVersion': '2025-03-26'}}, 'new'),
                   response(''), response({'id': 3, 'result': {}})]
        with patch.object(b, 'urlopen', side_effect=replies) as send:
            with self.assertRaises(TimeoutError):
                self.bridge.handle(CALL)
            self.assertIsNone(self.bridge.session)
            self.bridge.handle(newer)
        tool_ids = [json.loads(c.args[0].data)['id'] for c in send.call_args_list
                    if json.loads(c.args[0].data)['method'] == 'tools/call']
        self.assertEqual(tool_ids, [2, 3])
        self.assertEqual(send.call_count, 5)

    def test_uses_negotiated_protocol_not_proposed_version(self):
        replies = [response({'id': 1, 'result': {'protocolVersion': '2024-11-05'}}, 'new'),
                   response({'id': 2, 'result': {}})]
        with patch.object(b, 'urlopen', side_effect=replies) as send:
            self.bridge.handle(INIT)
            self.bridge.handle(CALL)
        self.assertEqual(send.call_args_list[-1].args[0].get_header('Mcp-protocol-version'), '2024-11-05')

    def test_http_error_resources_closed_for_all_error_branches(self):
        for upstream_error in [error(404), error(404, 'unrecognized'), error(429), error(503)]:
            self.path.unlink(missing_ok=True)
            with patch.object(upstream_error, 'close', wraps=upstream_error.close) as close, \
                    patch.object(b, 'urlopen', side_effect=upstream_error):
                with self.assertRaises(b.BridgeError):
                    self.bridge.post(CALL)
                close.assert_called_once()

    def test_environment_token_precedes_file_and_empty_token_fails_closed(self):
        with patch.dict(b.os.environ, {'N8N_MCP_TOKEN': 'env-fixture'}), patch.object(b.os, 'open') as opened:
            self.assertEqual(b.read_token(), 'env-fixture')
            opened.assert_not_called()
        with patch.dict(b.os.environ, {'N8N_MCP_TOKEN': ' '}), self.assertRaises(b.BridgeError):
            b.read_token()

    def test_credential_permissions_enforced(self):
        path = Path(self.temp.name) / 'token'
        path.write_text('fixture-only')
        path.chmod(0o644)
        with self.assertRaises(b.BridgeError):
            b.read_token(path)
        path.chmod(0o600)
        self.assertEqual(b.read_token(path), 'fixture-only')


if __name__ == '__main__':
    unittest.main()
