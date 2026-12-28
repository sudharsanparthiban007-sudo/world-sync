"""Move opaque player NBT only in disposable, offline staging copies."""
import re
from contextlib import closing
import leveldb

LOCAL = b"~local_player"


def move_player(root, player, *, entering):
    if not re.fullmatch(r"player_server_[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", player):
        raise ValueError("Invalid Bedrock player link")
    remote = player.encode("ascii")
    source, target = (remote, LOCAL) if entering else (LOCAL, remote)
    path = str(root / "db")
    with closing(leveldb.LevelDB(path)) as db:
        if source not in db or target in db:
            raise ValueError("Missing or conflicting Bedrock player data")
        data = db[source]
        if not data.startswith(b"\x0a\0\0") or b"Inventory" not in data or b"UniqueID" not in data:
            raise ValueError("Invalid player record")
        db.put(target, data)
        if db[target] != data:
            raise ValueError("Player copy failed")
        db.delete(source)
    with closing(leveldb.LevelDB(path)) as db:
        if source in db or db[target] != data:
            raise ValueError("Player move failed verification")

def catalog(root):
    """Provide advisory labels only. Identity always uses the full server key."""
    import struct
    result = {}
    with closing(leveldb.LevelDB(str(root / "db"))) as db:
        for key, raw in db.iterate(b"player_server_", b"player_server`"):
            if not re.fullmatch(rb"player_server_[0-9a-f-]{36}", key):
                continue
            label = key.decode()[14:22]
            pos = re.search(rb"\x09\x03\x00Pos\x05\x03\x00\x00\x00(.{12})", raw, re.S)
            xp = re.search(rb"\x03\x0b\x00PlayerLevel(.{4})", raw, re.S)
            if xp:
                label += " · Lv " + str(int.from_bytes(xp[1], "little"))
            if pos:
                label += " · " + ", ".join("%.0f" % x for x in struct.unpack("<fff", pos[1]))
            raw = raw.partition(b"\x09\x09\x00Inventory")[2] or raw
            names = re.findall(rb"\x08\x04\x00Name..minecraft:([a-z0-9_]+)", raw, re.S)
            result[key.decode()] = (label + " · " + ", ".join(dict.fromkeys(
                x.decode() for x in names if x != b"air"
            ))[:65])[:140]
    return result


def stage(root, player, legacy=False):
    if legacy:
        # The old shared slot has no reliable owner. Keep its exact NBT in the
        # archive, outside every active slot. Never merge or overwrite it.
        with closing(leveldb.LevelDB(str(root / "db"))) as db:
            if LOCAL in db:
                with (root / "worldsync-legacy-player.nbt").open("xb") as f:
                    f.write(db[LOCAL])
                if (root / "worldsync-legacy-player.nbt").read_bytes() != db[LOCAL]:
                    raise ValueError("Could not preserve shared player")
                db.delete(LOCAL)
    move_player(root, player, entering=True)

def fingerprint(msa):
    import hashlib
    return hashlib.sha256(b"WorldSync/Bedrock/v1/" + msa).hexdigest()


def xbox_profile(worlds):
    """Match Bedrock's cached profile. This is not proof of Xbox sign-in."""
    import hashlib
    import uuid
    try:
        options = (worlds.parent / "minecraftpe" / "options.txt").read_bytes()
    except OSError:
        return ""
    ids = [line.partition(b":")[2].strip() for line in options.splitlines()
           if line.startswith(b"last_xuid:")]
    if len(ids) != 1 or not re.fullmatch(rb"[1-9][0-9]{0,19}", ids[0]):
        return ""
    # Bedrock's name-based UUID format, solely for compatibility.
    raw = hashlib.md5(b"pocket-auth-1-xuid:" + ids[0], usedforsecurity=False).digest()
    return fingerprint(str(uuid.UUID(bytes=raw, version=3)).encode())


def xbox_index(root):
    """Require matching primary MsaId and ServerId, never a self-signed alias alone."""
    identities = {}
    primary = set()
    owners = {}
    with closing(leveldb.LevelDB(str(root / "db"))) as db:
        for key, raw in db.iterate(b"player_", b"player_server_"):
            if not re.fullmatch(rb"player_[0-9a-f-]{36}", key):
                continue
            msa = re.findall(rb"\x08\x05\x00MsaId\x24\x00([0-9a-f-]{36})", raw)
            server = re.findall(rb"\x08\x08\x00ServerId\x32\x00(player_server_[0-9a-f-]{36})", raw)
            if len(msa) != 1 or len(server) != 1:
                continue
            if key == b"player_" + msa[0]:
                primary.add(msa[0])
            owners.setdefault(server[0], set()).add(msa[0])
            identities.setdefault(msa[0], set()).add(server[0])
        return {fingerprint(msa): next(iter(keys)).decode()
                for msa, keys in identities.items()
                if msa in primary and len(keys) == 1 and next(iter(keys)) in db
                and len(owners[next(iter(keys))]) == 1}
