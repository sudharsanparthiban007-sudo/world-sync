"""Windows Bedrock local-world lifecycle. Only freshly staged session directories are moved."""
import ctypes
import os
import time
import struct
from pathlib import Path
from .world import check

TITLE = "WorldSync - Friends SMP"


def profiles():
    users = Path(os.environ["APPDATA"]) / "Minecraft Bedrock/Users"
    paths = []
    if users.is_dir():
        for user in users.iterdir():
            if user.name.lower() == "shared" or not user.is_dir():
                continue
            folder = user / "games/com.mojang"
            if folder.is_dir() and (user.name.isdecimal() or (folder / "minecraftWorlds").is_dir()):
                paths.append(folder / "minecraftWorlds")
        return sorted(paths)
    legacy = Path(os.environ["LOCALAPPDATA"]) / "Packages/Microsoft.MinecraftUWP_8wekyb3d8bbwe/LocalState/games/com.mojang/minecraftWorlds"
    return [legacy] if legacy.is_dir() else []


def worlds():
    paths = profiles()
    if len(paths) != 1:
        raise ValueError("Open Bedrock once and select your Minecraft profile in setup")
    return paths[0]


def label(root):
    check(root)
    file = root / "level.dat"
    data = file.read_bytes()
    marker = b"\x08\x09\x00LevelName"
    if data.count(marker) != 1:
        raise ValueError("Unexpected Bedrock world metadata")
    i = data.index(marker) + len(marker)
    j = i + 2 + struct.unpack_from("<H", data, i)[0]
    if j > len(data):
        raise ValueError("Truncated world name")
    title = TITLE.encode()
    data = data[:i] + struct.pack("<H", len(title)) + title + data[j:]
    file.write_bytes(data[:4] + struct.pack("<I", len(data)-8) + data[8:])
    (root / "levelname.txt").write_bytes(title)
    check(root)


def busy(root):
    # Bedrock holds its active LevelDB log/manifest open through play.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = ctypes.c_void_p
    db = root / "db"
    for pattern in ("*.log", "MANIFEST-*", "LOCK"):
        for file in db.glob(pattern):
            handle = create(str(file), 0x80000000, 0, None, 3, 0, None)
            if handle == ctypes.c_void_p(-1).value:
                err = ctypes.get_last_error()
                if err in (32, 33):
                    return True
                if err != 2:
                    raise ctypes.WinError(err)
            else:
                kernel.CloseHandle(ctypes.c_void_p(handle))
    return False


def stamp(root):
    return sorted((p.name, s.st_size, s.st_mtime_ns) for p in
                  [root / "level.dat", *(root / "db").glob("*")] if (s := p.stat()))


def monitor(host, root, record):
    opened = record.get("opened", False)
    stable = None
    held = None
    while True:
        host.guard()
        now = time.monotonic()
        if busy(root):
            stable = None
            held = held or now
            if not opened and now - held >= 2:
                opened = record["opened"] = True
                host.j.put(host.session["id"], record)
            if opened:
                host.status = "Playing · Save & Quit in Minecraft to sync"
        else:
            held = None
            if opened or host.stop_requested.is_set() or host.quit.is_set():
                try:
                    current = stamp(root)
                except FileNotFoundError:
                    stable = None
                    time.sleep(1)
                    continue
                if stable is None or current != stable[0]:
                    stable = current, now
                elif now - stable[1] >= 8 and not busy(root):
                    return
        if host.stop_requested.is_set() and held:
            host.status = "Waiting for Save & Quit in Minecraft"
        time.sleep(1)


def game_running():
    import subprocess
    tasklist = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
    output = subprocess.check_output(
        [str(tasklist), "/FI", "IMAGENAME eq Minecraft.Windows.exe", "/FO", "CSV", "/NH"],
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=8,
    )
    return any(line.lower().startswith(b'"minecraft.windows.exe",') for line in output.splitlines())


def wait_for_exit(host):
    # Activating a running Bedrock instance can leave its old world list cached.
    while game_running():
        host.guard()
        if host.quit.is_set() or host.stop_requested.is_set():
            return False
        host.status = "Save & Quit, then close Minecraft. WorldSync will reopen it automatically."
        time.sleep(1)
    host.guard()
    return not (host.quit.is_set() or host.stop_requested.is_set())


def launch_ready(host, root):
    # Check the final profile directory, not the temporary download path.
    host.status = "Checking Minecraft world folder"
    check(root)
    if root not in root.parent.iterdir() or (root / "levelname.txt").read_bytes() != TITLE.encode():
        raise ValueError("Staged world is missing from the Minecraft profile")
    if busy(root):
        return
    if not wait_for_exit(host):
        return
    host.status = "Starting Minecraft"
    os.startfile(r"shell:AppsFolder\Microsoft.MinecraftUWP_8wekyb3d8bbwe!Game")


def play(host, record):
    root = Path(record["world"])
    saved = Path(record["saved"])
    if not saved.exists():
        if not root.exists():
            raise RuntimeError("Missing local Bedrock world")
        if not record.get("launched"):
            launch_ready(host, root)
            host.status = "Open Play → Worlds → " + TITLE
            record["launched"] = True
            host.j.put(host.session["id"], record)
        if host.api("poll")["state"] == "Starting":
            host.scoped("online", address="xbox.friends")
        monitor(host, root, record)
        host.guard()
        check(root)
        if busy(root):
            raise RuntimeError("World reopened")
        root.rename(saved)
    record["world"] = str(saved)
    host.j.put(host.session["id"], record)
    host.scoped("saving")
    host.save(record, saved, True)
