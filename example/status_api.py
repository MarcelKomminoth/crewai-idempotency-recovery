"""Provider-side status view, outside the application worker."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

CHANNEL = ("local-provider", "sandbox-account")


def lookup(path, channel, shipment):
    if tuple(channel) != CHANNEL:
        raise ValueError("Channel mismatch")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("""SELECT r.id,r.shipment,r.payload,b.id
            FROM receipts AS r LEFT JOIN bookings AS b ON b.receipt=r.id
            WHERE r.shipment=?""", (shipment,)).fetchall()
    expires = datetime.now(timezone.utc) + timedelta(minutes=5)
    result = []
    for receipt, stored, raw, booking in rows:
        payload = json.loads(raw)
        result.append(dict(provider=CHANNEL[0], account=CHANNEL[1], shipment=stored,
            receipt=receipt, booking=booking, order_ref=payload["order_ref"],
            target=payload["target"], amount_minor=payload["amount_minor"],
            state="BOOKED" if booking is not None else "RECEIVED",
            final=booking is not None, expires=expires.isoformat(timespec="microseconds")))
    return result
