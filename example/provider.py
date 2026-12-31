"""Independent SQLite ledger. The supervisor holds the connection, never the worker."""
from pathlib import Path
import json,sqlite3,datetime,time,os
import stat
def safe(p):
    assert p.is_absolute() and p.resolve(strict=True)==p and '..' not in p.parts
    for q in [*p.parents,p]:assert not os.lstat(q).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if p.is_file():assert p.stat().st_nlink==1
    return p
def unused(p):
    safe(p.parent)
    assert not os.path.lexists(p)
    return p
def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='microseconds')
def save(p,v):
    with unused(p).open('x',encoding='utf8',newline='\n') as f:
        json.dump(v,f,ensure_ascii=False,indent=2)
        f.write('\n')
class Ledger:
    def __init__(self,folder):
        self.path=unused(folder/'provider.sqlite')
        self.db=sqlite3.connect(self.path,timeout=2)
        self.db.execute("pragma synchronous=FULL")
        self.db.execute('pragma foreign_keys=ON')
        self.db.execute('pragma temp_store=MEMORY')
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS receipts(id integer primary key, shipment text unique not null,
           payload text not null, utc text, ns integer);
        CREATE TABLE IF NOT EXISTS bookings(id integer primary key, receipt integer unique references receipts(id),
           utc text, ns integer);
        """)
    def accept(self,shipment,payload):
        with self.db:
            n=self.db.execute("insert into receipts(shipment,payload,utc,ns) values(?,?,?,?)",
                (shipment,json.dumps(payload,separators=(',',':')),now(),time.monotonic_ns())).lastrowid
        return n
    def release(self,receipt):
        with self.db:
            self.db.execute('insert or ignore into bookings(receipt,utc,ns) values(?,?,?)',(receipt,now(),time.monotonic_ns()))
            return self.db.execute('select id from bookings where receipt=?',(receipt,)).fetchone()[0]
    def close(self):
        self.db.close()
def snapshot(folder):
    db=sqlite3.connect((folder/'provider.sqlite').resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
    try:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        assert not list(db.execute('pragma foreign_key_check'))
        return [dict(receipt=a,shipment=b,payload=json.loads(c),booking=d,accepted_utc=e,booked_utc=f,accepted_ns=g,booked_ns=h)
            for a,b,c,d,e,f,g,h in db.execute('select r.id,shipment,payload,b.id,r.utc,b.utc,r.ns,b.ns from receipts r left join bookings b on b.receipt=r.id order by r.id')]
    finally:db.close()
def controls(ev):
    folder=ev/'controls'
    unused(folder).mkdir()
    sample=dict(order_ref='A',target='TEST',amount_minor=1000)
    result={}
    for name,count in [('zero',0),('one',1),('two',2)]:
        path=folder/name
        unused(path).mkdir()
        ledger=Ledger(path)
        try:
            for i in range(count):
                n=ledger.accept('control-'+str(i+1),sample)
                ledger.release(n)
        finally:ledger.close()
        rows=snapshot(path)
        assert len(rows)==count and len({r['booking'] for r in rows})==count
        assert all(r['payload']==sample and r['booking'] for r in rows)
        result[name]=rows
    save(folder/'controls.json',dict(verified=True,ended=now(),results=result))
    print('Verified: 0 / 1 / 2')
if __name__=='__main__': controls(Path(__file__).resolve().parent)
