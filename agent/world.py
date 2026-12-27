import os, hashlib, zipfile, stat, shutil, subprocess, socket, threading, time, re, json, struct, unicodedata
from pathlib import Path
from collections import deque

LIMIT = 32 * 1024**3


def sha(p):
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check(root):
    level = root / "level.dat"
    with level.open("rb") as f:
        header = f.read(9)
    if (
        len(header) != 9
        or header[8] != 10
        or struct.unpack("<I", header[4:8])[0] != level.stat().st_size - 8
    ):
        raise ValueError("Invalid level")
    db = root / "db"
    current = (db / "CURRENT").read_text().strip()
    if (
        not re.fullmatch(r"MANIFEST-\d+", current)
        or not (db / current).is_file()
        or not any(p.suffix in (".log", ".ldb") for p in db.iterdir())
    ):
        raise ValueError("Invalid db")


def safe(name):
    if (
        "\\" in name
        or len(name) > 512
        or any(
            not x
            or x.endswith((" ", "."))
            or re.search(r'[\x00-\x1f:*?"<>|~]', x)
            or re.fullmatch(
                r"(?i)(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]) *", x.split(".")[0]
            )
            for x in name.split("/")
        )
    ):
        raise ValueError("Unsafe path")
    return unicodedata.normalize("NFC", name).casefold()


def unpack(file, root, digest):
    if sha(file) != digest:
        raise ValueError("Checksum mismatch")
    root.mkdir(parents=True)
    names = set()
    with zipfile.ZipFile(file) as z:
        total = sum(i.file_size for i in z.infolist())
        if (
            total > LIMIT
            or len(z.infolist()) > 150000
            or total > shutil.disk_usage(root).free - 128 * 1024**2
        ):
            raise ValueError("Expansion limit")
        for i in z.infolist():
            key = safe(i.orig_filename)
            if (
                i.filename != i.orig_filename
                or key in names
                or stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG)
                or i.external_attr & 1024
            ):
                raise ValueError("Invalid entry")
            names.add(key)
            p = root / i.filename
            p.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, p.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    check(root)


def pack(root, file):
    check(root)
    with zipfile.ZipFile(file, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        for p in root.rglob("*"):
            if p.is_symlink() or p.is_junction():
                raise ValueError("Link")
            if p.is_file() and p.name != "LOCK":
                name = p.relative_to(root).as_posix()
                safe(name)
                z.write(p, name)
    return sha(file)


def version(exe):
    import ctypes as c

    lib = c.windll.version
    size = lib.GetFileVersionInfoSizeW(str(exe), None)
    if not size:
        raise ValueError("Missing BDS version")
    buf = c.create_string_buffer(size)
    ptr = c.POINTER(c.c_uint32)()
    if not lib.GetFileVersionInfoW(str(exe), 0, size, buf) or not lib.VerQueryValueW(
        buf, "\\", c.byref(ptr), c.byref(c.c_uint())
    ):
        raise ValueError("BDS version unreadable")
    return ".".join(
        map(str, [ptr[2] >> 16, ptr[2] & 65535, ptr[3] >> 16, ptr[3] & 65535])
    )


def ports(port):
    table = subprocess.check_output(
        ["netstat", "-ano"], creationflags=subprocess.CREATE_NO_WINDOW
    ).decode(errors="replace")
    if re.search(r"(?m)^\s*(?:TCP|UDP)\s+\S+:(?:%s|%s)\s" % (port, port + 1), table):
        raise OSError("UDP port busy")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
        tcp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        tcp.bind(("0.0.0.0", port))
    for family, addr, n in [
        (socket.AF_INET, "0.0.0.0", port),
        (socket.AF_INET6, "::", port + 1),
    ]:
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind((addr, n))


def prepare(src, dst, settings):
    if version(src / "bedrock_server.exe") != settings["version"]:
        raise ValueError("Wrong BDS version")
    dst.mkdir(parents=True)
    for name in [
        "bedrock_server.exe",
        "behavior_packs",
        "resource_packs",
        "definitions",
        "data",
        "profanity_filter.wlist",
        "packetlimitconfig.json",
    ]:
        p = src / name
        if p.is_dir():
            shutil.copytree(p, dst / name)
        elif p.exists():
            shutil.copy2(p, dst / name)
    configure(dst, settings)


def configure(dst, s):
    from ipaddress import IPv4Address, IPv4Network

    port = s["port"]
    udp = str(port)
    try:
        address = IPv4Address(s.get("host_address") or "")
    except ValueError:
        address = None
    if address and address in IPv4Network("100.64.0.0/10"):
        # Advertise the private overlay endpoint for NetherNet client negotiation.
        udp = f"{address}:{port}:{port}"
    (dst / "server.properties").write_text(
        "\n".join(
            f"{k}={v}"
            for k, v in {
                "transport": "nethernet",
                "server-udp-ports": udp,
                "server-name": "WorldSync",
                "level-name": "WorldSync",
                "gamemode": "survival",
                "difficulty": s["difficulty"],
                "allow-list": "true",
                "online-mode": "true",
                "allow-cheats": "true",
                "default-player-permission-level": "member",
                "enable-lan-visibility": "false",
                "server-port": s["port"],
                "server-portv6": s["port"] + 1,
                "max-players": s["maxPlayers"],
                "view-distance": s["viewDistance"],
            }.items()
        )
        + "\n"
    )
    (dst / "allowlist.json").write_text(
        json.dumps(
            [
                dict(name=n, ignoresPlayerLimit=False)
                for n in s["allow"]
                if n.casefold() not in {x.casefold() for x in s["bans"]}
            ]
        )
    )
    (dst / "permissions.json").write_text("[]")


class Server:
    def __init__(self, dst, port):
        ports(port)
        self.world = dst / "worlds/WorldSync"
        self.lines = deque(maxlen=500)
        self.lock = threading.RLock()
        self.players = None
        self.proc = subprocess.Popen(
            [str((dst / "bedrock_server.exe").resolve())],
            cwd=dst,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self.read, daemon=True).start()
        try:
            self.wait("Server started", 90)
            for _ in range(20):
                with socket.socket() as test:
                    test.settimeout(0.4)
                    if not test.connect_ex(("127.0.0.1", port)):
                        break
                time.sleep(0.3)
            else:
                raise RuntimeError("NetherNet handshake port unavailable")
        except Exception:
            if self.proc.poll() is None:
                self.stop()
            raise

    def read(self):
        for line in self.proc.stdout:
            self.lines.append((time.monotonic(), line.strip()))
            m = re.search(r"There are (\d+)/", line)
            if m:
                self.players = int(m[1])

    def wait(self, needle, timeout, since=0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for t, line in list(self.lines):
                if t >= since and needle in line:
                    return line
            if self.proc.poll() != None:
                raise RuntimeError("BDS exited")
            time.sleep(0.15)
        raise TimeoutError(needle)

    def send(self, line):
        if "\n" in line or "\r" in line:
            raise ValueError()
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def stop(self):
        with self.lock:
            self.send("stop")
            if self.proc.wait(60) != 0:
                raise RuntimeError("Unclean exit")

    def snapshot(self, dst):
        with self.lock:
            start = time.monotonic()
            try:
                self.send("save hold")
                for i in range(12):
                    time.sleep(1)
                    self.send("save query")
                    time.sleep(0.45)
                    entries = []
                    for t, line in list(self.lines):
                        if t >= start and "WorldSync/" in line:
                            entries += re.findall(r"WorldSync/([^,:]+):(\d+)", line)
                    if entries and any(
                        t >= start and "Files are now ready" in line
                        for t, line in list(self.lines)
                    ):
                        break
                    entries = []
                if not entries:
                    raise RuntimeError("No stable file list")
                dst.mkdir(parents=True)
                for name, n in entries:
                    safe(name)
                    p = dst / name
                    p.parent.mkdir(parents=True, exist_ok=True)
                    with (self.world / name).open("rb") as src, p.open("xb") as f:
                        remaining = int(n)
                        while remaining:
                            chunk = src.read(min(1048576, remaining))
                            if not chunk:
                                raise ValueError("Truncated")
                            f.write(chunk)
                            remaining -= len(chunk)
                check(dst)
            finally:
                self.send("save resume")
