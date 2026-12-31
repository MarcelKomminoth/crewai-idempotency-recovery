"""CrewAI adapter for an already approved synthetic order."""
from crewai.tools import tool
from crewai.tools.tool_failure import ToolFailure
from pydantic import StrictInt
from gateway import submit
from recovery import CONTEXT, confirmed


def booking_tool(journal, send, observe):
    @tool("test_booking")
    def book(order_ref: str, target: str, amount_minor: StrictInt) -> str | ToolFailure:
        """Book an approved test order or return its original receipt."""
        observe("tool_body", payload=dict(order_ref=order_ref, target=target,
                                          amount_minor=amount_minor))
        status, identity, shipment = submit(
            journal, *CONTEXT, order_ref, target, amount_minor, send)
        answer = None
        if status in ("BESTÄTIGT", "BEREITS_BESTÄTIGT"):
            answer, error = confirmed(journal, identity, shipment,
                                      order_ref, target, amount_minor)
            if error:
                status = error
        observe("decision", status=status, identity=identity, shipment=shipment)
        if answer is None:
            return ToolFailure(message=f"{status} {order_ref}", retryable=False)
        observe("receipt", value=answer, source=status)
        return answer

    return book
