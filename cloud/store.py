import os, time, json, secrets, hashlib, uuid
from contextlib import contextmanager
import psycopg
from psycopg.types.json import Jsonb
import boto3, re
from botocore.config import Config
from functools import lru_cache


def uid():
    return uuid.uuid4().hex


def secret():
    return secrets.token_urlsafe(32)


def digest(x):
    return hashlib.sha256(x.encode()).hexdigest()


def bucket():
    return os.environ["R2_BUCKET"]


def b2_region():
    m = re.fullmatch(
        r"https://s3\.([a-z0-9-]+)\.backblazeb2\.com/?", os.getenv("R2_ENDPOINT", "")
    )
    return m.group(1) if m else None


@lru_cache
def r2():
    return boto3.client(
        "s3",
        region_name=b2_region() or os.getenv("R2_REGION", "auto"),
        endpoint_url=os.environ["R2_ENDPOINT"],
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=4,
            read_timeout=12,
            retries={"max_attempts": 1},
            request_checksum_calculation="when_required",
        ),
    )


def sign(key, **kwargs):
    return r2().generate_presigned_url(
        "upload_part" if kwargs else "get_object",
        Params=dict(Bucket=bucket(), Key=key, **kwargs),
        ExpiresIn=300,
    )


def audit(c, user, action, target="", result="ok"):
    c.execute(
        "insert into worldsync.audit_events(actor,action,target,result) values(%s,%s,%s,%s)",
        (user, action, str(target), result),
    )


@contextmanager
def transaction():
    with psycopg.connect(
        os.environ["DATABASE_URL"], prepare_threshold=None, connect_timeout=6
    ) as db:
        c = db.cursor()
        c.execute("set local lock_timeout='8s'")
        w = c.execute(
            "select data from worldsync.worlds where id=1 for update"
        ).fetchone()[0]
        now = int(
            c.execute("select extract(epoch from clock_timestamp())").fetchone()[0]
        )
        before = json.dumps(w)
        expire(w, c, now)
        yield w, c, now
        if before != json.dumps(w):
            c.execute("update worldsync.worlds set data=%s where id=1", (Jsonb(w),))


def recover(w, reason):
    w.update(state="Recovery required", reason=reason)
    w["session"].pop("offer", None)


def clear_pack_parts(w,c):
    if w.pop("packBatch",None):
        c.execute("delete from worldsync.pack_parts")


def cancel_restore(w, c, message, action="Restore validation failed"):
    s = w["session"]
    for job in w["uploads"].values():
        if job["id"] == s["id"] and job["status"] in ("sending","queued","verifying"):
            job["status"] = "failed"
    audit(c, s["actor"], action, s["source"], message)
    w.update(state="Idle", session=None, reason=message)


def expire(w, c, t):
    if w.get("packBatch",{}).get("until", t+1) <= t and not w["session"]:
        clear_pack_parts(w,c)
    s = w["session"]
    if not s:
        return
    if s.get("offer", {}).get("until", t + 1) <= t and w["state"] == "Transferring":
        s.pop("offer")
        w["state"] = "Online"
        audit(c, "clock", "transfer expired")
    if w["state"] != "Recovery required" and s["until"] <= t:
        if s["mode"] == "restore":
            cancel_restore(w,c,"Verification timed out. Current world unchanged.","Restore expired")
            return
        if s["mode"] == "packs":
            clear_pack_parts(w,c)
            w.update(state="Idle",session=None,reason="Pack change timed out. Current world unchanged.")
            return
        recover(w, "Lease expired. Unsynced progress may remain on the previous PC.")
        audit(c, "clock", "expired", s["id"])


def valid(w, d):
    device = w["devices"].get(d, {})
    return (
        device.get("status") == "approved"
        and w["members"].get(device.get("owner"), {}).get("status") == "approved"
    )


def start(w, d, t, mode="play"):
    w["generation"] += 1
    w.update(
        state="Starting",
        reason="",
        session=dict(
            id=uid(),
            device=d,
            generation=w["generation"],
            base=w["rev"],
            until=t + 90,
            mode=mode,
            players=None,
            progress="Preparing session",
        ),
    )
    return w["session"]


def fence(w, s, t):
    live = w["session"]
    return (
        live
        and w["state"] != "Recovery required"
        and live["until"] > t
        and all(live[k] == s.get(k) for k in ["device", "id", "generation", "base"])
        and w["rev"] == s["base"]
        and (live["device"] == "worker" or valid(w, live["device"]))
    )


def command(w, action, value=None):
    s = w["session"]
    w["commands"][uid()] = dict(
        session=s["id"],
        device=s["device"],
        action=action,
        value=value,
        status="pending",
    )


def confirm(data, rev):
    return (
        data.get("revision") == rev
        and data.get("confirm") == f"REVISION {rev}"
        and data.get("sure") is True
    )


def retained(w):
    recent = sorted(
        (int(k) for k, r in w["history"].items() if r["status"] == "verified"),
        reverse=True,
    )[:11]
    return set(recent) | {w.get("rollback", -1)} | {int(k) for k, r in w["history"].items()
                          if r.get("pin") and r["status"] == "verified"}

# Only short-lived, operation-specific grants leave the application server.
RELAY = "https://worldsync-relay.worldsync-vzndrgho.workers.dev"
RELAY_LIMIT = 450_000_000


def relay_url(method, op, **params):
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    def enc(value):
        return base64.urlsafe_b64encode(value).decode().rstrip("=")

    body = json.dumps(dict(method=method, op=op, exp=int(time.time()) + 600,
                           **params), separators=(",", ":")).encode()
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(os.environ["RELAY_SIGNING_KEY"]))
    return RELAY + "/" + enc(body) + "." + enc(key.sign(body))


def read_url(record):
    relay = record.get("relay")
    if relay:
        return relay_url("GET", **relay, size=record["bytes"])
    return sign(record["key"])
