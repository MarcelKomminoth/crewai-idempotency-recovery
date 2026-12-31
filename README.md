# When should a CrewAI tool withhold a stored receipt?

One booking doesn’t tell you whether a retry returned the right answer. In an early test, the order went through once, but the second call returned “already confirmed” instead of the original receipt.

This example explores [CrewAI #5802](https://github.com/crewAIInc/crewAI/issues/5802) using a synchronous `@tool` on unmodified CrewAI 1.15.56. The application decides when to replay a receipt.

## What the two tests show

| Case | Submissions | Simulated bookings | What the agent sees after restart |
| --- | ---: | ---: | --- |
| Confirmed order | 1 | 1 | The original receipt, byte for byte |
| Conflicting status replies | 1 | 1 | A request for manual review |

**Confirmed order.** The application assigns an ID to an approved order, reserves it before sending and stores the receipt alongside the confirmation. A new process requests the same order. The test compares both tool results, both observations passed to the model and the stored answer. All five matched in the reference run (117 bytes each).

**Conflicting replies.** The test submits through the application gateway and stops the worker after the simulated provider records the booking but before confirmation arrives. Two recovery workers both read booking 1 before either reply is delivered. The test harness changes only the second reply to 101.

The first reply confirms the order locally. The second records a conflict. After restart, even an explicit tool call returns `MANUELLE_KLÄRUNG BELEGKONFLIKT A` (manual review required for order A). The receipt stays on record. The tool sends nothing further.

The provider enforces unique shipment IDs. The test also checks the send events, so counting bookings alone cannot hide an extra submission.

## Run locally

1. Use a clean, activated Windows x64 virtual environment with CPython 3.12.7, CrewAI 1.15.56 and Pydantic 2.12.5. The tool imports `StrictInt` from Pydantic.
2. Point `TEMP` to an existing, writable local directory. Use a short absolute path without junctions or symbolic links.
3. From the [example directory](example/), run

```console
python -I -B -X utf8 test_example.py
```

Expect exit code 0 and this final line

```text
PASS - same receipt after restart, conflict held, one booking per case
```

No API key or live account is needed. Each run creates fresh synthetic journals under `TEMP`. The output can contain local paths. Review logs before sharing them.

## Limits

- The conflict requires two overlapping checks. The application does not routinely poll confirmed orders again. A wrong first reply can be accepted before the contradiction arrives. A conflict cannot tell us which reply is correct or retract a receipt already delivered.
- Both tests use one Windows PC, shared local SQLite storage, a scripted model and caching disabled. They exercise process restarts with `max_retry_limit=0`. The automatic task retry and the earlier “already confirmed” control are separate experiments outside this example.
- The tool uses one receipt format and makes no real payments. The tests provide no general guarantee of exactly-once execution.

## Authorship

I focused on the failure analysis and recovery design. I used ChatGPT and Codex for implementation, testing and documentation.

[Marcel F. Komminoth](https://github.com/MarcelKomminoth)
