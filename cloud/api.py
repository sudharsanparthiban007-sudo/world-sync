from .store import *
from .worker import finish, seal, cleanup
from fastapi import BackgroundTasks
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, ConfigDict
from typing import Literal
import re, requests, base64
from pathlib import Path

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
contract = json.loads(
    (Path(__file__).resolve().parents[1] / "web/contract.v2.json").read_text()
)


def validate(path, p):
    spec = contract["routes"].get("/api/" + path)
    need(spec, 422, "Unknown action")
    types = {"boolean": bool, "integer": int, "object": dict, "string": str}
    for k, rule in spec["body"]["properties"].items():
        need(type(p.get(k)) is types[rule["type"]], 422, "Invalid " + k)
        if "pattern" in rule:
            need(re.fullmatch(rule["pattern"], p[k]), 422, "Invalid " + k)
        if "required" in rule:
            need(all(q in p[k] for q in rule["required"]), 422, "Invalid " + k)


class Failure(Exception):
    pass


def need(ok, status=403, message="Access denied"):
    if not ok:
        raise Failure(status, message)


def conflict(ok, message="Refresh status and retry"):
    need(ok, 409, message)


def verify(token):
    try:
        r = requests.get(
            os.environ["SUPABASE_URL"] + "/auth/v1/user",
            headers={
                "apikey": os.environ["SUPABASE_PUBLISHABLE_KEY"],
                "Authorization": "Bearer " + token,
            },
            timeout=6,
        )
        need(r.ok, 401, "Sign in again")
        return str(uuid.UUID(r.json()["id"]))
    except (KeyError, ValueError):
        raise Failure(401, "Invalid identity")


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(pattern=r"^\d+\.\d+\.\d+\.\d+$")
    difficulty: Literal["peaceful", "easy", "normal", "hard"]
    port: int = Field(ge=1024, le=65534)
    maxPlayers: int = Field(ge=1, le=10)
    viewDistance: int = Field(ge=5, le=32)
    allow: list[str]
    bans: list[str]
    rules: dict[str, bool]


def tag(x):
    return isinstance(x, str) and re.fullmatch(r"[\w #.-]{1,32}", x)


def owned(w, user, d):
    return valid(w, d) and w["devices"][d]["owner"] == user


def available(w, d, t):
    return valid(w, d) and w["devices"][d]["seen"] > t - 45


def rate(w, key, t):
    w["rates"] = {k: v for k, v in w["rates"].items() if v[0] > t}
    r = w["rates"].setdefault(key, [t + 600, 0])
    need(r[1] < 8, 429, "Too many attempts")
    r[1] += 1


def session_view(s):
    return {k: s[k] for k in ("id", "generation", "base", "device", "mode")}


def player_issue(w, did):
    if "playerLinks" not in w:
        return ""
    pc = w["devices"][did]
    if w.get("autoXbox"):
        if pc.get("playerProtocol") != 2:
            return "Install WorldSync 2.3.1 or newer on this PC for automatic Xbox linking."
        if not pc.get("profileHash"):
            return "Sign in to Minecraft for Windows and close the game once to refresh your Xbox profile."
        match = w["history"][str(w["rev"])].get("xboxIndex", {}).get(pc["profileHash"])
        if not match:
            return "No matching Xbox guest record. Join as a guest first and wait for the host to save and sync."
        if w["playerLinks"].get(pc["owner"]) != match:
            return "Xbox inventory conflict. Check the selected Minecraft profile and account links."
    elif pc.get("playerProtocol") not in (1, 2):
        return "Install WorldSync 2.3.0 on this PC to protect player inventories."
    roster = w["history"][str(w["rev"])].get("roster", {})
    if w["playerLinks"].get(pc["owner"]) not in roster:
        return "An admin must link this host to their Bedrock guest record in Members."
    return ""


def access(w, c, t, path, p, identity, device, ip):
    m = w["members"]
    devices = w["devices"]
    hist = w["history"]
    s = w["session"]
    state = w["state"]
    rev = w["rev"]
    d = p.get("device", "")
    target = p.get("target", "")
    if path == "devices/redeem":
        validate(path, p)
        rate(w, ip, t)
        code = w["codes"].pop(digest(p["code"].strip()), {})
        identity = code.get("owner")
        need(code.get("until", 0) > t and m[identity]["status"] == "approved")
        key = secret()
        did = uid()
        need(tag(p["name"]), 422, "Invalid PC name")
        devices[did] = dict(
            name=p["name"], owner=identity, status="approved", key=digest(key), seen=0
        )
        audit(c, identity, "pair", did)
        return dict(token="ws." + did + "." + key)
    if device:
        did, key = device
        need(valid(w, did) and secrets.compare_digest(devices[did]["key"], digest(key)))
        identity = devices[did]["owner"]
        need(path.startswith("agent/"))
        devices[did]["seen"] = t
    else:
        need(identity, 401, "Sign in")
        need(not path.startswith("agent/"))
    admin = identity == os.getenv("ADMIN_USER_ID")
    if identity not in m:
        need(path == "status")
        m[identity] = dict(
            status="approved" if admin else "pending",
            name="Admin" if admin else "Member " + identity[:6],
            role="admin" if admin else "member",
        )
        audit(c, identity, "registered")
    me = m[identity]
    if admin and me["role"] == "member" and me["status"] == "pending":
        me.update(role="admin", status="approved", name="Admin")
        audit(c, identity, "owner activated")
    if me["status"] != "approved":
        need(path == "status")
        return dict(access=me["status"], id=identity)
    if path.startswith("admin/"):
        need(admin and not device)
    validate(path, p)

    def admin_worker():
        target = next(
            (k for k in devices if owned(w, identity, k) and available(w, k, t)), None
        )
        conflict(target, "Open your paired admin PC to verify the archive.")
        return target

    if path.startswith("backups/"):
        need(not device)
        if path == "backups/view":
            return dict(history={
                n: {key: r[key] for key in ("time","bytes","status","sha","pin","source") if key in r}
                for n,r in hist.items() if r["status"] == "verified"
            }, rollback=w.get("rollback"))
        n = p["revision"]
        r = hist.get(str(n), {})
        conflict(r.get("status") == "verified", "Backup unavailable")
        if path == "backups/download":
            audit(c, identity, path, n, "Link issued")
            return dict(url=read_url(r))
        need(path == "backups/restore")
        conflict(state == "Idle" and not s and rev and n != rev and confirm(p,n)
                 and p["generation"] == w["generation"] and p["current"] == rev
                 and hist[str(rev)]["status"] == "verified"
                 and not any(u["status"] in ("sending","queued","verifying") for u in w["uploads"].values()),
                 "World changed or busy. Refresh and confirm again.")
        target = next((k for k in devices if owned(w,identity,k) and available(w,k,t)), None)
        conflict(target, "Open your paired WorldSync launcher to verify both saves.")
        start(w,target,t,"restore").update(source=n, actor=identity, until=t+1800,
                                           progress="Validating restore")
        w.update(state="Syncing",reason="")
        audit(c,identity,path,n,"Requested from #" + str(rev))
        return {}
    if path == "status":
        def display(owner, pc=None):
            name = m[owner]["name"]
            if name not in ("Admin", "Member " + owner[:6]):
                return name
            if pc is None:
                pc = next((v for k, v in devices.items() if owned(w, owner, k)), None)
            return pc["name"] if pc else ""

        host = devices.get(s["device"]) if s else None
        return dict(
            generation=w["generation"],
            access="approved",
            id=identity,
            admin=admin,
            name=w["name"],
            state=state,
            revision=rev,
            synced=hist.get(str(rev), {}).get("time"),
            reason=w.get("reason", ""),
            profileName=display(identity),
            host=display(host["owner"], host) if host else None,
            mine=bool(host and host["owner"] == identity),
            address=s.get("address")
            if s and state in ["Online", "Transferring"]
            else None,
            port=w["settings"]["port"],
            players=s.get("players") if s else None,
            progress=s.get("progress") if s else None,
            offer=s.get("offer") if s else None,
            active=s["device"] if s else None,
            devices=[
                dict(
                    id=k,
                    name=v["name"],
                    player=display(v["owner"], v),
                    mine=v["owner"] == identity,
                    online=available(w, k, t),
                    playerIssue=player_issue(w, k),
                )
                for k, v in devices.items()
                if valid(w, k)
            ],
        )
    if path == "profile":
        p["name"] = p["name"].strip() if isinstance(p["name"], str) else ""
        need(tag(p["name"]), 422, "Invalid name")
        need(admin or p["name"].casefold() != "admin", 422, "Reserved name")
        me["name"] = p["name"]
        return {}
    if path == "devices/pair":
        rate(w, identity, t)
        code = secrets.token_hex(6).upper()
        w["codes"] = {
            k: v
            for k, v in w["codes"].items()
            if v["until"] > t and v["owner"] != identity
        }
        w["codes"][digest(code)] = dict(owner=identity, until=t + 300)
        return dict(code=code)
    if path == "sessions/claim":
        conflict(
            storage_ready(), "Owner needs to connect private R2 storage before hosting."
        )
        need(owned(w, identity, d))
        conflict(state == "Idle" and available(w, d, t), "World busy or PC offline")
        need(rev or admin, 403, "Admin must create the first world")
        conflict(not player_issue(w, d), player_issue(w, d))
        audit(c, identity, "claim", d)
        return session_view(start(w, d, t))
    if path.startswith("sessions/"):
        conflict(s and p["generation"] == w["generation"])
        if path == "sessions/respond":
            conflict(state == "Transferring")
            need(owned(w, identity, s["offer"]["target"]))
            if p["accept"] is True:
                conflict(available(w, s["offer"]["target"], t))
                w["state"] = "Saving"
                command(w, "stop")
            else:
                s.pop("offer")
                w["state"] = "Online"
        else:
            need(owned(w, identity, s["device"]))
            conflict(state in ("Online", "Transferring"))
            if path == "sessions/stop":
                s.pop("offer", None)
                w["state"] = "Saving"
                command(w, "stop")
            elif path == "sessions/transfer":
                conflict(
                    state == "Online"
                    and target != s["device"]
                    and available(w, target, t)
                )
                conflict(not player_issue(w, target), player_issue(w, target))
                s["offer"] = dict(target=target, until=t + 120)
                w["state"] = "Transferring"
            else:
                raise Failure(422, "Unknown action")
        audit(c, identity, path, target)
        return {}
    if path.startswith("admin/"):
        need(admin and not device)
        if path == "admin/view":
            return dict(
                members=m,
                rollback=w.get("rollback"),
                backupEvents=c.execute("""
                    select actor,action,target,result,extract(epoch from time)::bigint
                    from worldsync.audit_events
                    where action in ('admin/download','backups/download','backups/restore',
                        'admin/restore','restore published','Restore validation failed',
                        'Restore expired','admin/recover','admin/delete','Pre-play session released')
                    order by seq desc limit 200
                """).fetchall(),
                packs=hist.get(str(rev), {}).get("packs", []),
                packReady=any(owned(w,identity,k) and available(w,k,t) and pc.get("packs") for k,pc in devices.items()),
                playerLinks=w.get("playerLinks"),
                roster=hist.get(str(rev), {}).get("roster", {}),
                devices={
                    k: {a: b for a, b in v.items() if a not in ("key", "profileHash")}
                    for k, v in devices.items()
                },
                settings=w["settings"],
                history={k: {a:b for a,b in v.items() if a != "xboxIndex"} for k,v in hist.items()},
                commands=w["commands"],
                generation=w["generation"],
                recovery=s,
                uploads=[
                    dict(
                        status=u["status"],
                        bytes=u["bytes"],
                        device=u["device"],
                        base=u["base"],
                    )
                    for u in w["uploads"].values()
                    if u["status"] != "done"
                ],
                events=c.execute(
                    "select actor,action,target,result,time::text from worldsync.audit_events order by seq desc limit 100"
                ).fetchall(),
            )
        if path in ("admin/pack-part", "admin/pack-apply"):
            conflict(state == "Idle" and rev and p["revision"] == rev, "World changed or busy. Refresh and retry.")
            target = next((k for k, pc in devices.items() if owned(w,identity,k)
                           and available(w,k,t) and pc.get("packs")), None)
            conflict(target, "Open your updated WorldSync admin launcher.")
            batch = p["batch"]
            need(re.fullmatch("[0-9a-f]{32}", batch),422,"Invalid upload")
            if path == "admin/pack-part":
                part = p["part"]
                payload = base64.b64decode(p["data"],validate=True)
                need(0 <= part < 16 and 0 < len(payload) <= 2097152,422,"Invalid pack part")
                if part == 0:
                    c.execute("delete from worldsync.pack_parts")
                    w["packBatch"] = dict(id=batch, until=t+1800)
                conflict(w.get("packBatch",{}).get("id")==batch, "Upload expired. Please retry.")
                c.execute("insert into worldsync.pack_parts values(%s,%s,%s)", (batch,part,payload))
                return {}
            current = hist[str(rev)].get("packs", [])
            if p["remove"]:
                need(any(x["id"] == p["remove"] for x in current) and p["parts"]==0)
            else:
                need(1 <= p["parts"] <= 16 and re.fullmatch("[a-f0-9]{64}", p["digest"]))
                conflict(w.get("packBatch",{}).get("id")==batch and
                         c.execute("select count(*) from worldsync.pack_parts where batch=%s and part<%s",
                                   (batch,p["parts"])).fetchone()[0]==p["parts"], "Incomplete upload")
            start(w,target,t,"packs").update(actor=identity, batch=batch, remove=p["remove"],
                parts=p["parts"], digest=p["digest"], progress="Preparing resource packs")
            w.update(state="Syncing",reason="")
            audit(c,identity,"resource pack change",rev)
            return {}
        if path == "admin/player":
            conflict(state == "Idle" and p["revision"] == rev and "playerLinks" in w)
            need(target in m and m[target]["status"] == "approved")
            links = w["playerLinks"]
            key = p["player"]
            if key:
                need(key in hist[str(rev)].get("roster", {}))
                conflict(not any(v == key and k != target for k, v in links.items()),
                         "That inventory is already linked.")
                links[target] = key
            else:
                links.pop(target, None)
            audit(c, identity, "player link", target)
            return {}
        if path in ("admin/member", "admin/device"):
            obj = (m if path.endswith("member") else devices)[target]
            need(
                target != identity
                and obj["status"] != "revoked"
                and p["status"] in ("approved", "suspended", "revoked")
            )
            if p["status"] == "revoked":
                need(p["sure"] is True)
            obj["status"] = p["status"]
            audit(c, identity, "access " + p["status"], target)
            if target in m and obj["status"] != "approved":
                w["codes"] = {
                    k: v for k, v in w["codes"].items() if v["owner"] != target
                }
                for pc in devices.values():
                    if pc["owner"] == target:
                        pc["status"] = (
                            "revoked" if obj["status"] == "revoked" else "suspended"
                        )
            if s and s["device"] != "worker" and not valid(w, s["device"]):
                if s["mode"] == "restore":
                    cancel_restore(w,c,"Host access withdrawn. Current world unchanged.")
                else:
                    recover(w, "Host access withdrawn")
        elif path == "admin/settings":
            policy = Policy.model_validate(p["settings"]).model_dump()
            need(
                all(tag(n) for n in policy["allow"] + policy["bans"])
                and all(re.fullmatch("[A-Za-z]{1,50}", k) for k in policy["rules"])
                and policy["port"] not in (8764, 8765),
                422,
                "Invalid settings",
            )
            conflict(
                state == "Idle"
                or (
                    state == "Online"
                    and all(
                        policy[k] == w["settings"][k]
                        for k in ["version", "port", "maxPlayers", "viewDistance"]
                    )
                )
            )
            conflict(
                not rev or policy["version"] == hist[str(rev)]["version"],
                "BDS build must match master",
            )
            w["settings"] = policy
            if s:
                command(w, "configure", policy)
        elif path == "admin/snapshot" and state == "Idle":
            conflict(rev > 0 and p["generation"] == w["generation"])
            start(w, admin_worker(), t, "restore").update(
                source=rev,
                actor=identity,
                until=t + 1800,
                progress="Verifying backup",
                manual=True,
            )
            w["state"] = "Syncing"
        elif path in ["admin/stop", "admin/snapshot", "admin/console"]:
            conflict(state == "Online" and p["generation"] == w["generation"])
            if path == "admin/stop":
                need(p["sure"] is True)
                w["state"] = "Saving"
                command(w, "stop")
            elif path == "admin/snapshot":
                command(w, "snapshot")
            else:
                line = p["line"]
                need(
                    re.fullmatch(
                        r"(list|say|kick|time|weather|gamerule|difficulty|tp|give|effect|testforblock|help)( [^\r\n\x00]{1,240})?",
                        line,
                    ),
                    422,
                    "Unsupported BDS command",
                )
                command(w, "console", line)
        elif path == "admin/recover":
            conflict(
                state == "Recovery required"
                and p["generation"] == w["generation"]
                and confirm(p, rev)
            )
            target = str(rev)
            previous_device = s["device"]
            w["generation"] += 1
            w.update(state="Idle", session=None, reason="")
            if p["retry"]:
                conflict(available(w, previous_device, t))
                start(w, previous_device, t, "recover")["previous"] = s.get("previous", s["id"])
        elif path in ["admin/download", "admin/delete", "admin/restore"]:
            n = p["revision"]
            target = str(n)
            r = hist[target]
            conflict(r["status"] == "verified")
            if path == "admin/download":
                audit(c, identity, path, target)
                return dict(url=read_url(r))
            conflict(
                state == "Idle"
                and n != rev
                and confirm(p, n)
                and not any(
                    u["status"] in ("sending", "queued", "verifying")
                    for u in w["uploads"].values()
                )
            )
            if path == "admin/delete":
                conflict(not r.get("pin") and n != w.get("rollback"), "Protected backup cannot be removed.")
                r["status"] = "deleting"
            else:
                start(w, admin_worker(), t, "restore").update(
                    source=n,
                    actor=identity,
                    until=t + 1800,
                    progress="Validating restore",
                )
                w["state"] = "Syncing"
        else:
            raise Failure(422, "Unknown action")
        audit(c, identity, path, target)
        return {}
    need(device)
    if path == "agent/check-current":
        need(admin)
        conflict(state == "Idle" and rev and hist[str(rev)].get("relay"))
        rate(w, identity, t)
        record = hist[str(rev)]

        def check_current():
            from .worker import relay_checksum
            start_time = time.monotonic()
            length, checksum = relay_checksum(record)
            return dict(revision=rev, seconds=round(time.monotonic()-start_time, 2),
                        verified=length == record["bytes"] and checksum == record["sha"])

        return check_current
    if path == "agent/poll":
        pc = devices[did]
        pc["packs"] = p.get("packSupport") is True
        pc["playerProtocol"] = p.get("playerProtocol") if p.get("playerProtocol") in (1, 2) else 0
        if w.get("autoXbox"):
            fingerprint = p.get("profileHash")
            pc["profileHash"] = fingerprint if isinstance(fingerprint, str) and re.fullmatch("[a-f0-9]{64}", fingerprint) else ""
            match = hist[str(rev)].get("xboxIndex", {}).get(pc["profileHash"])
            links = w["playerLinks"]
            if (pc["playerProtocol"] == 2 and match and identity not in links
                    and match not in links.values() and match in hist[str(rev)].get("roster", {})
                    and (not s or s["device"] != did)):
                links[identity] = match
                audit(c, identity, "Xbox profile linked", did)
        if not s or s["device"] != did or state == "Recovery required":
            return dict(session=None, state=state, port=w["settings"]["port"])
        return dict(
            port=w["settings"]["port"],
            session=session_view(s),
            settings=w["settings"],
            previous=s.get("previous"),
            state=state,
        )
    if path == "agent/result":
        u = w["uploads"].get(p["op"])
        need(u, 422, "Unknown operation")
        need(u["device"] == did)
        return dict(status=u["status"], revision=u.get("revision"))
    conflict(p["session"]["device"] == did and fence(w, p["session"], t), "Stale lease")
    if s["mode"] == "packs":
        need(admin and identity == s["actor"] and path in (
            "agent/pack","agent/heartbeat","agent/fail","agent/init","agent/part","agent/complete","agent/verify"))
        r = hist[str(rev)]
        if path == "agent/pack":
            if "part" in p:
                need(type(p["part"]) is int and 0 <= p["part"] < s["parts"])
                data = c.execute("select payload from worldsync.pack_parts where batch=%s and part=%s",
                                 (s["batch"],p["part"])).fetchone()[0]
                return dict(data=base64.b64encode(data).decode())
            return dict(world=dict(sha=r["sha"],bytes=r["bytes"],url=read_url(r)),
                        packs=r.get("packs",[]),remove=s["remove"],digest=s["digest"],parts=s["parts"])
        if path == "agent/fail":
            clear_pack_parts(w,c)
            w.update(state="Idle",session=None,reason="Pack unchanged. " + (str(p.get("reason") or "Check the pack archive and retry.")[:140]))
            return {}
        if path == "agent/init":
            need(p["final"] is True and isinstance(p.get("packList"),list))
            p.update(roster=r.get("roster",{}),xboxIndex=r.get("xboxIndex",{}))
            s["packList"]=p["packList"]
    if s["mode"] == "restore":
        need(identity == s["actor"] and (admin or not s.get("manual")))
        need(
            path
            in (
                "agent/restore",
                "agent/heartbeat",
                "agent/fail",
                "agent/init",
                "agent/part",
                "agent/complete",
                "agent/verify",
            )
        )
        if path == "agent/restore":

            def grant(n):
                r = hist[str(n)]
                return dict(sha=r["sha"], bytes=r["bytes"], url=read_url(r))

            return dict(before=grant(rev), source=grant(s["source"]))
        if path == "agent/init":
            r = hist[str(s["source"])]
            need(
                p["sha"] == r["sha"]
                and p["bytes"] == r["bytes"]
                and p["final"] is True,
                422,
                "Restore source mismatch",
            )
        if path == "agent/fail":
            cancel_restore(w,c,"Backup validation failed. Master unchanged.")
            return {}
    if path == "agent/heartbeat":
        s["until"] = t + 90
        if "players" in p and isinstance(p["players"], int):
            s["players"] = p["players"]
        s["progress"] = str(p.get("progress", ""))[:100]
        return dict(
            commands={
                k: v
                for k, v in w["commands"].items()
                if v["session"] == s["id"] and v["status"] == "pending"
            },
            state=state,
        )
    if path == "agent/ack":
        cmd = w["commands"][p["command"]]
        need(cmd["session"] == s["id"])
        cmd.update(
            status="done" if p["ok"] else "failed",
            output=str(p.get("output", ""))[:1600],
        )
    elif path == "agent/download":
        conflict(state == "Starting" and rev and s["mode"] == "play")
        r = hist[str(rev)]
        if "playerLinks" in w:
            conflict(p.get("playerProtocol") in (1, 2) and not player_issue(w, did))
            if w.get("autoXbox"):
                conflict(p.get("playerProtocol") == 2 and p.get("profileHash") == devices[did].get("profileHash"))
        return dict(
            playerKey=w.get("playerLinks", {}).get(identity),
            legacyPlayer=r.get("legacyPlayer", False),
            url=read_url(r), sha=r["sha"], bytes=r["bytes"], version=r["version"],
            blocks=r.get("blocks", []) if r.get("relay") else [],
        )
    elif path == "agent/online":
        conflict(state == "Starting" and s["mode"] == "play")
        need(
            re.fullmatch(r"[A-Za-z0-9.:-]{1,200}", p["address"]), 422, "Invalid address"
        )
        s.update(address=p["address"], progress="")
        w["state"] = "Online"
    elif path == "agent/fail":
        if (state == "Starting" and s["mode"] == "play" and not s.get("address")
                and s.get("progress") == "Checking cached world files"
                and hist.get(str(rev),{}).get("status") == "verified"
                and not any(u["id"] == s["id"] for u in w["uploads"].values())):
            audit(c,identity,"Pre-play session released",rev,s["id"])
            w.update(state="Idle",session=None,reason="Cache check failed before play. Retry or use another PC.")
            return {}
        recover(
            w, "Agent stopped unexpectedly. Check the local journal before recovery."
        )
    elif path == "agent/warn":
        audit(c, did, "Live snapshot unavailable. Deferred until stop.")
    elif path == "agent/saving":
        conflict(state in ("Saving", "Online", "Transferring", "Starting"))
        if state != "Saving":
            s.pop("offer", None)
        w["state"] = "Saving"
    else:
        return upload(w, c, t, path, p, s)
    return {}


PART = 16 * 1024**2


def validate_blocks(blocks, total):
    need(type(blocks) is list and len(blocks) <= 580, 422, "Invalid block count")
    end = 0
    for entry in blocks:
        need(type(entry) is list and len(entry) == 3, 422, "Invalid block")
        start, length, digest = entry
        need(type(start) is int and type(length) is int and start >= end
             and 0 < length <= PART and start + length <= total
             and type(digest) is str and re.fullmatch("[a-f0-9]{64}", digest),
             422, "Invalid block bounds or hash")
        end = start + length
    return blocks


def upload(w, c, t, path, p, s):
    op = p["op"]
    need(re.fullmatch("[0-9a-f]{32}", op), 422, "Invalid operation")
    jobs = w["uploads"]
    u = jobs.get(op)
    if path == "agent/init" and not u:
        final = p["final"] is True
        conflict(
            w["state"]
            in (
                ["Syncing"]
                if s["mode"] in ("restore","packs")
                else ["Saving"]
                if final
                else ["Online", "Transferring"]
            )
        )
        conflict(
            not any(
                x["id"] == s["id"] and x["status"] in ["sending", "queued", "verifying"]
                for x in jobs.values()
            )
        )
        need(
            re.fullmatch("[a-f0-9]{64}", p["sha"]) and 0 < p["bytes"] <= 32 * 1024**3,
            422,
            "Invalid manifest",
        )
        blocks = validate_blocks(p.get("blocks", []), p["bytes"])
        roster = {}
        if "playerLinks" in w:
            roster = p.get("roster")
            need(isinstance(roster, dict) and all(
                re.fullmatch(r"player_server_[0-9a-f-]{36}", k)
                and type(v) is str and len(v) <= 140 for k, v in roster.items()
            ), 422, "Invalid player list")
            conflict(s["mode"] in ("restore","packs") or w["playerLinks"].get(w["devices"][s["device"]]["owner"]) in roster,
                     "Host inventory missing")
        index = p.get("xboxIndex", {}) if "playerLinks" in w else {}
        need(isinstance(index, dict) and all(re.fullmatch("[a-f0-9]{64}", k)
             and isinstance(v, str) and v in roster for k, v in index.items())
             and len(set(index.values())) == len(index), 422, "Invalid Xbox index")
        if w.get("autoXbox") and s["mode"] not in ("restore","packs"):
            owner = w["devices"][s["device"]]["owner"]
            conflict(w["playerLinks"].get(owner) in index.values(), "Missing host Xbox record")
        key = "world/" + uid()
        mp = r2().create_multipart_upload(Bucket=bucket(), Key=key)["UploadId"]
        jobs[op] = u = dict(
            **session_view(s),
            op=op,
            key=key,
            mp=mp,
            sha=p["sha"],
            bytes=p["bytes"],
            version=w["settings"]["version"],
            status="sending",
            final=final,
            activity=t,
            dest=key,
            blocks=blocks,
            roster=roster, xboxIndex=index,
            mirror=bool(os.getenv("RELAY_SIGNING_KEY") and b2_region()
                        and p["bytes"] <= RELAY_LIMIT),
        )
        if final:
            w["state"] = "Syncing"
    conflict(u and u["id"] == s["id"])
    if u["status"] == "verifying":
        if path == "agent/verify":
            need(p["sha"] == u["sha"], 422, "Readback mismatch")
            return lambda: finish(u)
        return dict(status="verifying", url=read_url(u), cloud_hash=bool(u.get("relay")))
    if u["status"] != "sending":
        return dict(status=u["status"], revision=u.get("revision"))
    u["activity"] = t
    params = dict(Bucket=bucket(), Key=u["key"], UploadId=u["mp"])
    count = (u["bytes"] + PART - 1) // PART
    base = w.get("history", {}).get(str(s["base"]), {})
    incremental = (u.get("mirror") and u.get("blocks") and base.get("relay")
                   and base.get("blocks") and p.get("blocks") == u["blocks"])
    def part_url(n):
        need(isinstance(n, int) and 1 <= n <= count, 422, "Invalid part")
        length = min(PART, u["bytes"] - (n - 1) * PART)
        url = sign(u["key"], UploadId=u["mp"], PartNumber=n, ContentLength=length)
        if u.get("mirror"):
            u.setdefault("issued", {})[str(n)] = t
            url = relay_url("PUT", op, n=n, size=length, upload=url,
                            basis=base["relay"] if incremental else None)
        return url

    if path == "agent/part":
        return dict(url=part_url(p["part"]))
    need(path in ("agent/init", "agent/complete"))
    parts = []
    for page in r2().get_paginator("list_parts").paginate(**params):
        parts.extend(page.get("Parts", []))
    if u.get("mirror") and parts:
        tags = [""] * count
        for entry in parts:
            tags[entry["PartNumber"] - 1] = entry["ETag"].strip('"')
        result = requests.head(relay_url("HEAD", op, parts=tags), timeout=12)
        if result.status_code == 404:
            # Let KV listings converge before reissuing recently uploaded parts.
            missing = {int(i) for i in result.headers.get("X-Missing", "").split(",") if i}
            if not missing or any(t - u.get("issued", {}).get(str(i), 0) < 90 for i in missing):
                raise Failure(503, "Waiting for cloud replication. Retrying automatically.")
            parts = [x for x in parts if x["PartNumber"] not in missing] if missing else []
        else:
            result.raise_for_status()
    if path == "agent/init":
        done = [a["PartNumber"] for a in parts]
        result = dict(status="sending", size=PART, parts=done, precheck=bool(u.get("mirror")))
        if p.get("batch") is True and count <= 32:
            result["urls"] = {str(n): part_url(n) for n in range(1, count+1) if n not in done}
            if incremental:
                result["basis"] = base["blocks"]
        return result
    need(
        len(parts) == count
        and all(
            a["PartNumber"] == i and a["Size"] == min(PART, u["bytes"] - (i - 1) * PART)
            for i, a in enumerate(parts, 1)
        ),
        422,
        "Bad part lengths",
    )
    u.update(
        status="queued",
        parts=[dict(PartNumber=a["PartNumber"], ETag=a["ETag"]) for a in parts],
    )
    if u.get("mirror"):
        u["relay"] = dict(op=op, parts=tags)
    u.update(status="verifying", etag=seal(u))
    return dict(status="verifying", url=read_url(u), cloud_hash=bool(u.get("relay")))


def storage_ready():
    return all(
        os.getenv(k)
        for k in (
            "R2_ENDPOINT",
            "R2_BUCKET",
            "R2_ACCESS_KEY_ID",
            "R2_SECRET_ACCESS_KEY",
        )
    )


@app.get("/api/config")
def config():
    return dict(
        url=os.getenv("SUPABASE_URL"),
        key=os.getenv("SUPABASE_PUBLISHABLE_KEY"),
        version=contract["version"],
        storage=storage_ready(),
        relay=bool(os.getenv("RELAY_SIGNING_KEY") and b2_region()),
        owner=bool(os.getenv("ADMIN_USER_ID")),
    )


@app.api_route("/api/{path:path}", methods=["GET", "POST"])
async def api(path: str, request: Request, background_tasks: BackgroundTasks):
    from starlette.concurrency import run_in_threadpool

    rid = uid()
    try:
        raw = await request.body()
        need(
            len(raw) < (2900000 if path=="admin/pack-part" else 65536)
            and (request.method == "GET") == (path in ("status", "admin/view", "backups/view")),
            422,
            "Invalid request",
        )
        p = json.loads(raw or "{}")
        need(type(p) == dict, 422, "Object required")
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        ip = request.headers.get(
            "x-vercel-forwarded-for", request.client.host if request.client else "local"
        )

        def handle():
            identity = device = None
            if path != "devices/redeem":
                need(token, 401, "Sign in")
                if token.startswith("ws."):
                    _, did, key = token.split(".")
                    device = (did, key)
                else:
                    identity = verify(token)
            with transaction() as (w, c, t):
                try:
                    if (
                        path in ("agent/complete", "agent/verify")
                        and device
                        and valid(w, device[0])
                        and secrets.compare_digest(
                            w["devices"][device[0]]["key"], digest(device[1])
                        )
                    ):
                        u = w["uploads"].get(p.get("op"))
                        if u and u["device"] == device[0] and u["status"] == "done":
                            return dict(status="done", revision=u["revision"])
                    return access(w, c, t, path, p, identity, device, ip)
                except Failure as e:
                    if path in ("devices/redeem", "devices/pair") and e.args[0] in (
                        403,
                        429,
                    ):
                        return e
                    raise

        result = await run_in_threadpool(handle)
        if isinstance(result, Failure):
            raise result
        if callable(result):
            result = await run_in_threadpool(result)
        if path in ("agent/verify", "admin/delete") or (
            path == "status" and result.get("state") == "Idle" and result.get("admin")
        ):
            background_tasks.add_task(cleanup)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except Failure as e:
        status, message = e.args
    except (TypeError, ValueError, KeyError, AttributeError, ValidationError):
        status, message = 422, "Invalid request or package"
    except Exception as e:
        print(rid, type(e).__name__)
        status, message = 503, "Service unavailable"
    return JSONResponse(
        dict(
            code={
                401: "AUTH",
                403: "DENIED",
                409: "CONFLICT",
                422: "INVALID",
                429: "RATE",
                503: "UNAVAILABLE",
            }[status],
            message=message,
            requestId=rid,
        ),
        status_code=status,
    )


app.mount(
    "/", StaticFiles(directory=Path(__file__).resolve().parents[1] / "web", html=True)
)
