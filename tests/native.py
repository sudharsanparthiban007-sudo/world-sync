import struct, threading, time
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from agent import native
from agent.world import pack, unpack

def run():
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        world = folder / "working"
        db = world / "db"
        db.mkdir(parents=True)
        (db / "CURRENT").write_text("MANIFEST-1")
        (db / "MANIFEST-1").write_bytes(b"x")
        log = db / "1.log"
        log.write_bytes(b"x")
        nbt = b"\x0a\0\0\x08\x09\0LevelName\x03\0old\0"
        (world / "level.dat").write_bytes(struct.pack("<II",10,len(nbt))+nbt)
        native.label(world)
        assert not native.busy(world)
        record = {}
        stop = threading.Event()
        host = SimpleNamespace(guard=lambda:None, j=SimpleNamespace(put=lambda *args:None),
                               session={"id":"test"},stop_requested=stop,quit=stop)
        from unittest.mock import patch
        with (
            patch.object(native, "game_running", side_effect=[True, True, False]) as running,
            patch.object(native.os, "startfile") as launch,
            patch.object(native.time, "sleep") as pause,
        ):
            native.launch_ready(host, world)
            assert running.call_count == 3 and pause.call_count == 2
            launch.assert_called_once()
        with patch.object(native, "game_running", return_value=False), patch.object(native.os, "startfile") as launch:
            native.launch_ready(host, world)
            launch.assert_called_once()
            stop.set()
            native.launch_ready(host, world)
            launch.assert_called_once()
            stop.clear()
        with log.open("ab") as stream:
            assert native.busy(world)
            worker = threading.Thread(target=native.monitor,args=(host,world,record),daemon=True)
            worker.start()
            time.sleep(4)
            assert worker.is_alive() and record["opened"]
            stream.write(b"last save")
        worker.join(13)
        assert not worker.is_alive()
        digest=pack(world,folder/"saved.zip")
        unpack(folder/"saved.zip",folder/"restored",digest)
        assert (folder/"restored/db/1.log").read_bytes()==b"xlast save"
        assert (folder/"restored/levelname.txt").read_text()==native.TITLE
        print("Native lock, release, label and save round-trip passed")

if __name__=="__main__":
    run()
