"""Reconcile persisted orders through one fixed read-only status channel."""
from datetime import datetime, timezone
import json
import sqlite3
from typing import NamedTuple

from approvals import _move, _utc, _write

CHANNEL = ("local-provider", "sandbox-account")
CONTEXT = ("local-example", "order")
OPEN = ("IN_BEARBEITUNG", "UNGEKLÄRT")


class Order(NamedTuple):
    id: str
    scope: str
    operation: str
    ref: str
    target: str
    amount: int
    state: str
    shipment: str | None


def _check(ok):
    if not ok:
        raise sqlite3.IntegrityError("Inconsistent journal")


def _orders(db):
    _check(db.execute("PRAGMA quick_check").fetchall() == [("ok",)])
    _check(not db.execute("PRAGMA foreign_key_check").fetchall())
    rows = [Order(*r) for r in db.execute(
        "SELECT id,scope,operation,ref,target,amount,state,shipment FROM orders ORDER BY rowid")]
    _check(rows and len({r.id for r in rows}) == len(rows))
    _check(len({r.ref for r in rows}) == len(rows))
    sent = [r.shipment for r in rows if r.shipment is not None]
    _check(len(sent) == len(set(sent)))
    for r in rows:
        _check((r.scope, r.operation) == CONTEXT)
        _check(all(type(v) is str and v for v in (r.id, r.ref, r.target)))
        _check(type(r.amount) is int)
        history = db.execute("SELECT state,shipment FROM history WHERE id=? ORDER BY seq",
                             (r.id,)).fetchall()
        states = [s for s, _ in history]
        _check(states in (["FREIGEGEBEN"], ["FREIGEGEBEN", OPEN[0]],
                          ["FREIGEGEBEN", *OPEN], ["FREIGEGEBEN", OPEN[0], "BESTÄTIGT"],
                          ["FREIGEGEBEN", *OPEN, "BESTÄTIGT"]))
        _check(history[0][1] is None and history[-1] == (r.state, r.shipment))
        _check(all(ship and ship == r.shipment for _, ship in history[1:]))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='proofs'").fetchone():
        for key, ship, provider, account, bid in db.execute(
                "SELECT id,shipment,provider,account,booking FROM proofs"):
            _check((provider, account) == CHANNEL and type(bid) is int and bid > 0)
            _check(any(r.id == key and r.shipment == ship and r.state == "BESTÄTIGT"
                       for r in rows))
    for row in rows:
        if row.state == "BESTÄTIGT" and not _locked(db, row.id, row.shipment):
            _proof(db, row)
    return rows


CONFLICT = "MANUELLE_KLÄRUNG BELEGKONFLIKT"


def _locked(db, identity, shipment):
    if not shipment or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='reasons'").fetchone():
        return False
    return db.execute("""SELECT 1 FROM reasons
        WHERE id=? AND shipment=? AND reason='BELEGKONFLIKT'""",
        (identity, shipment)).fetchone() is not None


def snapshot(path):
    # mode=rw also allows SQLite to roll back an interrupted transaction.
    with _write(path) as db:
        return [r._replace(state=CONFLICT) if _locked(db, r.id, r.shipment) else r
                for r in _orders(db)]


def _extend(db):
    db.execute("""CREATE TABLE IF NOT EXISTS proofs(
        id TEXT PRIMARY KEY REFERENCES orders(id), shipment TEXT UNIQUE NOT NULL,
        provider TEXT NOT NULL, account TEXT NOT NULL, booking INTEGER NOT NULL,
        receipt INTEGER NOT NULL, utc TEXT NOT NULL, answer TEXT NOT NULL,
        UNIQUE(provider,account,booking), UNIQUE(provider,account,receipt)) STRICT""")
    db.execute("""CREATE TABLE IF NOT EXISTS reasons(
        id TEXT NOT NULL REFERENCES orders(id), shipment TEXT NOT NULL,
        reason TEXT NOT NULL, utc TEXT NOT NULL, PRIMARY KEY(id,shipment,reason)) STRICT""")


def _reason(r, response):
    if type(response) is not list or not response:
        return "KEIN_BELEG"
    if len(response) != 1:
        return "MEHRDEUTIG"
    p = response[0]
    if type(p) is not dict:
        return "UNVOLLSTÄNDIG"
    if (p.get("provider"), p.get("account")) != CHANNEL:
        return "FREMDER_KONTEXT"
    if p.get("shipment") != r.shipment:
        return "FREMDE_SENDUNG"
    if p.get("order_ref") != r.ref:
        return "REFERENZKONFLIKT"
    if p.get("target") != r.target:
        return "ZIELKONFLIKT"
    if type(p.get("amount_minor")) is not int or p["amount_minor"] != r.amount:
        return "BETRAGSKONFLIKT"
    if p.get("state") == "RECEIVED":
        return "NUR_EMPFANG"
    if p.get("state") != "BOOKED" or p.get("final") is not True:
        return "NICHT_ENDGÜLTIG"
    for field in ("booking", "receipt"):
        if type(p.get(field)) is not int or p[field] <= 0:
            return "BEZUG_FEHLT"
    try:
        if datetime.fromisoformat(p["expires"]) <= datetime.now(timezone.utc):
            return "ABGELAUFEN"
    except (KeyError, TypeError, ValueError):
        return "FRIST_UNKLAR"
    return None


def _note(db, r, reason):
    _extend(db)
    db.execute("""INSERT INTO reasons VALUES(?,?,?,?)
        ON CONFLICT(id,shipment,reason) DO NOTHING""", (r.id, r.shipment, reason, _utc()))


def _current(db, expected):
    """Revalidate the exact pending order under the existing write lock."""
    matches = [r for r in _orders(db) if r.id == expected.id]
    _check(len(matches) == 1 and type(expected.amount) is int)
    current = matches[0]
    _check(current[:6] == expected[:6] and current.shipment == expected.shipment)
    _check(expected.state in OPEN and expected.shipment)
    if current.state == "BESTÄTIGT":
        if expected.state == "UNGEKLÄRT":
            _check(db.execute("SELECT 1 FROM history WHERE id=? AND state='UNGEKLÄRT'",
                              (current.id,)).fetchone())
        proofs = db.execute("""SELECT booking,receipt FROM proofs
            WHERE id=? AND shipment=? AND provider=? AND account=?""",
            (current.id, current.shipment, *CHANNEL)).fetchall()
        _check(len(proofs) == 1 and all(type(v) is int and v > 0 for v in proofs[0]))
        return current, proofs[0]
    _check(current == expected or
           (expected.state == "IN_BEARBEITUNG" and current.state == "UNGEKLÄRT"))
    return current, None


def _conflicting(db, r, stored, response, reason):
    """Retain distinct final statements in the same fixed test channel."""
    if reason not in (None, "BETRAGSKONFLIKT"):
        return False
    p = response[0]
    amount = p.get("amount_minor")
    if type(amount) is not int or _reason(r._replace(amount=amount), response):
        return False
    incoming = (p["booking"], p["receipt"], amount)
    known = (*stored, r.amount) if stored else None
    if incoming == known:
        return False
    if not known and not reason and not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='conflicts'").fetchone():
        return False
    db.execute("""CREATE TABLE IF NOT EXISTS conflicts(
        id TEXT NOT NULL REFERENCES orders(id), shipment TEXT NOT NULL,
        provider TEXT NOT NULL, account TEXT NOT NULL,
        booking INTEGER NOT NULL, receipt INTEGER NOT NULL, amount INTEGER NOT NULL,
        utc TEXT NOT NULL,
        PRIMARY KEY(id,shipment,provider,account,booking,receipt,amount)) STRICT""")
    key = (r.id, r.shipment, *CHANNEL)
    if not known and not reason and not db.execute(
            "SELECT 1 FROM conflicts WHERE id=? AND shipment=? AND provider=? AND account=?",
            key).fetchone():
        return False
    for item in (known, incoming):
        if item:
            db.execute("""INSERT INTO conflicts VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT DO NOTHING""", (*key, *item, _utc()))
    count = db.execute("""SELECT count(*) FROM conflicts
        WHERE id=? AND shipment=? AND provider=? AND account=?""", key).fetchone()[0]
    if count > 1:
        _note(db, r, "BELEGKONFLIKT")
        return True
    return False


def settle(path, expected, response, before_commit=None, error=None):
    """The status read has already finished. Commit before returning success."""
    with _write(path) as db:
        current, stored = _current(db, expected)
        if _locked(db, current.id, current.shipment):
            return CONFLICT
        reason = error or _reason(current, response)
        if _conflicting(db, current, stored, response, reason):
            return CONFLICT
        if stored is not None:
            if reason:
                _note(db, current, reason)
                return "BEREITS_BESTÄTIGT HINWEIS " + reason
            return "BEREITS_BESTÄTIGT"
        _extend(db)
        if reason is None:
            p = response[0]
            if db.execute("""SELECT 1 FROM proofs WHERE provider=? AND account=?
                             AND (booking=? OR receipt=?)""",
                          (*CHANNEL, p["booking"], p["receipt"])).fetchone():
                reason = "BELEG_BELEGT"
        if reason:
            _note(db, current, reason)
            return "MANUELLE_KLÄRUNG " + reason
        answer = render(current, p["booking"], p["receipt"])
        db.execute("INSERT INTO proofs VALUES(?,?,?,?,?,?,?,?)",
                   (current.id, current.shipment, *CHANNEL, p["booking"],
                    p["receipt"], _utc(), answer))
        _move(db, current.id, current.state, "BESTÄTIGT", current.shipment)
        if before_commit:
            before_commit(db, current)
    return "BESTÄTIGT"


def reconcile(path, lookup, before_commit=None):
    """No transport capability. Stop on local errors, never re-provision."""
    try:
        if not path.is_file():
            return {"stop": "MANUELLE_KLÄRUNG JOURNAL_FEHLT"}
        result = {}
        for order in snapshot(path):
            if order.state == CONFLICT:
                result[order.id] = CONFLICT
                continue
            if order.state not in OPEN:
                result[order.id] = ("BEREITS_BESTÄTIGT" if order.state == "BESTÄTIGT"
                                    else "FREIGEGEBEN")
                continue
            try:
                answer = lookup(CHANNEL, order.shipment)
                error = None
            except Exception:
                answer, error = None, "DIENST_NICHT_ERREICHBAR"
            result[order.id] = settle(path, order, answer, before_commit, error)
        return result
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        return {"stop": "MANUELLE_KLÄRUNG JOURNALFEHLER"}

def render(row, booking, receipt):
    """The only supported response format. No timestamps or model text."""
    return json.dumps(dict(v=1, ref=row.ref, shipment=row.shipment,
                           booking=booking, receipt=receipt,
                           target=row.target, amount=row.amount),
                      separators=(",", ":"), ensure_ascii=False)


def _proof(db, row):
    records = db.execute("""SELECT booking, receipt, answer FROM proofs
        WHERE id=? AND shipment=? AND provider=? AND account=?""",
        (row.id, row.shipment, *CHANNEL)).fetchall()
    _check(len(records) == 1)
    booking, receipt, answer = records[0]
    _check(all(type(x) is int and x > 0 for x in (booking, receipt)))
    _check(answer == render(row, booking, receipt))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='conflicts'").fetchone():
        _check(not db.execute("SELECT 1 FROM conflicts WHERE id=? OR shipment=?",
                              (row.id, row.shipment)).fetchone())
    return answer


def confirmed(path, identity, shipment, ref, target, amount):
    """Read the effective state and the exact saved result in one transaction."""
    try:
        with _write(path) as db:
            rows = [r for r in _orders(db) if r.id == identity]
            _check(len(rows) == 1 and type(amount) is int and shipment)
            row = rows[0]
            _check(row[:6] == (identity, *CONTEXT, ref, target, amount))
            _check(row.shipment == shipment and row.state == "BESTÄTIGT")
            if _locked(db, identity, shipment):
                return None, CONFLICT
            return _proof(db, row), None
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        return None, "MANUELLE_KLÄRUNG JOURNALFEHLER"
