"""On-demand checks. Hosts extract and verify their own uploads; only the API can publish."""

from .store import *
from botocore.exceptions import ClientError


def publish(w, c, t, u, restore=False):
    s = w["session"]
    if not fence(w, u, t):
        return False
    rev = w["rev"] + 1
    w["history"][str(rev)] = dict(
        parent=rev - 1,
        time=t,
        version=u["version"],
        bytes=u["bytes"],
        sha=u["sha"],
        key=u["dest"],
        status="verified",
        source=None if u.get("manual") else u.get("source"),
        actor=s.get("actor", s["device"]),
    )
    w["rev"] = rev
    audit(
        c,
        s.get("actor", s["device"]),
        "backup" if u.get("manual") else "restore" if restore else "published",
        rev,
    )
    if not restore:
        w["uploads"][u["op"]].update(status="done", revision=rev, activity=t)
    if u["final"]:
        target = s.get("offer", {}).get("target")
        w.update(state="Idle", session=None, reason="")
        if target and valid(w, target):
            start(w, target, t)
    else:
        s["base"] = rev
    return True


def seal(u):
    # A completed multipart upload cannot be modified with any of its part grants.
    args = dict(Bucket=bucket(), Key=u["key"])
    try:
        r2().complete_multipart_upload(
            **args, UploadId=u["mp"], MultipartUpload={"Parts": u["parts"]}
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("NoSuchUpload", "404"):
            raise
    meta = r2().head_object(**args)
    if meta["ContentLength"] != u["bytes"]:
        raise ValueError("Length mismatch")
    return meta["ETag"]


def finish(u):
    # Stream storage directly to a digest. No upload/download goes through the web API.
    obj = r2().get_object(Bucket=bucket(), Key=u["key"], IfMatch=u["etag"])
    h = hashlib.sha256()
    with obj["Body"] as stream:
        while chunk := stream.read(1024**2):
            h.update(chunk)
    with transaction() as (w, c, t):
        job = w["uploads"][u["op"]]
        if job["status"] == "done":
            return dict(status="done", revision=job["revision"])
        if not fence(w, u, t) or job["status"] != "verifying":
            return dict(status="failed")
        if obj["ContentLength"] != u["bytes"] or h.hexdigest() != u["sha"]:
            job.update(status="failed")
            audit(c, u["device"], "package rejected", u["op"], "sha256 mismatch")
            if u["final"]:
                recover(w, "Integrity check failed. Master unchanged.")
            return dict(status="failed")
        restore = u["mode"] == "restore"
        if restore:
            u.update(
                source=w["session"]["source"], manual=w["session"].get("manual", False)
            )
        publish(w, c, t, u, restore)
        job.update(status="done", revision=w["rev"], activity=t, clean=True)
        job.pop("parts", None)
        return dict(status="done", revision=w["rev"])


def cleanup():
    with transaction() as (w, c, t):
        if w["state"] != "Idle":
            return
        keep = retained(w)
        stale = []
        for op, u in w["uploads"].items():
            if u.get("clean") or u["status"] == "done":
                continue
            if u["status"] not in ("done", "failed") and t - u["activity"] < 86400:
                return
            stale.append((op, u))
        for k, r in w["history"].items():
            if int(k) != w["rev"] and (
                r["status"] == "deleting"
                or int(k) not in keep
                and r["status"] == "verified"
            ):
                r["status"] = "deleting"
        pending = [
            (k, r["key"]) for k, r in w["history"].items() if r["status"] == "deleting"
        ]
    for n, key in pending[:1]:
        with transaction() as (w, c, t):
            if (
                w["state"] != "Idle"
                or w["rev"] == int(n)
                or w["history"][n]["status"] != "deleting"
            ):
                continue
            try:
                r2().delete_object(Bucket=bucket(), Key=key)
                w["history"][n]["status"] = "deleted"
                audit(c, "worker", "removed", n)
            except Exception:
                audit(c, "worker", "remove", n, "retry")
    for op, u in stale[:1]:
        with transaction() as (w, c, t):
            if w["state"] != "Idle" or fence(w, u, t):
                continue
            job = w["uploads"][op]
            try:
                if job["status"] != "done":
                    try:
                        r2().abort_multipart_upload(
                            Bucket=bucket(), Key=u["key"], UploadId=u["mp"]
                        )
                    except ClientError as e:
                        if e.response["Error"]["Code"] not in ("NoSuchUpload", "404"):
                            raise
                    if any(r["key"] == u["key"] for r in w["history"].values()):
                        continue
                    job["status"] = "abandoned"
                r2().delete_object(Bucket=bucket(), Key=u["key"])
                job["clean"] = True
                job.pop("parts", None)
            except Exception:
                audit(c, "worker", "cleanup", op, "retry")
