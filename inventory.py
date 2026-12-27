import hashlib, json, shutil, datetime, subprocess, zipfile
from pathlib import Path


def stopped():
    if (
        b"bedrock_server.exe"
        in subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "if(Get-Process bedrock_server -ErrorAction SilentlyContinue){echo bedrock_server.exe}",
            ]
        ).lower()
    ):
        raise RuntimeError("Stop BDS first")


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def tree(p):
    paths = list(p.rglob("*"))
    if any(x.is_symlink() or x.is_junction() for x in paths):
        raise ValueError("linked path")
    return {x.relative_to(p).as_posix(): digest(x) for x in paths if x.is_file()}


if __name__ == "__main__":
    stopped()
    root = Path("C:/MinecraftSMP")
    data = root / "WorldSync/data"
    out = Path("private") / datetime.datetime.now().strftime("copies-%Y%m%d-%H%M%S")
    out.mkdir()
    hashes = []
    for name, p in [
        ("live", root / "Server/worlds/WorldSync"),
        ("master", data / "master/world"),
    ]:
        h = tree(p)
        shutil.copytree(p, out / name)
        if tree(out / name) != h or tree(p) != h:
            raise RuntimeError("changed")
        hashes.append(h)
        print(
            name,
            len(h),
            sum((p / k).stat().st_size for k in h),
            datetime.datetime.fromtimestamp((p / "level.dat").stat().st_mtime),
            h["level.dat"],
            hashlib.sha256(json.dumps(h, sort_keys=True).encode()).hexdigest(),
        )
    a, b = hashes
    print(
        "unique files",
        len(a.keys() - b.keys()),
        len(b.keys() - a.keys()),
        "changed common DB",
        sum(a[k] != b[k] for k in a.keys() & b.keys() if k.startswith("db/")),
    )
    latest = max((data / "versions").glob("*"), key=lambda x: x.stat().st_mtime)
    with zipfile.ZipFile(latest) as z:
        print(
            "latest version matches",
            [
                {
                    k: hashlib.sha256(z.read(k)).hexdigest()
                    for k in z.namelist()
                    if not k.endswith("/")
                }
                == h
                for h in hashes
            ],
        )
    stopped()
    print(out)
