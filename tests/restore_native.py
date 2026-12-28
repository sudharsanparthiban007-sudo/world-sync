from tempfile import TemporaryDirectory
from unittest.mock import Mock
from pathlib import Path
from agent.client import Host, Journal
from agent.world import unpack, sha
import sys, shutil

def test_restore(before, source):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        host = Host(dict(data=temp, native=True), "")
        host.j = Journal(root / "test.sqlite")
        host.heartbeat = Mock()
        host.scoped = Mock(return_value=dict(before=dict(path=before,sha=sha(before)),source=dict(path=source,sha=sha(source),bytes=source.stat().st_size)))
        def verify(grant, dst):
            dst.mkdir()
            archive = dst / "download.zip"
            shutil.copyfile(grant["path"],archive)
            unpack(archive,dst/"check",grant["sha"])
            return archive
        host.readback=verify
        host.transfer=Mock()
        try:
            host.play(dict(session=dict(id="test",mode="restore",base=11),settings={}))
            host.transfer.assert_called_once()
            record=host.j.get("test")
            assert record["native"] and record["pending"]["sha"]==sha(source)
            assert record["pending"]["final"] and record["base"]==11
            assert set(record["xboxIndex"].values()) <= set(record["roster"])
            print("PASS verified native restore",len(record["roster"]),"players")
        finally:
            host.j.db.close()

if __name__=="__main__":
    test_restore(Path(sys.argv[1]),Path(sys.argv[2]))
