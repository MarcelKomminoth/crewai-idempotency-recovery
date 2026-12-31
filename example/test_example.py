"""Run with python -I -B -X utf8 test_example.py in a clean Windows venv."""
import json
from pathlib import Path
import queue
import sqlite3
import subprocess
import sys
import os
import threading
from contextlib import closing, ExitStack
from uuid import uuid4

if not __debug__ or not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("Use the command in README.md with assertions enabled.")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import approvals
from isolation import environment
import provider
import status_api
from recovery import CONFLICT, CONTEXT

for name in ("approvals", "recovery", "provider", "status_api", "isolation"):
    assert Path(sys.modules[name].__file__).resolve().parent == HERE


class Worker:
    def __init__(self, stack, journal, mode):
        folder = provider.unused(journal.parent / uuid4().hex[:8])
        folder.mkdir()
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "agent.py"),
               mode, str(journal)]
        self.p = stack.enter_context(subprocess.Popen(
            cmd, cwd=folder, env=environment(folder), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True, encoding="utf8"))
        self.events = queue.Queue()
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        for line in self.p.stdout:
            if line.startswith("@demo "):
                self.events.put(json.loads(line[6:]))
        self.events.put({"kind": "end"})

    def take(self, kind):
        event = self.events.get(timeout=100)
        print(json.dumps(event), flush=True)
        assert event["kind"] == kind, (kind, event)
        return event

    def give(self, reply):
        self.p.stdin.write(json.dumps(reply) + "\n")
        self.p.stdin.flush()

    def finish(self, code=0):
        self.take("end")
        assert self.p.wait(timeout=20) == code


def exercise(folder, conflict):
    provider.unused(folder).mkdir()
    journal = folder / "orders.sqlite"
    approvals.provision(journal, [(uuid4().hex, *CONTEXT, "A", "TEST", 1000)])
    with ExitStack() as stack:
        ledger = stack.enter_context(closing(provider.Ledger(folder)))
        initial = Worker(stack, journal, "seed" if conflict else "agent")
        if not conflict:
            initial.take("loaded")
            initial.take("tool_body")
        sent = initial.take("send")
        shipment = sent["shipment"]
        ledger.release(ledger.accept(shipment, sent["payload"]))
        if conflict:
            initial.give("stop")
            initial.finish(86)
            pair = [Worker(stack, journal, "check") for _ in range(2)]
            replies = []
            for reader in pair:
                query = reader.take("lookup")
                assert query["shipment"] == shipment
                replies.append(status_api.lookup(ledger.path, query["channel"], shipment))
            # Both read the same pending shipment. Hold the second response until commit.
            assert [r[0]["booking"] for r in replies] == [1, 1]
            replies[1][0]["booking"] = 101
            for reader, reply, expected in zip(pair, replies, ("BESTÄTIGT", CONFLICT)):
                reader.give(reply)
                assert reader.take("status")["value"] == expected
                reader.finish()
        else:
            initial.give(status_api.lookup(ledger.path, status_api.CHANNEL, shipment))
            assert initial.take("decision")["status"] == "BESTÄTIGT"
            original = initial.take("receipt")["value"]
            assert initial.take("observation")["value"] == original
            initial.finish()

        later = Worker(stack, journal, "probe" if conflict else "agent")
        if conflict:
            assert later.take("status")["value"] == CONFLICT
            later.take("forced_probe")
        later.take("loaded")
        later.take("tool_body")
        decision = later.take("decision")["status"]
        if conflict:
            assert decision == CONFLICT
            assert later.take("observation")["value"] == CONFLICT + " A"
        else:
            assert decision == "BEREITS_BESTÄTIGT"
            assert later.take("receipt")["value"].encode() == original.encode()
            assert later.take("observation")["value"] == original
        later.finish()

    rows = provider.snapshot(folder)
    assert len(rows) == 1 and rows[0]["booking"] == 1
    with closing(sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True)) as db:
        saved, = db.execute("SELECT answer FROM proofs").fetchall()
        assert json.loads(saved[0])["shipment"] == shipment
        assert db.execute("SELECT count(*) FROM reasons WHERE reason='BELEGKONFLIKT'").fetchone() == (int(conflict),)
        if not conflict:
            assert saved[0] == original


if __name__ == "__main__":
    root = provider.unused(Path(os.environ["TEMP"]) / ("receipts-" + uuid4().hex[:8]))
    root.mkdir()
    provider.safe(root)
    exercise(root / "repeat", False)
    exercise(root / "conflict", True)
    print("PASS - same receipt after restart, conflict held, one booking per case")
