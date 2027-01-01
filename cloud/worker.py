"""On-demand checks. Hosts extract and verify their own uploads; only the API can publish."""

from .store import *
from botocore.exceptions import ClientError
import requests
from concurrent.futures import ThreadPoolExecutor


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
        storage_version=u.get("storage_version"),
        status="verified",
        source=None if u.get("manual") else u.get("source"),
        actor=s.get("actor", s["device"]),
    )
    prior = w["history"].get(str(u["source"] if restore else rev-1), {})
    w["history"][str(rev)]["packs"] = s.get("packList", prior.get("packs", []))
    if s["mode"] == "packs":
        clear_pack_parts(w,c)
    if "playerLinks" in w:
        source = w["history"].get(str(u.get("source")), {}) if restore else u
        w["history"][str(rev)]["roster"] = source.get("roster") or u.get("roster", {})
        w["history"][str(rev)]["xboxIndex"] = source.get("xboxIndex") or u.get("xboxIndex", {})
        w["history"][str(rev)]["legacyPlayer"] = source.get("legacyPlayer", restore)
        if s["mode"] == "packs":
            w["history"][str(rev)]["legacyPlayer"] = prior.get("legacyPlayer", False)
    if u.get("relay"):
        w["history"][str(rev)]["relay"] = u["relay"]
        if u.get("blocks"):
            w["history"][str(rev)]["blocks"] = u["blocks"]
    w["history"].get(str(rev - 1), {}).pop("blocks", None)
    previous = w["history"].get(str(rev - 1), {}).pop("relay", None)
    if previous:
        w.setdefault("relay_gc", {})[previous["op"]] = previous
    if restore and not u.get("manual"):
        w["rollback"] = rev-1
        audit(c,s["actor"],"restore published",u["source"],f"Published #{rev} · rollback #{rev-1}")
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
        result = r2().complete_multipart_upload(
            **args, UploadId=u["mp"], MultipartUpload={"Parts": u["parts"]}
        )
        # A capped account can accept writes but reject HEAD and GET. Keep the
        # immutable version pending until both read-back checks can run.
        if result.get("VersionId") and result.get("ETag"):
            u["storage_version"] = result["VersionId"]
            return result["ETag"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("NoSuchUpload", "404"):
            raise
    meta = r2().head_object(**args)
    if meta["ContentLength"] != u["bytes"]:
        raise ValueError("Length mismatch")
    if meta.get("VersionId"):
        u["storage_version"] = meta["VersionId"]
    elif b2_region():
        raise ValueError("B2 version ID missing")
    return meta["ETag"]


def remove_package(record):
    args = dict(Bucket=bucket(), Key=record["key"])
    version = record.get("storage_version")
    if b2_region() and not version:
        # The multipart operation may already have been aborted without creating an object.
        try:
            meta = r2().head_object(**args)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return
            raise
        if not record.get("mp") or meta.get("VersionId") != record["mp"]:
            raise ValueError("Unidentified B2 version; keeping file")
        version = meta["VersionId"]
    if version:
        args["VersionId"] = version
    r2().delete_object(**args)


def relay_checksum(u):
    """Read a bounded window in parallel, feeding SHA-256 in archive order."""
    url = read_url(u)
    count = len(u["relay"]["parts"])
    part = 16 * 1024**2
    def fetch(i):
        length = min(part, u["bytes"] - i * part)
        for attempt in range(2):
            try:
                with requests.get(url, params={"chunk": i},
                                  timeout=(5, 25), stream=True) as response:
                    response.raise_for_status()
                    data = bytearray()
                    for block in response.iter_content(1024**2):
                        data.extend(block)
                        if len(data) > length:
                            raise requests.RequestException("Oversized relay part")
                    if len(data) != length:
                        raise requests.RequestException("Incomplete relay part")
                    return data
            except requests.RequestException:
                if attempt:
                    raise
    h = hashlib.sha256()
    size = 0
    width = min(6, count)
    with ThreadPoolExecutor(max_workers=width) as pool:
        pending = [pool.submit(fetch, i) for i in range(width)]
        for i in range(count):
            data = pending.pop(0).result()
            if i + width < count:
                pending.append(pool.submit(fetch, i + width))
            h.update(data)
            size += len(data)
    return size, h.hexdigest()


def finish(u):
    if u.get("relay"):
        try:
            size, checksum = relay_checksum(u)
        except requests.RequestException:
            # Legacy relays and transient per-part errors can use the full stream.
            with requests.get(read_url(u), stream=True, timeout=60) as response:
                response.raise_for_status()
                h = hashlib.sha256()
                size = 0
                for chunk in response.iter_content(1024**2):
                    size += len(chunk)
                    h.update(chunk)
                checksum = h.hexdigest()
        return commit_verified(u, size, checksum)
    # Stream storage directly to a digest. No upload/download goes through the web API.
    obj = r2().get_object(Bucket=bucket(), Key=u["key"], IfMatch=u["etag"])
    h = hashlib.sha256()
    with obj["Body"] as stream:
        while chunk := stream.read(1024**2):
            h.update(chunk)
    return commit_verified(u, obj["ContentLength"], h.hexdigest())


def commit_verified(u, size, checksum):
    with transaction() as (w, c, t):
        job = w["uploads"][u["op"]]
        if job["status"] == "done":
            return dict(status="done", revision=job["revision"])
        if not fence(w, u, t) or job["status"] != "verifying":
            return dict(status="failed")
        if size != u["bytes"] or checksum != u["sha"]:
            job.update(status="failed")
            audit(c, u["device"], "package rejected", u["op"], "sha256 mismatch")
            if u["final"]:
                if w["session"]["mode"] == "restore":
                    cancel_restore(w,c,"Backup checksum mismatch. Master unchanged.")
                elif w["session"]["mode"] == "packs":
                    clear_pack_parts(w,c)
                    w.update(state="Idle",session=None,reason="Pack verification failed. Current world unchanged.")
                else:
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
        job.pop("blocks", None)
        job.pop("roster", None)
        job.pop("xboxIndex", None)
        return dict(status="done", revision=w["rev"])


def cleanup():
    with transaction() as (w, c, t):
        old = next(iter(w.get("relay_gc", {}).values()), None)
    if old:
        response = requests.delete(relay_url("DELETE", **old), timeout=40)
        if response.ok:
            with transaction() as (w, c, t):
                w["relay_gc"].pop(old["op"], None)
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
                remove_package(w["history"][n])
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
                remove_package(job)
                if job.get("mirror") or job.get("relay"):
                    w.setdefault("relay_gc", {})[op] = dict(op=op, parts=[])
                job["clean"] = True
                job.pop("parts", None)
            except Exception:
                audit(c, "worker", "cleanup", op, "retry")
