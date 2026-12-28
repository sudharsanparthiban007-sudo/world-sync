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
