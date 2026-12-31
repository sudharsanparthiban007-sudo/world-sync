from .sync import *
from agent.client import Host, Journal
from agent import packs
import io, base64, uuid, json, threading


def archive(version=1, extra="textures/test.txt", kind="resources"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("manifest.json", json.dumps(dict(format_version=2,
            header=dict(uuid=str(uuid.UUID(int=1)), name="Test", version=[version,0,0]),
            modules=[dict(type=kind,uuid=str(uuid.UUID(int=2)),version=[1,0,0])])))
        z.writestr(extra, "texture")
    return out.getvalue()


def test(root):
    r2().create_bucket(Bucket=bucket())
    r2().put_bucket_versioning(Bucket=bucket(), VersioningConfiguration={"Status":"Enabled"})
    (d,k),(a,ka),_ = setup()
    call(k,"agent/poll",packSupport=True)
    s = call("owner","sessions/claim",device=d)
    call(k,"agent/online",session=s,address="localhost")
    buf = io.BytesIO()
    raw = b"\x0a\0\0\x01\x14\0texturePacksRequired\0\0"
    with zipfile.ZipFile(buf,"w") as z, zipfile.ZipFile(io.BytesIO(fixture())) as src:
        for n in src.namelist():
            z.writestr(n, struct.pack("<II",10,len(raw))+raw if n=="level.dat" else src.read(n))
    call(k,"agent/saving",session=s)
    assert send(k,s,buf.getvalue()) == 1
    host = Host(dict(data=root,native=True),k)
    host.j = Journal(":memory:")
    host.lost = threading.Event()
    def request(path,**kw):
        if path == "result":
            response = client.post("/api/agent/result",headers={"Authorization":"Bearer "+k},json=kw)
            if response.status_code == 422:
                return {"status":"sending"}
        return call(k,"agent/"+path,**kw)
    host.api = request
    def change(data=None,remove="",bad=False):
        call(k,"agent/poll",packSupport=True)
        st = call("owner","status")
        assert call("owner","admin/view")["packReady"]
        job = dict(batch=uuid.uuid4().hex,generation=st["generation"],revision=st["revision"])
        if data:
            args = dict(**job,part=0,data=base64.b64encode(data).decode())
            call("alice","admin/pack-part",403,**args)
            call("owner","admin/pack-part",**args)
        call("owner","admin/pack-apply",**job,parts=int(bool(data)),remove=remove,
             digest=hashlib.sha256(data).hexdigest() if data else "")
        host.session = call(k,"agent/poll",packSupport=True)["session"]
        try:
            packs.apply(host,host.session)
        except ValueError:
            if not bad:
                raise
            host.scoped("fail")
        now = call("owner","status")
        assert now["state"]=="Idle" and now["revision"]==st["revision"]+(not bad),now["state"]
        return call("owner","admin/view")["packs"]
    assert not change(archive(extra="../escape"),bad=True)
    assert not change(archive(kind="script"),bad=True)
    pack = change(archive())[0]
    assert change(archive(),bad=True)==[pack]
    assert change(archive(2))[0]["version"]==[2,0,0]
    call(ka,"agent/poll")
    session = call("alice","sessions/claim",device=a)
    grant = call(ka,"agent/download",session=session)
    world = host.readback(grant,root/"friend")
    with zipfile.ZipFile(world) as z:
        assert z.read("level.dat").endswith(b"\1\0")
        assert z.read("db/000001.log")==b"abc"
        assert json.loads(z.read("world_resource_packs.json"))[0]["pack_id"]==pack["id"]
        assert any(x.endswith("/textures/test.txt") for x in z.namelist())
    call(ka,"agent/online",session=session,address="localhost")
    call(ka,"agent/saving",session=session)
    send(ka,session,world.read_bytes())
    assert not change(remove=pack["id"])
    host.j.db.close()
    print("PASS upload, rejection, replacement, host switch, removal")


if __name__=="__main__":
    server=ThreadedMotoServer(ip_address="127.0.0.1",port=54983,verbose=False)
    server.start()
    try:
        with database(), tempfile.TemporaryDirectory() as tmp:
            test(Path(tmp))
    finally:
        server.stop()
