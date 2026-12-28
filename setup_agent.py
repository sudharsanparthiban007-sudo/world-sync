import ctypes as ct, sys, os, winreg, webbrowser, platform, tkinter as tk
from tkinter import ttk, filedialog, messagebox
from urllib.parse import urlsplit
from agent.client import *
from PIL import Image, ImageDraw
import pystray

home = Path(os.environ["LOCALAPPDATA"]) / "WorldSyncV2"
exe = home / "WorldSync.exe"
config = home / "agent.json"
cred = "WorldSyncV2/Host"
programs = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
runkey = r"Software\Microsoft\Windows\CurrentVersion\Run"
unkey = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\WorldSyncV2"
adv = ct.WinDLL("advapi32", use_last_error=True)


class Credential(ct.Structure):
    _fields_ = [
        ("Flags", ct.c_uint),
        ("Type", ct.c_uint),
        ("TargetName", ct.c_wchar_p),
        ("Comment", ct.c_wchar_p),
        ("LastWritten", ct.c_ulonglong),
        ("Size", ct.c_uint),
        ("Blob", ct.c_void_p),
        ("Persist", ct.c_uint),
        ("Count", ct.c_uint),
        ("Attributes", ct.c_void_p),
        ("Alias", ct.c_wchar_p),
        ("User", ct.c_wchar_p),
    ]


def save(token):
    buf = ct.create_string_buffer(token.encode())
    x = Credential(
        Type=1,
        TargetName=cred,
        Size=len(token),
        Blob=ct.addressof(buf),
        Persist=2,
        User="WorldSync",
    )
    if not adv.CredWriteW(ct.byref(x), 0):
        raise ct.WinError(ct.get_last_error())


def read():
    ptr = ct.POINTER(Credential)()
    if not adv.CredReadW(cred, 1, 0, ct.byref(ptr)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(ptr.contents.Blob, ptr.contents.Size).decode()
    finally:
        adv.CredFree(ptr)


def startup(enable):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, runkey) as key:
        if enable:
            winreg.SetValueEx(key, "WorldSyncV2", 0, winreg.REG_SZ, f'"{exe}" --run')
        else:
            try:
                winreg.DeleteValue(key, "WorldSyncV2")
            except FileNotFoundError:
                pass


def install():
    home.mkdir(parents=True, exist_ok=True)
    if Path(sys.executable) != exe:
        tmp = home / "update.tmp"
        shutil.copyfile(sys.executable, tmp)
        if sha(tmp) != sha(Path(sys.executable)):
            raise ValueError("Install verification failed")
        tmp.replace(exe)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, unkey) as key:
        for k, v in dict(
            DisplayName="WorldSync V2 Host",
            DisplayVersion="2.3.2",
            UninstallString=f'"{exe}" --uninstall',
            ModifyPath=f'"{exe}" --repair',
        ).items():
            winreg.SetValueEx(key, k, 0, winreg.REG_SZ, v)
    (programs / "WorldSync V2.cmd").write_text(f'@start "" "{exe}" --run\n')


def uninstall():
    startup(False)
    adv.CredDeleteW(cred, 1, 0)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, unkey)
    except FileNotFoundError:
        pass
    (programs / "WorldSync V2.cmd").unlink(missing_ok=True)
    if exe.exists():
        if Path(sys.executable) != exe:
            exe.unlink()
            return
        old = home / ("uninstalled-" + uuid.uuid4().hex + ".exe")
        exe.rename(old)
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Start-Sleep 5; Remove-Item -LiteralPath '"
                + str(old).replace("'", "''")
                + "'",
            ],
            creationflags=subprocess.CREATE_NO_WINDOW,
        )


def diagnostics(cfg):
    report = []
    try:
        state = Host(cfg, read()).api("poll")
        cfg["port"] = state.get("port", 19132)
    except Exception:
        report.append("Pairing unavailable")
    for name, fn in [
        ("Worlds", lambda: cfg.get("worlds") or native.worlds()),

        (
            "Dashboard",
            lambda: requests.get(cfg["url"] + "/api/config", timeout=5).json()[
                "version"
            ],
        ),

        ("Free GB", lambda: shutil.disk_usage(cfg["data"]).free // 10**9),
    ]:
        try:
            report.append(name + " · " + str(fn() or "OK"))
        except Exception as e:
            report.append(name + " · " + type(e).__name__)
    return "\n".join(report)


def setup():
    old = json.loads(config.read_text()) if config.exists() else {}
    root = tk.Tk()
    root.title("WorldSync 2.3.2 • Minecraft for Windows")
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="WorldSync 2.3.2 · Set up your host PC", font=("Segoe UI", 18, "bold")).pack(
        anchor="w"
    )
    ttk.Label(
        panel,
        wraplength=470,
        text="Only pair with trusted friends. Anyone controlling a host PC can read or change its working copy. Open Minecraft for Windows once before setup. Choose Save & Quit to sync. Keep the tray app running until the dashboard shows Idle.",
    ).pack(pady=10)

    def field(name, value, folder=False):
        ttk.Label(panel, text=name).pack(anchor="w")
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(3, 9))
        v = tk.StringVar(value=value)
        ttk.Entry(row, textvariable=v, width=54).pack(
            side="left", expand=True, fill="x"
        )
        if folder:

            def choose():
                path = filedialog.askdirectory()
                if path:
                    v.set(path)

            ttk.Button(row, text="Browse", command=choose).pack(side="right")
        return v

    url = field("Dashboard HTTPS address", old.get("url") or "https://friends-smp-lovat.vercel.app")
    code = field("Single-use pairing code (leave blank to keep existing pairing)", "")
    ttk.Label(panel, text="Minecraft profile · minecraftWorlds folder").pack(anchor="w")
    row = ttk.Frame(panel)
    row.pack(fill="x", pady=(3, 3))
    profile_path = tk.StringVar(value=old.get("worlds") or "")
    choices = ttk.Combobox(row, textvariable=profile_path, width=52)
    choices.pack(side="left", expand=True, fill="x")
    hint = ttk.Label(panel, wraplength=490)
    hint.pack(anchor="w", pady=(0, 8))

    def browse_profile():
        selected = filedialog.askdirectory(title="Select your Minecraft profile or minecraftWorlds folder")
        if selected:
            path = Path(selected)
            if (path / "games/com.mojang").is_dir():
                path = path / "games/com.mojang"
            if path.name == "com.mojang":
                path = path / "minecraftWorlds"
            profile_path.set(str(path))
            hint.configure(text="Check the selected profile before pairing.")

    def refresh_profiles():
        try:
            paths = native.profiles()
        except OSError:
            hint.configure(text="Windows could not read your Minecraft profiles. Try Browse.")
            return
        choices.configure(values=[str(p) for p in paths])
        selected = Path(profile_path.get().strip())
        if selected.name == "minecraftWorlds" and selected.parent.is_dir():
            hint.configure(text="Using your selected Minecraft profile.")
        elif len(paths) == 1:
            profile_path.set(str(paths[0]))
            hint.configure(text="Minecraft profile detected.")
        elif paths:
            hint.configure(text="Several profiles found. Choose your own folder from the dropdown.")
        else:
            hint.configure(text="No profile found. Sign in to Minecraft for Windows, save a local world, then click Refresh.")

    ttk.Button(row, text="Refresh", command=refresh_profiles).pack(side="left")
    ttk.Button(row, text="Browse", command=browse_profile).pack(side="left")
    choices.bind("<<ComboboxSelected>>", lambda event: refresh_profiles())
    refresh_profiles()
    data = field(
        "New host data directory", old.get("data", str(home / "sessions")), True
    )
    address = tk.StringVar(value="")
    auto = tk.BooleanVar(value=old.get("startup", True))
    ttk.Checkbutton(panel, text="Start when I sign in", variable=auto).pack(anchor="w")

    def submit():
        try:
            endpoint = url.get().strip().rstrip("/")
            parsed = urlsplit(endpoint)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("Enter the HTTPS origin without a path")
            src = Path(os.path.expandvars(profile_path.get().strip().strip('"'))).resolve()
            dest = Path(data.get()).resolve()
            if (
                not profile_path.get()
                or not data.get()
                or src.name != "minecraftWorlds" or not src.parent.is_dir()
            ):
                raise ValueError("Choose your Minecraft profile’s minecraftWorlds folder")
            if (
                dest.is_relative_to(src)
                or src.is_relative_to(dest)
                or dest.is_relative_to(Path("C:/MinecraftSMP"))
            ):
                raise ValueError("Choose separate storage outside legacy files")
            if (
                platform.machine().lower() not in ("amd64", "x86_64")
                or sys.getwindowsversion().major < 10
            ):
                raise ValueError("Windows 10+ x64 required")
            if address.get().strip() and not re.fullmatch(
                "[A-Za-z0-9.:-]{1,200}", address.get().strip()
            ):
                raise ValueError("Invalid host")
            dest.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(dest).free < 2 * 1024**3:
                raise ValueError("At least 2 GiB free required")
            if not code.get() and old.get("url") != endpoint:
                raise ValueError("Pair again for a different dashboard")
            token = (
                request(
                    endpoint,
                    "",
                    "devices/redeem",
                    code=code.get().strip(),
                    name=socket.gethostname()[:32],
                )["token"]
                if code.get()
                else read()
            )
            save(token)
            install()
            startup(auto.get())
            config.write_text(
                json.dumps(
                    dict(
                        url=endpoint,
                        data=str(dest),
                        native=True, worlds=str(src),
                        address=address.get().strip(),
                        startup=auto.get(),
                    )
                )
            )
            root.destroy()
        except Exception as e:
            messagebox.showerror(
                "Setup",
                str(e)
                if type(e) == ValueError
                else type(e).__name__
                + " · Check Minecraft profile, URL, pairing code and permissions.",
            )

    ttk.Button(
        panel,
        text="Minecraft for Windows",
        command=lambda: webbrowser.open(
            "https://www.minecraft.net/en-us/download"
        ),
    ).pack(fill="x", pady=8)
    ttk.Button(panel, text="Install / repair and launch", command=submit).pack(fill="x")
    root.protocol("WM_DELETE_WINDOW", lambda: sys.exit(0))
    root.mainloop()


def tray():
    cfg = json.loads(config.read_text())
    host = Host(cfg, read())
    thread = threading.Thread(target=host.run, daemon=True)
    thread.start()
    image = Image.new("RGB", (64, 64), "#102622")
    ImageDraw.Draw(image).polygon(
        [(32, 4), (60, 32), (32, 60), (4, 32)], fill="#89f7ac"
    )
    item = pystray.MenuItem

    def close(icon, repair=False):
        if repair and host.session:
            messagebox.showinfo("WorldSync", "Stop and sync before repair.")
            return
        host.quit.set()
        host.retry.set()
        thread.join()
        icon.stop()
        if repair:
            icon.repair = True

    def pref(icon, item):
        cfg["startup"] = not cfg["startup"]
        startup(cfg["startup"])
        config.write_text(json.dumps(cfg))

    icon = pystray.Icon(
        "WorldSync",
        image,
        "WorldSync",
        pystray.Menu(
            item(lambda _: host.status, None, enabled=False),
            item("Dashboard", lambda: webbrowser.open(cfg["url"])),
            item("Retry sync", lambda: host.retry.set()),
            item(
                "Network diagnostics",
                lambda: messagebox.showinfo("WorldSync", diagnostics(cfg)),
            ),
            item("Start at sign-in", pref, checked=lambda _: cfg["startup"]),
            item("Repair / pair", lambda icon, item: close(icon, True)),
            item("Stop, sync and exit", lambda icon, item: close(icon)),
        ),
    )
    icon.run()
    if getattr(icon, "repair", False):
        setup()
        tray()
    if "--repair" in sys.argv:
        return


def smoke():
    # Exercise the packaged application under an isolated per-run test identity.
    global home, exe, config, cred, programs, runkey, unkey
    import tempfile

    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp)
        exe = home / "WorldSync.exe"
        config = home / "agent.json"
        programs = home
        name = uuid.uuid4().hex
        cred = "WorldSyncTest/" + name
        runkey = "Software\\WorldSyncRun" + name
        unkey = "Software\\WorldSyncRemove" + name
        from agent.players import leveldb
        db = leveldb.LevelDB(str(home / "db"), True)
        db.close()
        root = tk.Tk()
        root.withdraw()
        root.update()
        root.destroy()
        try:
            save(name)
            assert read() == name
            install()
            startup(True)
            assert (programs / "WorldSync V2.cmd").exists()
            journal = Journal(home / "operations.sqlite")
            journal.put("pending", name)
            install()
            uninstall()
            assert journal.get("pending") == name and not exe.exists()
            journal.db.close()
            try:
                read()
            except OSError:
                pass
            else:
                raise RuntimeError("credential persisted")
        finally:
            adv.CredDeleteW(cred, 1, 0)
            for path in (runkey, unkey):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
                except FileNotFoundError:
                    pass


def main():
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ct.c_void_p
    mutex = kernel.CreateMutexW(None, False, "Local\\WorldSyncV2Host")
    if not mutex or ct.get_last_error() == 183:
        if "--self-test" in sys.argv:
            sys.exit(3)
        messagebox.showinfo(
            "WorldSync", "Exit the existing WorldSync tray agent first."
        )
        return
    if "--self-test" in sys.argv:
        try:
            smoke()
        except Exception:
            sys.exit(2)
        return
    if "--uninstall" in sys.argv:
        if messagebox.askyesno(
            "WorldSync",
            "Remove agent and pairing? Local saves, configuration and journal will remain.",
        ):
            uninstall()
        return
    if "--run" not in sys.argv or not config.exists():
        setup()
    tray()


if __name__ == "__main__":
    main()
