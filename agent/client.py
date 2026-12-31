from .world import *
from . import native, delta, players, packs
import sqlite3, uuid, requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from tempfile import TemporaryDirectory


class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute(
            "create table if not exists journal(id text primary key, value text)"
        )

    def put(self, key, value):
        with self.db:
            self.db.execute(
                "insert or replace into journal values (?,?)", (key, json.dumps(value))
            )

    def get(self, key):
        row = self.db.execute("select value from journal where id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None


def request(url, token, path, **params):
    r = requests.post(
        url + "/api/" + path,
        json=params,
        headers={"Authorization": "Bearer " + token},
        timeout=(
            4,
            305 if path == "agent/verify" else 35 if path in ("agent/complete","agent/pack") else 8,
        ),
        allow_redirects=False,
    )
    r.raise_for_status()
    return r.json()


class Host:
    def __init__(self, cfg, token):
        self.cfg = cfg
        self.token = token
        self.data = Path(cfg["data"])
        self.status = "Connecting"
        self.quit = threading.Event()
        self.retry = threading.Event()
        self.server = None
        self.session = None

    def api(self, path, **args):
        if path in ("poll", "download") and self.cfg.get("native"):
            args["packSupport"] = True
            args["playerProtocol"] = 2
            folder = self.cfg.get("worlds")
            args["profileHash"] = players.xbox_profile(Path(folder)) if folder else ""
        return request(self.cfg["url"], self.token, "agent/" + path, **args)

    def scoped(self, path, **args):
        return self.api(path, session=self.session.copy(), **args)

    def guard(self):
        if self.lost.is_set():
            raise RuntimeError("Fenced")

    def heartbeat(self):
        while not self.finished.is_set():
            if self.lost.is_set():
                return
            now = time.monotonic()
            try:
                info = self.scoped(
                    "heartbeat",
                    progress=self.status,
                    players=self.server.players if self.server else None,
                )
                self.last = now
                self.commands = info["commands"]
                if info["state"] == "Saving":
                    self.stop_requested.set()
                self.finished.wait(15)
            except Exception:
                # A live snapshot may have advanced our parent while a renewal was in flight.
                try:
                    current = self.api("poll")["session"]
                    if current and current["id"] == self.session["id"]:
                        self.session["base"] = current["base"]
                    else:
                        self.lost.set()
                except Exception:
                    pass
                if time.monotonic() - self.last > 38:
                    self.lost.set()
                if self.lost.is_set():
                    self.emergency()
                    return
                self.finished.wait(2)

    def emergency(self):
        b = self.server
        if b and b.proc.poll() == None:
            try:
                b.send("say WorldSync lost contact. Saving and stopping now.")
                b.stop()
            except Exception:
                pass

    def run(self):
        self.j = Journal(self.data / "operations.sqlite")
        while not self.quit.is_set():
            try:
                info = self.api("poll")
                if info["session"]:
                    self.play(info)
                else:
                    self.status = "Ready · " + info["state"]
            except Exception as e:
                self.status = "Retrying · " + type(e).__name__
            self.retry.wait(5)
            self.retry.clear()

    def play(self, info):
        s = self.session = info["session"]
        work = self.data / s["id"]
        self.commands = {}
        self.finished = threading.Event()
        self.lost = threading.Event()
        self.stop_requested = threading.Event()
        self.last = time.monotonic()
        self.status = "Preparing world"
        self.server = None
        heartbeat = threading.Thread(target=self.heartbeat, daemon=True)
        heartbeat.start()

        def watchdog(finished, lost):
            while not finished.wait(1):
                if time.monotonic() - self.last > 44:
                    lost.set()
                    self.emergency()
                    return

        threading.Thread(
            target=watchdog, args=(self.finished, self.lost), daemon=True
        ).start()
        try:
            record = self.j.get(s["id"])
            if record and record.get("pending") and record["pending"]["final"]:
                self.transfer(record)
                return
            if record and record.get("native"):
                return native.play(self, record)
            if record:
                raise RuntimeError("Interrupted play. Admin review required")
            policy = dict(info["settings"], host_address=self.cfg.get("address"))
            direct = self.cfg.get("native", False)
            if s["mode"] == "packs":
                return packs.apply(self, s)
            if s["mode"] == "restore":
                self.status = "Checking master and selected backup"
                grants = self.scoped("restore")
                from tempfile import TemporaryDirectory

                with TemporaryDirectory(dir=self.data) as scratch:
                    self.readback(grants["before"], Path(scratch) / "before")
                    candidate = self.readback(
                        grants["source"], Path(scratch) / "source"
                    )
                    op = uuid.uuid4().hex
                    restored_roster = players.catalog(candidate.parent / "check") if direct else {}
                    restored_index = players.xbox_index(candidate.parent / "check") if direct else {}
                    candidate.replace(self.data / (op + ".zip"))
                record = dict(
                    base=s["base"],
                    native=direct, roster=restored_roster, xboxIndex=restored_index,
                    pending=dict(
                        op=op,
                        sha=grants["source"]["sha"],
                        bytes=grants["source"]["bytes"],
                        final=True,
                    ),
                )
                self.j.put(s["id"], record)
                self.transfer(record)
                return
            if direct and s["mode"] == "recover":
                old = self.j.get(info["previous"])
                if not old or not old.get("native") or old["base"] != s["base"]:
                    raise ValueError("No matching native save")
                old.pop("pending", None)
                self.j.put(s["id"], old)
                return native.play(self, old)
            if s["mode"] == "recover":
                if (
                    version(Path(self.cfg["bds"]) / "bedrock_server.exe")
                    != policy["version"]
                ):
                    raise RuntimeError("BDS mismatch")
                old = self.j.get(info["previous"])
                if not old or old.get("base") != s["base"]:
                    raise ValueError("No matching save")
                if old.get("version") != policy["version"]:
                    raise RuntimeError("Recovery version mismatch")
                if old.get("pid") and running(old["pid"]):
                    raise RuntimeError("BDS still running")
                record = dict(
                    world=old["world"], base=s["base"], version=policy["version"]
                )
                self.j.put(s["id"], record)
                self.scoped("saving")
                self.save(record, Path(record["world"]), True)
                return
            if direct:
                if not s["base"]:
                    raise RuntimeError("Import a world before starting")
                work.mkdir(parents=True, exist_ok=True)
                folder = Path(self.cfg.get("worlds") or native.worlds())
                folder.mkdir(parents=True, exist_ok=True)
                if folder.name != "minecraftWorlds" or folder.is_symlink() or folder.is_junction():
                    raise ValueError("Invalid Bedrock directory")
                dest = folder.parent / ("WorldSync-stage-" + s["id"])
            else:
                prepare(Path(self.cfg["bds"]), work, policy)
                dest = work / "worlds/WorldSync"
            if s["base"]:
                self.status = "Downloading revision " + str(s["base"])
                r = self.scoped("download")
                if r["version"] != policy["version"]:
                    raise ValueError("BDS mismatch")
                archive = work / "master.zip"
                for cached in self.data.glob("*.zip"):
                    self.guard()
                    if cached.is_file() and cached.stat().st_size == r["bytes"] and sha(cached) == r["sha"]:
                        archive = cached
                        break
                else:
                    self.status = "Checking cached world files"
                    def progress(message):
                        self.status = message
                    if not delta.download(self.data, archive, r, self.guard, progress):
                        self.status = "Downloading full world"
                        with (
                            requests.get(r["url"], stream=True, timeout=30) as response,
                            archive.open("xb") as f,
                        ):
                            response.raise_for_status()
                            for chunk in response.iter_content(1024**2):
                                self.guard()
                                f.write(chunk)
                                self.status = f"Downloading world · {f.tell()/1e6:.1f} of {r['bytes']/1e6:.1f} MB"
                if archive.stat().st_size != r["bytes"]:
                    raise ValueError("Incomplete download")
                self.status = "Verifying and unpacking world"
                unpack(archive, dest, r["sha"])
                if direct:
                    if r.get("playerKey"):
                        self.status = "Matching Xbox inventory"
                        if players.xbox_index(dest).get(players.xbox_profile(folder)) != r["playerKey"]:
                            raise ValueError("Xbox profile changed or does not match this inventory")
                        players.stage(dest, r["playerKey"], r.get("legacyPlayer", False))
                    native.label(dest)
                    self.guard()
                    target = folder / ("WS" + s["id"][:10])
                    saved = folder.parent / ("WorldSync-saved-" + s["id"])
                    if target.exists() or saved.exists():
                        raise FileExistsError("Session path occupied")
                    native.wait_for_exit(self)
                    self.guard()
                    dest.rename(target)
                    record = dict(native=True, playerKey=r.get("playerKey"), world=str(target), saved=str(saved),
                                  base=s["base"], version=policy["version"])
                    self.j.put(s["id"], record)
                    return native.play(self, record)
            record = dict(world=str(dest), base=s["base"], version=policy["version"])
            self.j.put(s["id"], record)
            self.guard()
            self.status = "Starting Bedrock"
            self.server = b = Server(work, policy["port"])
            record["pid"] = b.proc.pid
            self.j.put(s["id"], record)
            self.guard()
            self.rules(policy)
            address = self.cfg.get("address") or lan()
            self.scoped("online", address=address)
            self.status = "Online"
            due = time.monotonic() + 1800
            seen = set()
            while not self.stop_requested.is_set() and not self.quit.is_set():
                self.guard()
                if b.proc.poll() != None:
                    raise RuntimeError("BDS crash")
                b.send("list")
                for cid, cmd in self.commands.items():
                    if cid in seen:
                        continue
                    seen.add(cid)
                    output = ""
                    ok = True
                    action = cmd["action"]
                    if action == "console":
                        start = time.monotonic()
                        b.send(cmd["value"])
                        time.sleep(0.7)
                        output = "\n".join(l for t, l in list(b.lines) if t >= start)
                        ok = bool(output) and "ERROR" not in output
                    elif action == "configure":
                        policy = dict(cmd["value"], host_address=self.cfg.get("address"))
                        configure(work, policy)
                        b.send("allowlist reload")
                        for n in policy["bans"]:
                            b.send('kick "' + n + '"')
                        self.rules(policy)
                    elif action == "snapshot":
                        ok = self.snapshot(record, work)
                    elif action == "stop":
                        continue
                    self.scoped("ack", command=cid, ok=ok, output=output)
                if time.monotonic() > due:
                    self.snapshot(record, work)
                    due = time.monotonic() + 1800
                self.stop_requested.wait(2)
            self.guard()
            self.scoped("saving")
            self.status = "Saving"
            b.send("say Host is stopping in 5 seconds. Reconnect after sync.")
            time.sleep(5)
            b.stop()
            record.pop("pid", None)
            self.j.put(s["id"], record)
            for cid, cmd in self.commands.items():
                if cmd["action"] == "stop":
                    self.scoped("ack", command=cid, ok=True)
            self.save(record, b.world, True)
        except Exception as e:
            self.status = "Local files preserved · " + type(e).__name__
            self.emergency()
            try:
                self.scoped("fail", reason=str(e)[:130] if isinstance(e, packs.PackError) else "")
            except Exception:
                pass
            raise
        finally:
            self.finished.set()
            heartbeat.join(28)
            self.session = None

    def rules(self, policy):
        self.server.send("difficulty " + policy["difficulty"])
        for k, v in policy["rules"].items():
            self.server.send("gamerule " + k + " " + str(v).lower())

    def snapshot(self, record, work):
        dst = work / uuid.uuid4().hex
        try:
            self.server.snapshot(dst)
        except Exception:
            self.scoped("warn")
            return False
        self.save(record, dst, False)
        return True

    def save(self, record, root, final):
        self.status = "Packaging save"
        op = uuid.uuid4().hex
        path = self.data / (op + ".zip")
        if record.get("playerKey"):
            # Never rewrite the only saved copy. Recovery can repeat this step.
            with TemporaryDirectory(dir=self.data) as temp:
                copy = Path(temp) / "world"
                shutil.copytree(root, copy, symlinks=True)
                if (copy / "db").is_symlink() or (copy / "db").is_junction() or any(
                    p.is_symlink() or p.is_junction() for p in (copy / "db").iterdir()
                ):
                    raise ValueError("Linked database")
                players.move_player(copy, record["playerKey"], entering=False)
                record["roster"] = players.catalog(copy)
                record["xboxIndex"] = players.xbox_index(copy)
                h = pack(copy, path)
        else:
            h = pack(root, path)
        if "packList" in record and path.stat().st_size > 450_000_000:
            raise packs.PackError("World exceeds the fast-sync limit. Try a smaller resource pack.")
        record["pending"] = dict(op=op, sha=h, bytes=path.stat().st_size, final=final)
        self.j.put(self.session["id"], record)
        self.transfer(record)

    def readback(self, grant, dst):
        dst.mkdir()
        archive = dst / "download.zip"
        with (
            requests.get(grant["url"], stream=True, timeout=45) as response,
            archive.open("xb") as f,
        ):
            response.raise_for_status()
            for chunk in response.iter_content(1024**2):
                self.guard()
                f.write(chunk)
                if f.tell() > grant["bytes"]:
                    raise ValueError("Oversized archive")
        if archive.stat().st_size != grant["bytes"]:
            raise ValueError("Incomplete readback")
        unpack(archive, dst / "check", grant["sha"])
        return archive

    def upload_parts(self, record, file, info):
        job = record["pending"]
        size = info["size"]
        count = (job["bytes"] + size - 1) // size
        completed = set(info["parts"])
        urls = info.get("urls", {})
        basis = delta.lookup(info.get("basis", []))
        blocks = info.get("local_blocks", [])

        def send(n):
            self.guard()
            url = urls.get(str(n)) or self.scoped("part", op=job["op"], part=n)["url"]
            with file.open("rb") as source:
                source.seek((n - 1) * size)
                data = source.read(size)
            self.guard()
            if basis and blocks and str(n) in urls:
                spans = delta.plan(blocks, basis, (n - 1) * size, len(data))
                patch = delta.encode(data, spans)
                if patch is not None:
                    result = requests.put(url, data=patch, headers={"X-WorldSync-Delta": "1"},
                                          timeout=100, allow_redirects=False)
                    if result.status_code == 204:
                        return
                    self.guard()
            requests.put(url, data=data, timeout=100, allow_redirects=False).raise_for_status()

        # The main thread owns the journal. Cloud part listings govern resume.
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = {pool.submit(send, n): n for n in range(1, count+1) if n not in completed}
            try:
                for task in as_completed(tasks):
                    task.result()
                    completed.add(tasks[task])
                    self.status = ("Syncing changes " if basis else "Uploading ") + f"{100 * len(completed) // count}%"
                    record["part"] = len(completed)
                    self.j.put(self.session["id"], record)
            finally:
                for task in tasks:
                    task.cancel()

    def transfer(self, record):
        job = record["pending"]
        op = job["op"]
        file = self.data / (op + ".zip")
        if sha(file) != job["sha"]:
            raise ValueError("Changed archive")
        blocks = delta.index(file) if record.get("native") and job["bytes"] <= 450_000_000 else []
        checked = False
        while True:
            try:
                try:
                    info = self.api("result", op=op)
                except requests.HTTPError as e:
                    if e.response.status_code != 422:
                        raise
                    info = {"status": "sending"}
                if info["status"] == "done":
                    record["base"] = self.session["base"] = info["revision"]
                    record.pop("pending")
                    self.j.put(self.session["id"], record)
                    self.status = "Synced" if job["final"] else "Online"
                    return
                if info["status"] in ("failed", "abandoned"):
                    raise ValueError("Package rejected")
                self.guard()
                if info["status"] == "sending":
                    roster = record.get("roster", {})
                    index = record.get("xboxIndex", {})
                    if len(json.dumps([roster, index, blocks, record.get("packList")])) > 62000:
                        blocks = []
                    info = self.scoped("init", batch=True, blocks=blocks, roster=roster, xboxIndex=index, packList=record.get("packList"), **job)
                    if info["status"] != "sending":
                        continue
                    info["local_blocks"] = blocks
                    if record.get("native") and info.get("precheck") and not checked:
                        # Validate the same immutable archive during the transfer.
                        # Never seal or publish it if validation failed.
                        with TemporaryDirectory(dir=self.data) as tmp, ThreadPoolExecutor(max_workers=1) as pool:
                            validation = pool.submit(unpack, file, Path(tmp) / "check", job["sha"])
                            self.upload_parts(record, file, info)
                            validation.result()
                        checked = True
                    else:
                        self.upload_parts(record, file, info)
                self.status = "Verifying cloud copy"
                grant = self.scoped("complete", op=op)
                if grant["status"] == "verifying":
                    if not checked:
                        with TemporaryDirectory(dir=self.data) as tmp:
                            dest = Path(tmp) / "check"
                            if grant.get("cloud_hash") and record.get("native"):
                                # The API reads the full remote object and compares
                                # its length and SHA-256 before publishing. Validate
                                # the exact local archive against that same manifest.
                                unpack(file, dest, job["sha"])
                            else:
                                self.readback(dict(grant, **job), dest)
                        checked = True
                    self.guard()
                    self.status = "Confirming checksum"
                    self.scoped("verify", op=op, sha=job["sha"])
            except requests.RequestException as error:
                self.guard()
                self.status = "Transfer paused · retrying"
                self.retry.wait(5)
                self.retry.clear()


def running(pid):
    import ctypes

    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if handle:
        ctypes.windll.kernel32.CloseHandle(handle)
    return bool(handle)


def lan():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 80))
        return s.getsockname()[0]
