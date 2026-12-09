"""Bounded local AF_UNIX regressions for AP5-02, with owned cleanup."""
import json
import os
from pathlib import Path
import socket
import socketserver
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from adapters.secretary_school import broker
from adapters.secretary_school.tests import test_runtime as runtime_tests


class FixtureBroker:
    extraction_capability = None

    def __init__(self):
        self.calls = []
        self.cancelled = threading.Event()

    async def call(self, name, args, credential):
        self.calls.append((name, args, credential))
        return {'status': 'unknown', 'data': None}

    def cancel(self):
        self.cancelled.set()


class BrokerDrainTests(unittest.TestCase):
    def test_accept_racing_drain_is_closed_before_dispatch(self):
        fixture = FixtureBroker()
        accepted = threading.Event()
        release = threading.Event()
        original_accept = socketserver.ThreadingUnixStreamServer.get_request
        connections = []

        def accept(server):
            connection, address = original_accept(server)
            connections.append(connection)
            accepted.set()
            release.wait(3)
            return connection, address

        with tempfile.TemporaryDirectory(dir='/tmp', prefix='ap5-race-') as directory:
            server = broker.BrokerServer(Path(directory)/'b', fixture, school_uid=os.geteuid())
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stopper = None
            with patch.object(socketserver.ThreadingUnixStreamServer, 'get_request', accept):
                server.start()
                try:
                    client.connect(str(server.path))
                    self.assertTrue(accepted.wait(2))
                    stopper = threading.Thread(target=server.stop)
                    stopper.start()
                    self.assertTrue(fixture.cancelled.wait(2))
                    release.set()
                    stopper.join(2)
                    self.assertFalse(stopper.is_alive())
                    self.assertEqual(fixture.calls, [])
                    self.assertEqual(server.server.connections, {})
                    self.assertEqual(connections[0].fileno(), -1)
                finally:
                    release.set()
                    client.close()
                    if stopper is None:
                        server.stop()
                    else:
                        stopper.join(3)
                        self.assertFalse(stopper.is_alive())

    def test_initial_deadline_starts_at_accept(self):
        fixture = FixtureBroker()
        original_read = broker._read_initial_request

        def delayed_read(connection, **kwargs):
            time.sleep(.15)
            return original_read(connection, **kwargs)

        with tempfile.TemporaryDirectory(dir='/tmp', prefix='ap5-deadline-') as directory:
            with patch.object(broker, 'REQUEST_TIMEOUT_SECONDS', .1), \
                    patch.object(broker, '_read_initial_request', side_effect=delayed_read):
                server = broker.BrokerServer(Path(directory)/'b', fixture, school_uid=os.geteuid())
                server.start()
                try:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                        client.settimeout(2)
                        client.connect(str(server.path))
                        client.sendall(json.dumps(dict(tool='ordinary', arguments={}, credential={})).encode()+b'\n')
                        with client.makefile('rb') as incoming:
                            self.assertEqual(json.loads(incoming.readline()), broker.refused())
                    self.assertEqual(fixture.calls, [])
                finally:
                    server.stop()

    def test_control_read_honors_earlier_source_deadline(self):
        incoming, outgoing = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            incoming.settimeout(2)
            with self.assertRaises(TimeoutError):
                broker._read_initial_request(incoming, allow_eof=True, deadline=time.monotonic()+.05)
            self.assertEqual(incoming.gettimeout(), 2)
        finally:
            incoming.close()
            outgoing.close()

    def test_stop_unblocks_all_incomplete_initial_clients(self):
        fixture = FixtureBroker()
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='ap5-02-') as directory:
            server = broker.BrokerServer(Path(directory)/'b', fixture, school_uid=os.geteuid())
            clients = []
            entered = threading.Event()
            count_lock = threading.Lock()
            count = 0
            original_read = broker._read_initial_request

            def observe(connection, **kwargs):
                nonlocal count
                with count_lock:
                    count += 1
                    if count == 3:
                        entered.set()
                return original_read(connection, **kwargs)

            with patch.object(broker, '_read_initial_request', side_effect=observe):
                server.start()
                stopper = None
                try:
                    for data in (b'', b'{', b'{"tool":'):
                        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        clients.append(client)
                        client.connect(str(server.path))
                        if data:
                            client.sendall(data)
                    self.assertTrue(entered.wait(2), 'all permitted clients reached request reader')
                    stopper = threading.Thread(target=server.stop)
                    stopper.start()
                    stopper.join(1.5)
                    self.assertFalse(stopper.is_alive(), 'stop retained incomplete initial handlers')
                    self.assertFalse(server.path.exists())
                    self.assertEqual(fixture.calls, [])
                    self.assertEqual(server.server.connections, {})
                    self.assertTrue(all(not thread.is_alive() for thread in server.server._threads))
                finally:
                    for client in clients:
                        client.close()
                    if stopper is None:
                        server.stop()
                    else:
                        stopper.join(3)
                        self.assertFalse(stopper.is_alive(), 'fixture cleanup did not drain')

    def test_trickle_cannot_extend_absolute_read_deadline(self):
        incoming, outgoing = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        incoming.settimeout(.15)
        ended = threading.Event()
        errors = []

        def receive():
            try:
                broker._read_initial_request(incoming)
            except (OSError, ValueError) as error:
                errors.append(error)
            finally:
                ended.set()

        with patch.object(broker, 'REQUEST_TIMEOUT_SECONDS', .15, create=True):
            reader = threading.Thread(target=receive)
            started = time.monotonic()
            reader.start()
            try:
                while time.monotonic()-started < .6 and not ended.is_set():
                    outgoing.sendall(b' ')
                    ended.wait(.025)
                self.assertTrue(ended.is_set(), 'trickle reset the request timeout')
                self.assertLess(time.monotonic()-started, .45)
                self.assertTrue(errors)
                self.assertEqual(incoming.gettimeout(), .15)
            finally:
                outgoing.close()
                reader.join(2)
                incoming.close()
                self.assertFalse(reader.is_alive())


class BrokerBusinessDrainTests(unittest.TestCase):
    setUp = runtime_tests.RuntimeTests.setUp
    call = runtime_tests.RuntimeTests.call

    def test_stop_waits_for_admitted_usage_and_cancellation_fence(self):
        from copy import deepcopy
        from adapters.intelligence.openrouter_client import HTTPResponse

        enrollment = self.call('enroll_learning_book', {})['data']['enrollment_id']
        args = {'enrollment_id': enrollment, 'batch_limit': 1}
        credential = self.signer.issue(self.event, 'study_book', args)
        original_credential = deepcopy(credential)
        admitted = threading.Event()
        release = threading.Event()
        cancelled = threading.Event()
        results = []

        async def transport(*unused):
            admitted.set()
            if not release.wait(4):
                raise TimeoutError('fixture release missing')
            return HTTPResponse(200, {'choices': [{'finish_reason': 'stop',
                'message': {'content': '{}'}}]})

        self.broker.transport = transport
        original_call = self.broker.call
        original_cancel = self.broker.cancel

        async def observe(*values):
            result = await original_call(*values)
            results.append(result)
            return result

        def cancel():
            original_cancel()
            cancelled.set()

        server = broker.BrokerServer(self.root/'b.sock', self.broker, school_uid=os.geteuid())
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stopper = None
        with patch.object(self.broker, 'call', side_effect=observe), \
                patch.object(self.broker, 'cancel', side_effect=cancel):
            server.start()
            try:
                client.connect(str(server.path))
                client.sendall(json.dumps(dict(tool='study_book', arguments=args,
                                              credential=credential)).encode()+b'\n')
                self.assertTrue(admitted.wait(2))
                stopper = threading.Thread(target=server.stop)
                stopper.start()
                self.assertTrue(cancelled.wait(2))
                stopper.join(.65)
                self.assertTrue(stopper.is_alive(), 'stop returned before admitted handler completed')
                self.assertTrue(server.path.exists())
                self.assertEqual(results, [])
                release.set()
                stopper.join(3)
                self.assertFalse(stopper.is_alive())
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0]['status'], 'unknown')
                self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 1)
                self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_records').fetchone()[0], 0)
                self.assertEqual(credential, original_credential)
                self.assertEqual(self.broker._tokens, {})
                self.assertEqual(server.server.connections, {})
                self.assertFalse(server.path.exists())
            finally:
                release.set()
                client.close()
                if stopper is None:
                    server.stop()
                else:
                    stopper.join(3)
                    self.assertFalse(stopper.is_alive())


class BrokerSubmissionDrainTests(unittest.TestCase):
    from adapters.secretary_school.tests.test_broker_socket import U5StudentSocketTests
    setUp = U5StudentSocketTests.setUp

    def test_admitted_core_submission_finishes_before_stop_returns(self):
        admitted = threading.Event()
        release = threading.Event()
        cancelled = threading.Event()
        receipts = []
        original_call = self.student.call
        original_cancel = self.server.server.broker.cancel
        credential = self.signer.issue(self.event, 'create_admin_case', self.args)

        def submit(*values):
            admitted.set()
            if not release.wait(4):
                raise TimeoutError('fixture release missing')
            receipt = original_call(*values)
            receipts.append(receipt)
            return receipt

        def cancel():
            original_cancel()
            cancelled.set()

        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stopper = None
        with patch.object(self.student, 'call', side_effect=submit), \
                patch.object(self.server.server.broker, 'cancel', side_effect=cancel):
            try:
                client.connect(str(self.server.path))
                client.sendall(json.dumps(dict(tool='create_admin_case', arguments=self.args,
                                              credential=credential)).encode()+b'\n')
                self.assertTrue(admitted.wait(2))
                stopper = threading.Thread(target=self.server.stop)
                stopper.start()
                self.assertTrue(cancelled.wait(2))
                stopper.join(.65)
                self.assertTrue(stopper.is_alive())
                self.assertEqual(receipts, [])
                release.set()
                stopper.join(3)
                self.assertFalse(stopper.is_alive())
                self.assertEqual(len(receipts), 1)
                self.assertTrue(receipts[0]['applied'])
                with self.core.store._lock:
                    row = self.core.store.conn.execute('SELECT case_id FROM cases').fetchall()
                self.assertEqual([value[0] for value in row], [receipts[0]['case']['case_id']])
                self.assertEqual(self.server.server.connections, {})
            finally:
                release.set()
                client.close()
                if stopper is not None:
                    stopper.join(3)
                    self.assertFalse(stopper.is_alive())


if __name__ == '__main__':
    unittest.main(verbosity=2)
