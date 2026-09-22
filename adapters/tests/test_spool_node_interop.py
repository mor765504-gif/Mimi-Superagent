"""Proves adapters/spool-node/spool.mjs's appendEnvelope() writes a file the
Python FileSpool can drain: same directory layout, same *.json convention,
same contract-valid envelope shape. This is what lets the WhatsApp collector
(Node, appends only) and the Lane D drainer (Python, appends + drains) share
one spool directory safely.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent

from assisthub_core import contracts as c
from adapters.spool import FileSpool

SPOOL_NODE_DIR = Path(__file__).resolve().parents[1] / "spool-node"
NOW = "2026-09-22T08:00:00+00:00"


class NodeAppendPythonDrainTest(unittest.TestCase):
    def setUp(self):
        if shutil.which("node") is None:
            self.skipTest("node not available on PATH")
        self.root = tempfile.mkdtemp(prefix="litpipe-spool-node-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_node_appended_envelope_is_valid_and_drainable(self):
        script = dedent(
            """
            import { appendEnvelope, makeEnvelope } from %r;
            const envelope = makeEnvelope({
              source: "whatsapp",
              sourceEventId: "1203630@g.us:3EB0ABCDEF",
              kind: "message",
              payload: { chat_jid: "1203630@g.us", text_body: "hello from node" },
              observedAt: %r,
              occurredAt: null,
            });
            await appendEnvelope(%r, "whatsapp", envelope);
            """
            % (str(SPOOL_NODE_DIR / "spool.mjs"), NOW, self.root)
        )
        script_path = Path(self.root) / "append_one.mjs"
        script_path.write_text(script, encoding="utf-8")
        result = subprocess.run(["node", str(script_path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, "stdout=%s stderr=%s" % (result.stdout, result.stderr))

        # The Python spool must see exactly the file Node wrote, as a
        # contract-valid envelope, at the *.json convention it expects.
        spool = FileSpool(self.root, "whatsapp")
        self.assertEqual(spool.status()["queued"], 1)
        files = spool._envelope_files()
        self.assertEqual(len(files), 1)
        on_disk = json.loads(files[0].read_text("utf-8"))
        c.validate_envelope(on_disk)  # raises ContractError if malformed
        self.assertEqual(on_disk["source_event_id"], "1203630@g.us:3EB0ABCDEF")
        self.assertEqual(on_disk["idempotency_key"], "whatsapp:1203630@g.us:3EB0ABCDEF")

        received = []
        drained = spool.drain(lambda env: (received.append(env), c.validate_receipt({
            "receipt_id": "r1", "idempotency_key": env["idempotency_key"], "status": "accepted",
            "content_hash": env["content_hash"], "recorded_at": NOW, "detail": None,
        }))[1])
        self.assertEqual(drained, 1)
        self.assertEqual(spool.status()["queued"], 0)
        self.assertEqual(received[0]["payload"]["text_body"], "hello from node")


if __name__ == "__main__":
    unittest.main()
