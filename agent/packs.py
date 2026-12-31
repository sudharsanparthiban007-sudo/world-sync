"""Apply standalone Bedrock resource packs only to disposable world copies."""
import base64
import json
import shutil
import stat
import uuid
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from .world import safe, sha, unpack


class PackError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise PackError(message)


def install(archive, root, packs, remove=""):
    active = root / "world_resource_packs.json"
    entries = json.loads(active.read_text(encoding="utf-8-sig")) if active.exists() else []
    require(isinstance(entries, list), "Invalid world resource pack list.")
    packs = list(packs)
    previous_required = packs[0]["originalRequired"] if packs else None
    if remove:
        pid = str(uuid.UUID(remove))
        require(any(p["id"] == pid for p in packs), "Pack is not managed by WorldSync.")
    else:
        with zipfile.ZipFile(archive) as z:
            files = {}
            seen = set()
            require(len(z.infolist()) <= 12000 and sum(i.file_size for i in z.infolist()) <= 160*1024**2,
                    "Pack exceeds 12,000 entries or 160 MiB unpacked.")
            for item in z.infolist():
                name = item.orig_filename
                key = safe(name.removesuffix("/"))
                require(item.filename == name and key not in seen and not item.flag_bits & 1
                        and not item.external_attr & 1024 and stat.S_IFMT(item.external_attr >> 16)
                        in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG), "Unsafe or duplicate entry.")
                seen.add(key)
                if not item.is_dir():
                    files[name] = item
            manifests = [f for f in files if f.split("/")[-1] == "manifest.json"]
            require(len(manifests) == 1, "Upload one Bedrock resource pack with manifest.json.")
            manifest = manifests[0]
            prefix = manifest[:-len("manifest.json")]
            require(files[manifest].file_size <= 262144, "Manifest too large.")
            obj = json.loads(z.read(manifest).decode("utf-8-sig"))
            header = obj["header"]
            pid = str(uuid.UUID(header["uuid"]))
            version = header["version"]
            if isinstance(version, str):
                version = [int(x) for x in version.split(".")]
            require(isinstance(version, list) and len(version) == 3 and
                    all(type(x) is int and 0 <= x <= 65535 for x in version), "Invalid pack version.")
            require(obj.get("format_version") in (1, 2, 3) and obj.get("modules") and
                    all(m.get("type") == "resources" for m in obj["modules"]),
                    "Only Bedrock resource packs are supported. No scripts or behavior packs.")
            ids = [str(uuid.UUID(m["uuid"])) for m in obj["modules"]] + [pid]
            require(len(set(ids)) == len(ids), "Duplicate module ID.")
            require(not obj.get("dependencies"), "Use a standalone pack without dependencies.")
            name = header["name"]
            require(isinstance(name, str) and name.strip(), "Missing pack name.")
            existing = next((p for p in packs if p["id"] == pid), None)
            if existing:
                require(version > existing["version"], "Increase the manifest version before replacing a pack.")
            else:
                require(not any(str(x["pack_id"]).lower() == pid for x in entries),
                        "That pack is already present outside WorldSync.")
            require(any(f.startswith(prefix) and f != manifest for f in files), "Pack has no assets.")
            for f in files:
                require(f.startswith(prefix) and Path(f).name != "LOCK" and Path(f).suffix.lower() not in {
                    ".exe",".dll",".bat",".cmd",".com",".ps1",".vbs",".js",".mjs",".lnk",".msi",".url",".scr",".jar",".mcpack",".zip"
                }, "Pack contains unsupported files or folders.")
    folder = root / "resource_packs" / ("ws_" + uuid.UUID(pid).hex)
    if folder.exists():
        require(any(p["id"] == pid for p in packs), "Resource folder already in use.")
        shutil.rmtree(folder)
    entries = [x for x in entries if str(x["pack_id"]).lower() != pid]
    packs = [p for p in packs if p["id"] != pid]
    if not remove:
        with zipfile.ZipFile(archive) as z:
            for f in files:
                dest = folder / f[len(prefix):]
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(f) as src, dest.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        entries.insert(0, dict(pack_id=pid, version=version))
        packs.insert(0, dict(id=pid, name=name[:100], version=version))
    level = root / "level.dat"
    raw = bytearray(level.read_bytes())
    marker = b"\x01\x14\x00texturePacksRequired"
    require(raw.count(marker) == 1, "Unsupported world resource settings.")
    pos = raw.index(marker) + len(marker)
    original = previous_required if previous_required is not None else raw[pos]
    for entry in packs:
        entry["originalRequired"] = original
    raw[pos] = 1 if packs else original
    level.write_bytes(raw)
    active.write_text(json.dumps(entries), encoding="utf8")
    return packs


def apply(host, session):
    grant = host.scoped("pack")
    with TemporaryDirectory(dir=host.data) as tmp:
        tmp = Path(tmp)
        host.status = "Checking resource pack"
        archive = tmp / "upload.mcpack"
        if not grant["remove"]:
            with archive.open("xb") as dst:
                for i in range(grant["parts"]):
                    host.guard()
                    dst.write(base64.b64decode(host.scoped("pack", part=i)["data"], validate=True))
            require(sha(archive) == grant["digest"], "Pack checksum mismatch.")
        host.status = "Preparing a copy of the current world"
        world = tmp / "check"
        source = grant["world"]
        for path in host.data.glob("*.zip"):
            if path.stat().st_size == source["bytes"] and sha(path) == source["sha"]:
                unpack(path, world, source["sha"])
                break
        else:
            host.readback(source, tmp / "source")
            world = tmp / "source/check"
        host.guard()
        updated = install(archive, world, grant["packs"], grant["remove"])
        require(len(json.dumps(updated)) < 45000, "Pack list too large. Remove an existing pack first.")
        host.save(dict(base=session["base"], native=True, packList=updated), world, True)
