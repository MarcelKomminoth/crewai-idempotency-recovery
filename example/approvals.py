"""Local approval journal. Only the trusted application provisions orders."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import sqlite3
from uuid import uuid4


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def _write(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True,
                                 timeout=2, isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


def provision(path, grants):
    """Trusted setup only. An ambiguous binding aborts the entire import."""
    path.touch(exist_ok=False)
    with _write(path) as db:
        db.execute("""CREATE TABLE orders(
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, operation TEXT NOT NULL,
            ref TEXT NOT NULL, target TEXT NOT NULL, amount INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN
            ('FREIGEGEBEN','IN_BEARBEITUNG','BESTÄTIGT','UNGEKLÄRT')),
            shipment TEXT UNIQUE, UNIQUE(scope,operation,ref)) STRICT""")
        db.execute("""CREATE TABLE history(
            seq INTEGER PRIMARY KEY, id TEXT NOT NULL REFERENCES orders(id),
            state TEXT NOT NULL, shipment TEXT, utc TEXT NOT NULL) STRICT""")
        for identity, scope, op, ref, target, amount in grants:
            if (not all(type(x) is str and x for x in (identity, scope, op, ref, target))
                    or type(amount) is not int):
                raise ValueError("Invalid approval")
            db.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,'FREIGEGEBEN',NULL)",
                       (identity, scope, op, ref, target, amount))
            db.execute("INSERT INTO history VALUES(NULL,?,'FREIGEGEBEN',NULL,?)",
                       (identity, _utc()))


def _move(db, identity, previous, state, shipment):
    current = None if previous == "FREIGEGEBEN" else shipment
    changed = db.execute("""UPDATE orders SET state=?, shipment=?
        WHERE id=? AND state=? AND shipment IS ?""",
        (state, shipment, identity, previous, current))
    if changed.rowcount != 1:
        raise sqlite3.IntegrityError("Reservation no longer matches")
    db.execute("INSERT INTO history VALUES(NULL,?,?,?,?)",
               (identity, state, shipment, _utc()))
