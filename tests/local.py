from agent.world import *
import tempfile

src = Path("C:/MinecraftSMP/Server")
root = Path(tempfile.mkdtemp(dir="private"))
s = dict(
    version=version(src / "bedrock_server.exe"),
    difficulty="normal",
    port=29646,
    maxPlayers=10,
    viewDistance=8,
    allow=[],
    bans=[],
)
print(root, s["version"])
try:
    prepare(src, root / "bad", dict(s, version="0"))
except ValueError:
    print("version rejected")
else:
    raise AssertionError()
prepare(src, root / "one", s)
b = Server(root / "one", s["port"])
try:
    time.sleep(3)
    print([l for t, l in b.lines if "port" in l.lower()])
    try:
        ports(s["port"])
    except OSError:
        print("conflict rejected")
    else:
        raise AssertionError()
    b.send("tickingarea add circle 0 80 0 2 probe")
    time.sleep(4)
    b.send("setblock 0 100 0 gold_block")
    time.sleep(1)
    try:
        b.snapshot(root / "snap")
        print("snapshot ok")
    except Exception:
        print([l[:155] for t, l in list(b.lines)[-10:]])
        raise
finally:
    b.stop()
f = root / "save.zip"
h = pack(b.world, f)
prepare(src, root / "two", s)
unpack(f, root / "two/worlds/WorldSync", h)
b = Server(root / "two", s["port"])
try:
    time.sleep(4)
    b.send("testforblock 0 100 0 gold_block")
    time.sleep(2)
    print(b.wait("Successfully found", 5))
finally:
    b.stop()
try:
    unpack(f, root / "bad", "wrong")
except ValueError:
    print("checksum rejected")
else:
    raise AssertionError()
