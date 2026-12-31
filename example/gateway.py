"""Approval and reservation with receipt-aware confirmation."""
import sqlite3
from uuid import uuid4
from approvals import _write, _move
from recovery import Order, _orders, settle, _note, _current, _locked, CONFLICT

def submit(path, scope, operation, order_ref, target, amount_minor, send, reserved=None):
    """Return status, approval identity and the new or existing shipment ID."""
    if (not all(type(v) is str and v for v in (scope, operation, order_ref, target))
            or type(amount_minor) is not int):
        return "UNGÜLTIGE_EINGABE", None, None
    try:
        with _write(path) as db:
            _orders(db)
            rows = db.execute("""SELECT id, ref, target, amount, state, shipment
                FROM orders WHERE scope=? AND operation=? AND ref=?""",
                (scope, operation, order_ref)).fetchall()
            if len(rows) != 1:
                return "KEINE_EINDEUTIGE_FREIGABE", None, None
            identity, ref, approved_target, amount, state, old = rows[0]
            if _locked(db, identity, old):
                return CONFLICT, identity, old
            if amount_minor != amount:
                return "BETRAGSKONFLIKT", identity, None
            if target != approved_target:
                return "ZIELKONFLIKT", identity, None
            if state == "BESTÄTIGT":
                return "BEREITS_BESTÄTIGT", identity, old
            if state != "FREIGEGEBEN":
                return "KLÄRUNG_ERFORDERLICH", identity, old
            shipment = uuid4().hex
            _move(db, identity, state, "IN_BEARBEITUNG", shipment)
    except (sqlite3.Error, OSError, OverflowError):
        return "JOURNALFEHLER_KLÄRUNG", None, None

    pending = Order(identity, scope, operation, ref, approved_target, amount,
                    "IN_BEARBEITUNG", shipment)
    if reserved:
        reserved(pending)
    try:
        proof = send(shipment, dict(order_ref=ref, target=approved_target,
                                    amount_minor=amount))
    except Exception:
        try:
            with _write(path) as db:
                current, stored = _current(db, pending)
                if _locked(db, identity, shipment):
                    return CONFLICT, identity, shipment
                if stored is not None:
                    return "BEREITS_BESTÄTIGT", identity, shipment
                if current.state == pending.state:
                    _move(db, identity, pending.state, "UNGEKLÄRT", shipment)
                _note(db, current, "ANTWORT_UNGESICHERT")
        except (sqlite3.Error, OSError, OverflowError):
            return "JOURNALFEHLER_KLÄRUNG", identity, shipment
        return "KLÄRUNG_ERFORDERLICH", identity, shipment
    try:
        status = settle(path, pending, proof)
        return status, identity, shipment
    except (sqlite3.Error, OSError, OverflowError):
        return "JOURNALFEHLER_KLÄRUNG", identity, shipment
