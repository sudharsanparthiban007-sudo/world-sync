from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from agent.native import profiles, worlds

with TemporaryDirectory() as temp, patch.dict("os.environ", APPDATA=temp, LOCALAPPDATA=temp):
    root = Path(temp)
    assert profiles() == []
    legacy = root / "Packages/Microsoft.MinecraftUWP_8wekyb3d8bbwe/LocalState/games/com.mojang/minecraftWorlds"
    legacy.mkdir(parents=True)
    assert worlds() == legacy
    users = root / "Minecraft Bedrock/Users"
    (users / "Shared/games/com.mojang/minecraftWorlds").mkdir(parents=True)
    assert not profiles()
    (users / "123").mkdir()
    other = users / "player-A/games/com.mojang/minecraftWorlds"
    other.mkdir(parents=True)
    assert worlds() == other
    first = users / "123/games/com.mojang/minecraftWorlds"
    first.parent.mkdir(parents=True)
    assert profiles() == [first, other]
    try:
        worlds()
    except ValueError:
        pass
    else:
        raise AssertionError("auto-selected an ambiguous profile")
    assert not first.exists()
print("PASS missing, legacy, Shared, incomplete, named and multiple profiles")

# Exercise the actual form without touching credentials, startup or the network.
import json
import setup_agent as app

with TemporaryDirectory() as temp, patch.dict("os.environ", APPDATA=temp, LOCALAPPDATA=temp):
    folder = Path(temp) / "Minecraft Bedrock/Users/123/games/com.mojang/minecraftWorlds"
    folder.mkdir(parents=True)
    window = app.tk.Tk()
    window.withdraw()
    config = Path(temp) / "agent.json"

    def submit_form():
        panel = window.winfo_children()[0]
        entries = [w for row in panel.winfo_children() for w in row.winfo_children()
                   if type(w) is app.ttk.Entry]
        entries[1].insert(0, "123456")
        panel.winfo_children()[-1].invoke()

    with (
        patch.object(app.tk, "Tk", return_value=window),
        patch.object(window, "mainloop", submit_form),
        patch.object(app, "home", Path(temp)),
        patch.object(app, "config", config),
        patch.object(app, "request", return_value={"token": "test"}) as redeem,
        patch.object(app, "save") as save,
        patch.object(app, "install"),
        patch.object(app, "startup"),
        patch.object(app.messagebox, "showerror") as error,
    ):
        app.setup()
        error.assert_not_called()
        redeem.assert_called_once()
        save.assert_called_once_with("test")
        cfg = json.loads(config.read_text())
        assert cfg["native"] and Path(cfg["worlds"]) == folder.resolve()
print("PASS native pairing without a dedicated server")
