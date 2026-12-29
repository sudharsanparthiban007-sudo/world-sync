"""Exercise all directed host handoffs without touching a Minecraft profile."""
from contextlib import closing
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory

from agent.players import LOCAL, leveldb, move_player, stage


def long_tag(name, value):
    return b"\x04" + pack("<H", len(name)) + name + pack("<q", value)


def run():
    hosts = [f"player_server_00000000-0000-0000-0000-{i:012d}" for i in range(4)]
    players, animals = {}, {}
    for i, key in enumerate(hosts):
        uid = -8589934592 - i
        players[key] = (b"\x0a\0\0" + long_tag(b"UniqueID", uid)
                        + b"\x09\x09\x00Inventory\x0a\0\0\0\0\0")
        animals[b"actorprefix" + pack(">Q", i)] = b"\x0a\0\0" + long_tag(b"OwnerNew", uid) + b"\0"
    order = [0, 1, 2, 3, 0, 2, 1, 3, 2, 0, 3, 1, 0]
    assert len(set(zip(order, order[1:]))) == 12
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = str(root / "db")
        with closing(leveldb.LevelDB(path, True)) as db:
            db.putBatch({key.encode(): data for key, data in players.items()})
            db.putBatch(animals)
        for i in order:
            stage(root, hosts[i])
            with closing(leveldb.LevelDB(path)) as db:
                assert hosts[i].encode() not in db
                for key, data in players.items():
                    assert db[LOCAL if key == hosts[i] else key.encode()] == data
                assert all(db[k] == v for k, v in animals.items())
            move_player(root, hosts[i], entering=False)
            with closing(leveldb.LevelDB(path)) as db:
                assert LOCAL not in db
                assert all(db[k.encode()] == v for k, v in players.items())
                assert all(db[k] == v for k, v in animals.items())
    print("PASS all 12 host handoffs preserve player IDs and animal owner records")


if __name__ == "__main__":
    run()
