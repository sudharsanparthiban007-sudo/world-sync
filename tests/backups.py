from .sync import *


def run():
    r2().create_bucket(Bucket=bucket())
    r2().put_bucket_versioning(Bucket=bucket(),VersioningConfiguration={"Status":"Enabled"})
    (d,k),(a,ka),(b,kb)=setup()
    call("new","status")
    call("new","backups/view",403)
    call("new","backups/download",403,revision=1)
    call("new","backups/restore",403)
    call(k,"agent/poll")
    s=call("owner","sessions/claim",device=d)
    call(k,"agent/online",session=s,address="localhost")
    data=fixture()
    assert send(k,s,data,final=False)==1
    s["base"]=1
    call(k,"agent/saving",session=s)
    assert send(k,s,data)==2
    assert "key" not in call("alice","backups/view")["history"]["1"]
    url=call("alice","backups/download",revision=1)["url"]
    assert requests.get(url,timeout=5).content==data
    call("alice","admin/delete",403)
    call("alice","admin/view",403)
    call(ka,"agent/poll")
    s=call("alice","sessions/claim",device=a)
    call(ka,"agent/heartbeat",session=s,progress="Checking cached world files")
    call(ka,"agent/fail",session=s)
    st=call("alice","status")
    assert st["state"]=="Idle" and st["revision"]==2
    req=dict(revision=1,confirm="REVISION 1",sure=True,current=2,generation=st["generation"])
    for bad in [dict(current=1),dict(generation=0),dict(sure=False),dict(confirm="wrong")]:
        call("alice","backups/restore",409,**(req|bad))
    call("alice","backups/restore",**req)
    call("bob","backups/restore",409,**req)
    restore(ka)
    view=call("owner","admin/view")
    assert view["rollback"]==2 and view["history"]["3"]["source"]==1
    assert view["history"]["3"]["actor"]=="alice"
    assert all(any(e[0]=="alice" and e[1]==act and e[2]=="1" and e[4]>0 for e in view["backupEvents"])
               for act in ("backups/download","backups/restore","restore published"))
    call("owner","admin/delete",409,revision=2,sure=True,confirm="REVISION 2")
    call(ka,"agent/poll")
    req.update(current=3,generation=call("alice","status")["generation"])
    call("alice","backups/restore",**req)
    session=call(ka,"agent/poll")["session"]
    op=uid()
    call(ka,"agent/init",session=session,op=op,final=True,sha=hashlib.sha256(data).hexdigest(),bytes=len(data))
    call(ka,"agent/fail",session=session)
    with transaction() as (w,c,t):
        assert w["uploads"][op]["status"]=="failed"
        assert w["state"]=="Idle" and w["rev"]==3 and w["rollback"]==2
    call(kb,"agent/poll")
    s=call("bob","sessions/claim",device=b)
    call(kb,"agent/online",session=s,address="localhost")
    call(kb,"agent/fail",session=s)
    assert call("owner","status")["state"]=="Recovery required"
    print("PASS member access, audit, rollback, stale requests, startup and gameplay failure")


if __name__=="__main__":
    server=ThreadedMotoServer(ip_address="127.0.0.1",port=54983,verbose=False)
    server.start()
    try:
        with database():
            run()
    finally:
        server.stop()
