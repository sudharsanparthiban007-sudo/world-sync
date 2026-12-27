from .access import *
from cloud.worker import *
from moto.server import ThreadedMotoServer
import requests, logging, tempfile, zipfile, struct

logging.disable(logging.CRITICAL)


def fixture():
    path = Path(tempfile.mkdtemp()) / "test.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("level.dat", struct.pack("<IIB", 10, 1, 10))
        z.writestr("db/CURRENT", "MANIFEST-123\n")
        z.writestr("db/MANIFEST-123", b"x")
        z.writestr("db/000001.log", b"abc")
    return path.read_bytes()


def send(k, s, data, final=True, bad=False):
    op = uid()
    args = dict(session=s, op=op)
    init = dict(
        **args,
        sha="0" * 64 if bad else hashlib.sha256(data).hexdigest(),
        bytes=len(data),
        final=final,
    )
    batch = call(k, "agent/init", batch=True, **init)
    size = batch["size"]
    for i in range(0, len(data), size):
        n = i // size + 1
        url = batch["urls"][str(n)] if n > 1 else call(k, "agent/part", part=n, **args)["url"]
        requests.put(url, data=data[i : i + size], timeout=10).raise_for_status()
        resumed = call(k, "agent/init", batch=True, **init)
        assert n in resumed["parts"] and str(n) not in resumed["urls"]
    call(k, "agent/complete", **args)
    call(k, "agent/verify", sha=init["sha"], **args)
    result = call(k, "agent/result", op=op)
    assert result["status"] == ("failed" if bad else "done"), result
    if not bad:
        assert result == call(k, "agent/complete", **args)
    return result.get("revision")


def restore(k):
    s = call(k, "agent/poll")["session"]
    g = call(k, "agent/restore", session=s)
    data = requests.get(g["source"]["url"], timeout=10).content
    if hashlib.sha256(data).hexdigest() != g["source"]["sha"]:
        call(k, "agent/fail", session=s)
        return
    send(k, s, data)


def run():
    r2().create_bucket(Bucket=bucket())
    r2().put_bucket_versioning(
        Bucket=bucket(), VersioningConfiguration={"Status": "Enabled"}
    )
    (d, k), (a, ka), (b, kb) = setup()
    for key in (k, ka, kb):
        call(key, "agent/poll")
    s = call("owner", "sessions/claim", device=d)
    call(k, "agent/online", session=s, address="localhost")
    call("owner", "sessions/transfer", generation=1, target=a)
    call("alice", "sessions/respond", generation=1, accept=False)
    assert call("alice", "status")["state"] == "Online"
    call("owner", "sessions/transfer", generation=1, target=a)
    call("alice", "sessions/respond", generation=1, accept=True)
    data = fixture()
    import io

    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        with zipfile.ZipFile(io.BytesIO(data)) as src:
            for name in src.namelist():
                z.writestr(name, src.read(name))
        z.writestr("db/000002.ldb", bytes(17 * 1024**2))
    assert send(k, s, f.getvalue()) == 1
    call(k, "agent/heartbeat", 409, session=s)
    s = call(ka, "agent/poll")["session"]
    assert s["base"] == 1 and s["generation"] == 2
    call(ka, "agent/fail", session=s)
    call("owner", "sessions/claim", 409, device=d)
    call(
        "owner",
        "admin/recover",
        generation=2,
        revision=1,
        confirm="REVISION 1",
        sure=True,
        retry=False,
    )
    print(
        "PASS multipart resume, duplicate, decline, accepted transfer, delayed write, failed target"
    )
    call(ka, "agent/poll")
    s = call("alice", "sessions/claim", device=a)
    call(ka, "agent/online", session=s, address="localhost")
    for i in range(2, 14):
        if i == 13:
            call(ka, "agent/saving", session=s)
        assert send(ka, s, data, final=i == 13) == i
        s["base"] = i
    cleanup()
    with transaction() as (w, c, t):
        assert (
            len([r for r in w["history"].values() if r["status"] == "verified"]) == 11
        )
    assert r2().list_objects_v2(Bucket=bucket())["KeyCount"] == 11
    versions = r2().list_object_versions(Bucket=bucket())
    assert len(versions["Versions"]) == 11 and not versions.get("DeleteMarkers")
    print("PASS exact version removal without retained hidden objects")
    call("owner", "admin/delete", 409, revision=13, confirm="REVISION 13", sure=True)
    call(k, "agent/poll")
    call("owner", "admin/restore", revision=5, confirm="REVISION 5", sure=True)
    restore(k)
    assert call("owner", "status")["revision"] == 14
    with transaction() as (w, c, t):
        w["history"]["6"]["sha"] = "0" * 64
    call(k, "agent/poll")
    call("owner", "admin/restore", revision=6, confirm="REVISION 6", sure=True)
    restore(k)
    assert call("owner", "status")["revision"] == 14
    print(
        "PASS 13 revisions, 11 objects, current protected, restore and failed restore"
    )
    call(ka, "agent/poll")
    s = call("alice", "sessions/claim", device=a)
    call(ka, "agent/saving", session=s)
    send(ka, s, data, bad=True)
    assert call("owner", "status")["state"] == "Recovery required"
    with transaction() as (w, c, t):
        w["session"]["until"] = t - 1
        w["state"] = "Starting"
    call(ka, "agent/heartbeat", 409, session=s)
    assert call("owner", "status")["state"] == "Recovery required"
    print("PASS checksum rejection, expiry")
    current = call("owner", "status")
    call(
        "owner",
        "admin/recover",
        generation=current["generation"],
        revision=14,
        confirm="REVISION 14",
        sure=True,
        retry=False,
    )
    call(k, "agent/poll")
    call("owner", "admin/snapshot", generation=call("owner", "status")["generation"])
    restore(k)
    assert call("owner", "status")["revision"] == 15
    print("PASS idle manual backup")


if __name__ == "__main__":
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=54983, verbose=False)
    server.start()
    try:
        with database():
            run()
    finally:
        server.stop()
