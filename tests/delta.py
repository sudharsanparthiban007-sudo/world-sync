"""Check shifts, omissions, boundary splits and corrupt incremental downloads."""
import os
import struct
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch
from agent import delta
from agent.world import sha


def decode(encoded, source):
    data = bytearray()
    p = 4
    for _ in range(struct.unpack_from(">I", encoded)[0]):
        offset, count = struct.unpack_from(">iI", encoded, p)
        p += 8
        if offset < 0:
            data.extend(encoded[p:p + count])
            p += count
        else:
            data.extend(source[offset:offset + count])
    assert p == len(encoded)
    return bytes(data)


def run():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old, new, dst = [root / name for name in ("old.zip","new.zip","restored.zip")]
        terrain = os.urandom(300000)
        with zipfile.ZipFile(old,"w") as z:
            z.writestr("deleted",os.urandom(42000))
            z.writestr("terrain",terrain)
        with zipfile.ZipFile(new,"w") as z:
            z.writestr("level.dat",b"updated")
            z.writestr("terrain",terrain)
            z.writestr("added",os.urandom(34000))
        src, expected = old.read_bytes(), new.read_bytes()
        index = delta.index(new)
        spans = delta.plan(index, delta.lookup(delta.index(old)), 0, len(expected))
        encoded = delta.encode(expected, spans)
        assert len(encoded) < 35000 and decode(encoded,src) == expected
        grant = dict(blocks=index,bytes=len(expected),sha=sha(new),url="unused")

        class Response:
            def raise_for_status(self):
                pass

            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def iter_content(self, size):
                yield self.content

        attempts = {}
        def get(url,params,timeout,stream):
            n = params["part"]
            attempts[n] = attempts.get(n, 0) + 1
            if n == 0 and attempts[n] == 1:
                raise delta.requests.Timeout()
            start = params["part"] * delta.PART
            rs = list(map(int,params["ranges"].split(",")))
            r = Response()
            r.content = b"".join(expected[start+i:start+i+n] for i,n in zip(rs[::2],rs[1::2]))
            return r

        with patch.object(delta,"PART",65536),patch.object(delta.requests,"get",get):
            grant["blocks"] = delta.index(new)
            messages = []
            assert delta.rebuild(old,dst,grant,lambda:None,messages.append)
            assert messages[0].startswith("Downloading changes") and messages[-1].startswith("Verifying")
            assert attempts[0] == 2 and all(v == 1 for k,v in attempts.items() if k)
            assert dst.read_bytes()==expected
            bad = root/"bad.zip"
            try:
                delta.rebuild(old,bad,dict(grant,sha="0"*64),lambda:None)
            except ValueError:
                assert not bad.exists() and not bad.with_suffix(".partial").exists()
            else:
                raise AssertionError("invalid checksum accepted")
        print("PASS shifted terrain, additions, deletion, split ranges and checksum rejection")


if __name__ == "__main__":
    run()
