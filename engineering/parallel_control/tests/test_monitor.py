"""Exact CONTRACTS v1 Event/EvidenceRecord offline fixtures, not a store."""
from dataclasses import replace
import unittest

from engineering.parallel_control.monitor import classify_event
from engineering.parallel_control.contracts import Event, EvidenceRecord, StateView


def event(seq=1, **changes):
    return replace(Event(event_id=f"event-{seq}", seq=seq, event_type="PRODUCT_DEFECT",
                         occurred_at=None, observed_at=0.0, task_id="task", attempt_id="attempt",
                         controller_epoch=1, incident_id="incident", payload_ref="e1"), **changes)


def evidence(key="e1"):
    return EvidenceRecord(evidence_id=key, producer="trusted-ci", candidate_sha="candidate",
                          target_sha="target", environment_ref="env", dependency_digest="dep",
                          fixture_digest="fixture", assertion_digest="assertion", command_ref="command",
                          observed_at=0.0, outcome="FAIL", output_refs=("out-"+key,))


def view(events=(), decisions=None):
    return StateView(repo_id="repo", revision=7, controller_epoch=1,
                     evidence=(evidence(), evidence("e2")),
                     decision_refs=tuple(decisions or ()))


class MonitorTests(unittest.TestCase):
    def test_incident_dedup_and_new_evidence(self):
        events = [event(i) for i in range(1, 11)]
        snapshot = view(events)
        from engineering.parallel_control.monitor import EventConsumer
        consumer = EventConsumer()
        proposals = [consumer.consume(e, snapshot) for e in events]
        self.assertEqual(sum(p is not None for p in proposals), 1)
        newer = event(11, payload_ref="e2")
        result = consumer.consume(newer, snapshot)
        self.assertEqual(result.data["evidence_refs"], ("e2",))
        self.assertEqual(result.data["incident_id"], "incident")
        self.assertEqual(result.data["action"], "update_incident")

    def test_heartbeat_and_unresolved_evidence_do_not_diagnose(self):
        for ref in (None, "missing"):
            self.assertIsNone(classify_event(event(payload_ref=ref), view()))
        self.assertIsNone(classify_event(event(event_type="heartbeat"), view()))

    def test_existing_decision_resolves_f14(self):
        e = event(event_type="DECISION_REQUIRED", payload_ref="d1")
        result = classify_event(e, view(decisions=("d1",)))
        self.assertEqual(result.data["action"], "use_existing_decision")
        self.assertEqual(result.data["decision_ref"], "d1")
        self.assertFalse(result.data["diagnostic_required"])

    def test_projection_is_replayable_and_does_not_write(self):
        events = [event(2), event(1), event(3)]
        snapshot = view(events)
        before = repr(snapshot)
        from engineering.parallel_control.monitor import EventConsumer
        consumer = EventConsumer()
        consumer.replay(events, snapshot)
        self.assertIsNone(consumer.consume(events[0], snapshot))
        self.assertEqual(repr(snapshot), before)

    def test_one_consumer_serializes_concurrent_deliveries(self):
        from concurrent.futures import ThreadPoolExecutor
        from engineering.parallel_control.monitor import EventConsumer
        consumer = EventConsumer()
        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(lambda i: consumer.consume(event(i), view()), range(1, 11)))
        self.assertEqual(sum(r is not None for r in results), 1)
        newer = consumer.consume(event(11, payload_ref="e2"), view())
        self.assertFalse(newer.data["diagnostic_required"])

    def test_distinct_incidents_and_conflicting_event_identity(self):
        from engineering.parallel_control.monitor import EventConsumer
        consumer = EventConsumer()
        self.assertIsNotNone(consumer.consume(event(), view()))
        self.assertIsNotNone(consumer.consume(event(2, incident_id="another"), view()))
        with self.assertRaises(ValueError):
            consumer.consume(event(1, payload_ref="e2"), view())

    def test_failure_is_not_automatically_product_defect(self):
        result = classify_event(event(event_type="record_evidence"), view())
        self.assertEqual(result.data["category"], "UNCLASSIFIED")


class P1SocketFixture(unittest.TestCase):
    """Synthetic host, canonical P1 writer and real AF_UNIX clients; no mocks."""
    def setUp(self):
        import tempfile
        from pathlib import Path
        from engineering.parallel_control.authority import Authority, RepoBinding, PrincipalBinding, Grant
        from engineering.parallel_control.contracts import ResourceClaim
        from engineering.parallel_control.store import Store
        from engineering.parallel_control.service import ControlService, ControlClient
        self.temp = tempfile.TemporaryDirectory(prefix="p7-", dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.resource = ResourceClaim(resource_id="monitor-consumer", mode="exclusive", scope="repo")
        principals = [PrincipalBinding(principal_ref="c0", role="C0", repo_id="repo"),
                      PrincipalBinding(principal_ref="host-monitor-1", role="EXECUTOR", repo_id="repo"),
                      PrincipalBinding(principal_ref="host-monitor-2", role="EXECUTOR", repo_id="repo"),
                      PrincipalBinding(principal_ref="worker", role="WORKER", repo_id="repo", grant_ref="worker-grant"),
                      PrincipalBinding(principal_ref="trusted-ci", role="LUNA", repo_id="repo", grant_ref="luna-grant")]
        self.auth = Authority([RepoBinding(repo_id="repo", root=root, resources=(self.resource,))], principals,
                              grants=(Grant(grant_ref="luna-grant", principal_ref="trusted-ci", repo_id="repo",
                                            actions=("record_evidence", "append_observation")),
                                      Grant(grant_ref="worker-grant", principal_ref="worker", repo_id="repo",
                                            actions=("append_observation", "record_evidence"))))
        self.auth.bootstrap("c0", 1)
        self.store = Store(root / "state", self.auth)
        self.addCleanup(self.store.close)
        self.service = ControlService(self.store, root / "state" / "control.sock", self.auth).start()
        self.addCleanup(self.service.close)
        self.channels = {name: self.auth.bind_channel(name) for name in ("c0", "trusted-ci", "worker")}
        self.host = ControlClient(self.service.socket_path, self.channels["c0"])
        self.host2 = ControlClient(self.service.socket_path, self.auth.bind_channel("c0"))
        self.luna = ControlClient(self.service.socket_path, self.channels["trusted-ci"])
        self.worker = ControlClient(self.service.socket_path, self.channels["worker"])
        self.counter = 0

    def dispatch(self, client, action, payload):
        from engineering.parallel_control.contracts import ControlRequest
        self.counter += 1
        return client.dispatch(ControlRequest(request_id=f"request-{self.counter}",
                              expected_revision=client.snapshot("repo").revision, action=action, payload=payload))

    def prepare_monitor(self, task_id="monitor-1", client=None, runner="host-monitor-1"):
        from engineering.parallel_control.contracts import TaskSpec, RegisterTask, Transition
        from engineering.parallel_control.monitor import P1Monitor
        spec = TaskSpec(task_id=task_id, repo_id="repo", goal="event consumer only",
                        acceptance_refs=(), base_sha="synthetic", resource_claims=(self.resource,),
                        decision_refs=("regions-already-decided",))
        self.assertEqual(self.dispatch(self.host, "register_task", RegisterTask(task=spec)).status, "ok")
        self.assertEqual(self.dispatch(self.host, "transition", Transition(entity_kind="task", entity_id=task_id, state="READY")).status, "ok")
        return P1Monitor(client or self.host, "repo", task_id, runner, self.resource)

    def record(self, record):
        from engineering.parallel_control.contracts import RecordEvidence
        result = self.dispatch(self.luna, "record_evidence", RecordEvidence(evidence=record))
        self.assertEqual(result.status, "ok")
        # The actual record_evidence event points at a request, not an evidence ID.
        return self.host.events(0, 1000)[-1].payload_ref

    def observe(self, payload_ref, incident="incident", event_type="PRODUCT_DEFECT"):
        from engineering.parallel_control.contracts import AppendObservation
        self.assertEqual(self.dispatch(self.luna, "append_observation", AppendObservation(
            event_type=event_type, incident_id=incident, payload_ref=payload_ref)).status, "ok")


class P1MonitorSocketTests(P1SocketFixture):
    def test_host_acquires_atomic_resource_and_competitor_is_blocked(self):
        first = self.prepare_monitor()
        other = self.prepare_monitor("monitor-2", self.host2, "host-monitor-2")
        result = first.acquire("claim-first", self.host.snapshot("repo").revision)
        self.assertEqual(result.status, "ok")
        competing = other.acquire("claim-other", self.host2.snapshot("repo").revision)
        self.assertEqual(competing.status, "blocked")
        claims = self.host.snapshot("repo").claims
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0].owner_ref, first.attempt_id)
        self.assertEqual(claims[0].claim, self.resource)
        with self.assertRaises(PermissionError):
            other.poll()

    def test_payload_resolution_replay_and_new_evidence(self):
        monitor = self.prepare_monitor()
        self.assertEqual(monitor.acquire("claim", self.host.snapshot("repo").revision).status, "ok")
        request_ref = self.record(evidence())
        self.assertEqual(self.host.event_payload(request_ref)["action"], "record_evidence")
        for _ in range(10):
            self.observe(request_ref)
        proposals = monitor.poll(limit=3)
        # poll is bounded to one page; drain the remaining pages through real socket.
        while monitor.through_seq < self.host.events(0, 1000)[-1].seq:
            proposals += monitor.poll(limit=3)
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0].evidence_refs, ("e1",))
        checkpoint = monitor.through_seq
        monitor.replay(checkpoint, limit=2)
        self.assertEqual(monitor.poll(), ())
        self.observe(request_ref)
        self.assertEqual(monitor.poll(), ())
        fresh_ref = self.record(evidence("e2"))
        self.observe(fresh_ref)
        fresh = monitor.poll()
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0].data["action"], "update_incident")
        self.assertFalse(fresh[0].data["diagnostic_required"])
        self.assertEqual(fresh[0].evidence_refs, ("e2",))
        self.observe("regions-already-decided", event_type="DECISION_REQUIRED")
        decision = monitor.poll()
        self.assertEqual(decision[0].data["action"], "use_existing_decision")

    def test_luna_cannot_claim_reserve_or_build_even_with_grant(self):
        from engineering.parallel_control.contracts import ClaimTask, ReserveResources, RegisterTask, TaskSpec
        from engineering.parallel_control.authority import Grant
        monitor = self.prepare_monitor(client=self.luna)
        # Even an overbroad host grant cannot override the fixed LUNA role ceiling.
        self.auth.bind_grant(Grant(grant_ref="luna-grant", principal_ref="trusted-ci", repo_id="repo",
                                  actions=("claim", "reserve_resources", "register_task", "record_evidence", "append_observation"),
                                  task_ids=("monitor-1",), resource_ids=("monitor-consumer",)))
        self.assertEqual(monitor.acquire("luna-claim", self.luna.snapshot("repo").revision).status, "denied")
        actions = (("claim", ClaimTask(task_id="monitor-1", runner_ref="host-monitor-1")),
                   ("reserve_resources", ReserveResources(owner_ref="unowned", claims=(self.resource,))),
                   ("register_task", RegisterTask(task=TaskSpec(task_id="build", repo_id="repo", goal="build",
                    acceptance_refs=(), base_sha="synthetic", write_set=("product.py",)))))
        for action, payload in actions:
            self.assertEqual(self.dispatch(self.luna, action, payload).status, "denied")
        self.assertEqual(len(self.host.snapshot("repo").attempts), 0)

    def test_separate_process_clients_contend_for_one_consumer(self):
        import json
        import os
        from pathlib import Path
        import subprocess
        import sys
        from concurrent.futures import ThreadPoolExecutor
        self.prepare_monitor()
        self.prepare_monitor("monitor-2", self.host2, "host-monitor-2")
        revision = self.host.snapshot("repo").revision
        source = '''import json,sys
from pathlib import Path
from engineering.parallel_control.contracts import ResourceClaim,to_wire
from engineering.parallel_control.service import ControlClient
from engineering.parallel_control.monitor import P1Monitor
p=json.load(sys.stdin)
client=ControlClient(Path(p["socket"]),p["token"])
m=P1Monitor(client,"repo",p["task"],p["runner"],ResourceClaim(resource_id="monitor-consumer",mode="exclusive",scope="repo"))
r=m.acquire(p["request"],p["revision"])
print(json.dumps(to_wire(r)))
'''
        def invoke(number):
            # Host-issued synthetic channels stay in stdin, not command lines/logs.
            params = dict(socket=str(self.service.socket_path), token=self.auth.bind_channel("c0"),
                          task=f"monitor-{number}", runner=f"host-monitor-{number}",
                          request=f"process-claim-{number}", revision=revision)
            completed = subprocess.run([sys.executable, "-c", source], input=json.dumps(params),
                        text=True, capture_output=True, timeout=10, check=True,
                        env={"PATH": os.defpath, "PYTHONPATH": str(Path.cwd()), "PYTHONDONTWRITEBYTECODE": "1"})
            return json.loads(completed.stdout)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(invoke, (1, 2)))
        self.assertEqual(sum(r["status"] == "ok" for r in results), 1)
        self.assertEqual(sum(r["status"] == "stale" for r in results), 1)
        self.assertEqual(len(self.host.snapshot("repo").claims), 1)
        loser = 1 if results[0]["status"] != "ok" else 2
        from engineering.parallel_control.monitor import P1Monitor
        denied = P1Monitor(self.host2, "repo", f"monitor-{loser}", f"host-monitor-{loser}", self.resource)
        self.assertEqual(denied.acquire("after-race", self.host.snapshot("repo").revision).status, "blocked")

    def test_real_store_restart_rebuilds_only_from_canonical_events(self):
        from engineering.parallel_control.monitor import P1Monitor
        from engineering.parallel_control.service import ControlService
        from engineering.parallel_control.store import Store
        monitor = self.prepare_monitor()
        claim_revision = self.host.snapshot("repo").revision
        self.assertEqual(monitor.acquire("restart-claim", claim_revision).status, "ok")
        self.observe(self.record(evidence()))
        self.assertEqual(len(monitor.poll()), 1)
        boundary, owner = monitor.through_seq, monitor.attempt_id
        # Host has stopped this managed consumer before reconstructing it.
        del monitor
        private_root, socket_path = self.store.root, self.service.socket_path
        self.service.close()
        self.store.close()
        self.store = Store(private_root, self.auth)
        self.addCleanup(self.store.close)
        self.service = ControlService(self.store, socket_path, self.auth).start()
        self.addCleanup(self.service.close)
        resumed = P1Monitor(self.host2, "repo", "monitor-1", "host-monitor-1", self.resource)
        self.assertEqual(resumed.acquire("restart-claim", claim_revision).status, "ok")
        self.assertEqual(resumed.attempt_id, owner)
        resumed.replay(boundary, limit=2)
        self.assertEqual(resumed.poll(), ())
        self.observe("e1")
        self.assertEqual(resumed.poll(), ())
        self.observe(self.record(evidence("e2")))
        self.assertEqual(resumed.poll()[0].data["action"], "update_incident")
        # Rebuilding monitor state made no additional attempts or canonical ledger.
        self.assertEqual(len(self.host.snapshot("repo").attempts), 1)
        self.assertEqual(sorted(p.name for p in private_root.iterdir()),
                         ["control.sock", "state.sqlite3", "writer.lock"])

    def test_unknown_attempt_keeps_claim_but_cannot_consume(self):
        from engineering.parallel_control.contracts import Transition, ReleaseResources
        monitor = self.prepare_monitor()
        competitor = self.prepare_monitor("monitor-2", self.host2, "host-monitor-2")
        self.assertEqual(monitor.acquire("unknown-claim", self.host.snapshot("repo").revision).status, "ok")
        for state in ("STARTING", "UNKNOWN"):
            self.assertEqual(self.dispatch(self.host, "transition", Transition(entity_kind="attempt",
                             entity_id=monitor.attempt_id, state=state)).status, "ok")
        with self.assertRaises(PermissionError):
            monitor.poll()
        self.assertEqual(self.dispatch(self.host, "release_resources", ReleaseResources(owner_ref=monitor.attempt_id)).status, "blocked")
        self.assertEqual(competitor.acquire("compete-unknown", self.host.snapshot("repo").revision).status, "blocked")

    def test_unresolved_payload_does_not_advance_cursor(self):
        monitor = self.prepare_monitor()
        self.assertEqual(monitor.acquire("missing-claim", self.host.snapshot("repo").revision).status, "ok")
        monitor.poll()
        boundary = monitor.through_seq
        with self.assertRaises(ValueError):
            monitor.replay(9999)
        self.assertEqual(monitor.through_seq, boundary)
        self.observe("missing-evidence")
        with self.assertRaises(PermissionError):
            monitor.poll()
        self.assertEqual(monitor.through_seq, boundary)


if __name__ == "__main__":
    unittest.main()
