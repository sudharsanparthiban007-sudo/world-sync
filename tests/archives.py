from agent.world import *
from tempfile import TemporaryDirectory
import warnings

warnings.filterwarnings("ignore", category=UserWarning)


def run():
    with TemporaryDirectory() as tmp:
        p = Path(tmp)
        for i, bad in enumerate(
            [
                "../outside",
                "/absolute",
                "c:/test",
                "db/file:stream",
                "db\\x",
                "db/aux.txt",
                "dup",
                "link",
                "expansion",
            ]
        ):
            f = p / (str(i) + ".zip")
            with zipfile.ZipFile(f, "w") as z:
                z.writestr("level.dat", struct.pack("<IIB", 10, 1, 10))
                z.writestr("db/CURRENT", "MANIFEST-1")
                z.writestr("db/MANIFEST-1", b"x")
                z.writestr("db/1.log", b"x")
                if bad == "dup":
                    z.writestr("DB/1.log", "test")
                elif bad == "link":
                    info = zipfile.ZipInfo("link")
                    info.external_attr = 0o120777 << 16
                    z.writestr(info, "dest")
                elif bad == "expansion":
                    import agent.world

                    agent.world.LIMIT = 10
                else:
                    z.writestr(bad, "data")
            if bad == r"db\x":
                f.write_bytes(f.read_bytes().replace(b"db/x", rb"db\x"))
            try:
                unpack(f, p / str(i), sha(f))
            except ValueError:
                continue
            raise AssertionError(bad)
    print("PASS 9 unsafe archive fixtures")


if __name__ == "__main__":
    run()
