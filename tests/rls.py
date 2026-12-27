from .db import *
with database():
    with psycopg.connect(os.environ["DATABASE_URL"],autocommit=True) as db:
        for role in ["worldsync_service","untrusted"]:
            if not db.execute("select 1 from pg_roles where rolname=%s",(role,)).fetchone():
                db.execute("create role "+role+" nologin")
        db.execute(Path("cloud/backend.sql").read_text())
        db.execute("set role worldsync_service")
        assert db.execute("select state from worldsync.worlds for update").fetchone()==("Idle",)
        db.execute("update worldsync.worlds set data=data")
        audit(db,'worker','test')
        db.execute("reset role")
        db.execute("grant usage on schema worldsync to untrusted")
        db.execute("grant select,update on worldsync.worlds,worldsync.audit_events to untrusted")
        db.execute("set role untrusted")
        assert not db.execute("select * from worldsync.worlds").fetchall()
        assert not db.execute("select * from worldsync.audit_events").fetchall()
        assert not db.execute("update worldsync.worlds set data=data").rowcount
        print("PASS service access, RLS denied reads and writes")
