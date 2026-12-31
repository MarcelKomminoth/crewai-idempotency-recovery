"""Isolated application process. The supervisor alone owns the provider."""
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from isolation import protect

mode, path = sys.argv[1:]
journal = Path(path)
protect(journal)
import approvals
import gateway
import recovery


def event(kind, **data):
    print("\n@demo", json.dumps(dict(kind=kind, **data)), flush=True)


def request(kind, **data):
    event(kind, **data)
    reply = json.loads(sys.stdin.readline())
    if reply == "stop":
        os._exit(86)
    return reply


def send(shipment, payload):
    return request("send", shipment=shipment, payload=payload)


def lookup(channel, shipment):
    return request("lookup", shipment=shipment, channel=channel)


def run_agent():
    import crewai
    from crewai import Agent, Crew, Task
    from crewai.llms.base_llm import BaseLLM
    import booking

    assert crewai.__version__ == "1.15.56"
    for module in (approvals, gateway, recovery, booking):
        assert Path(module.__file__).resolve().parent == HERE
    assert Path(crewai.__file__).is_relative_to(Path(sys.prefix))
    event("loaded", source=str(HERE), framework=crewai.__file__, pid=os.getpid())

    class Local(BaseLLM):
        def __init__(self):
            super().__init__(model="local-script")

        def supports_function_calling(self):
            return False

        def supports_stop_words(self):
            return False

        def get_context_window_size(self):
            return 4096

        def call(self, messages, **kwargs):
            if not calls:
                calls.append("action")
                return ('Thought: Submit once.\nAction: test_booking\nAction Input: '
                        '{"order_ref":"A","target":"TEST","amount_minor":1000}')
            assert len(calls) == 1
            calls.append("observation")
            text = "\n".join(str(m["content"]) for m in messages[-2:])
            event("observation", value=text.rsplit("\nObservation: ", 1)[1].splitlines()[0])
            return "Thought: Finished.\nFinal Answer: Done."

        async def acall(self, *args, **kwargs):
            raise RuntimeError("Synchronous example only")

    calls = []
    clerk = Agent(role="Clerk", goal="Submit the approved test order.",
                  backstory="You run a simulation.", llm=Local(),
                  tools=[booking.booking_tool(journal, send, event)],
                  allow_delegation=False, max_retry_limit=0, max_iter=3, cache=False)
    task = Task(description="Submit the test order.", expected_output="Done.", agent=clerk)
    Crew(agents=[clerk], tasks=[task], cache=False, memory=False, tracing=False,
         planning=False, share_crew=False, verbose=False).kickoff()
    assert calls == ["action", "observation"]


if mode == "seed":
    gateway.submit(journal, *recovery.CONTEXT, "A", "TEST", 1000, send)
    raise AssertionError("Expected interruption")
if mode in ("check", "probe"):
    status, = recovery.reconcile(journal, lookup).values()
    event("status", value=status)
    if mode == "check":
        raise SystemExit
    event("forced_probe")
run_agent()
