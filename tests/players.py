from pathlib import Path
from tempfile import TemporaryDirectory
from agent.players import *
import shutil,hashlib,sys

def state(root):
    h = hashlib.sha256()
    with closing(leveldb.LevelDB(str(root / "db"))) as db:
        for k, v in db.items():
            if k != LOCAL:
                h.update(len(k).to_bytes(4, "little") + k + hashlib.sha256(v).digest())
    return h.digest()

with TemporaryDirectory() as temp:
    root = Path(temp)
    if len(sys.argv) == 2:
        shutil.copytree(Path(sys.argv[1]) / "db", root / "db")
    else:
        with closing(leveldb.LevelDB(str(root / "db"), True)) as db:
            for i in range(2):
                db.put(("player_server_00000000-0000-0000-0000-%012d" % i).encode(),
                       b"\x0a\0\0Inventory UniqueID" + bytes([i]))
            db.put(LOCAL, b"shared inventory")
            db.put(b"chunk", b"unchanged")
    before = state(root)
    roster = catalog(root)
    with closing(leveldb.LevelDB(str(root / "db"))) as db:
        old = db[LOCAL]
        users = {k:db[k.encode()] for k in roster}
    for i, (key, data) in enumerate(users.items()):
        stage(root, key, i == 0)
        with closing(leveldb.LevelDB(str(root / "db"))) as db:
            assert db[LOCAL] == data and key.encode() not in db
        try:
            stage(root, next(k for k in users if k != key))
        except ValueError:
            pass
        else:
            raise AssertionError("replaced active inventory")
        move_player(root,key,entering=False)
    assert (root / "worldsync-legacy-player.nbt").read_bytes() == old
    assert state(root) == before
    print("PASS", len(users), "host rotations, all nonlocal records identical")
