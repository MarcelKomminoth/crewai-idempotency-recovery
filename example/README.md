# Replay an approved order without hiding conflicting evidence

Run in this directory in a clean Windows x64 environment with CPython 3.12.7
and CrewAI 1.15.56 already installed. Use a short, writable local temp path.
No API key, external service or model download is required.

```console
python -I -B -X utf8 test_example.py
```

Expect a PASS line and exit code 0. An unexpected event, missing receipt or
second send fails the test. The command creates fresh synthetic journals under
the temporary directory. The supervisor owns the simulated provider. Each
agent starts in a new process with a local scripted model and caching disabled.

* The trusted application grants a stable ID bound to scope, operation, reference,
  target and integer amount. A different task or comment cannot create an order.
* The public `@tool` calls the gateway. A successful transaction saves one
  versioned UTF-8 receipt alongside the proof and confirmation. Replays check
  the effective lock, identity, shipment, payload and proof in one transaction.
  The first test compares both observations as well as the exact saved answer.
* Loss after local commit permits exact replay. Loss after provider commit but
  before local confirmation requires a read-only status check. The first
  receipt produced from that proof is a recovered result.
* The second test holds two actual reads, then delivers booking 1 and 101 for
  the same shipment. One conflict reason survives restart. Normal work stops.
  A forced test call must report the conflict even though a receipt exists.
  A plausible wrong first answer can be accepted before a contradiction is
  known. Only independent authoritative evidence could settle the dispute.

This example covers one synchronous text path and one shared local SQLite
journal. It offers no general exactly-once guarantee and performs no payments.
Use fresh databases. The schema includes a receipt column and has no migration.
