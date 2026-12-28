"""Reuse exact compressed ZIP payloads. ZIP headers and metadata travel literally."""
import hashlib
import threading
import time
import os
import struct
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

PART = 16 * 1024**2
MIN = 32 * 1024
MAX = 580


def index(path):
    entries = []
    with zipfile.ZipFile(path) as z, path.open("rb") as f:
        for info in sorted(z.infolist(), key=lambda x: x.header_offset):
            if info.compress_size < MIN:
                continue
            f.seek(info.header_offset + 26)
            name, extra = struct.unpack("<HH", f.read(4))
            f.seek(name + extra, 1)
            remaining = info.compress_size
            while remaining:
                pos = f.tell()
                amount = min(remaining, PART)
                block = f.read(amount)
                if len(block) != amount:
                    raise ValueError("Truncated ZIP")
                entries.append([pos, amount, hashlib.sha256(block).hexdigest()])
                remaining -= amount
                if len(entries) > MAX:
                    return []
    return entries


def lookup(entries):
    return {(size, digest): start for start, size, digest in entries}


def plan(entries, basis, start, length):
    """Produce an ordered stream of literal (-1) or source file spans."""
    end = start + length
    spans = []
    cursor = start
    for pos, size, digest in entries:
        matching = basis.get((size, digest))
        left, right = max(start, pos), min(pos + size, end)
        if matching is None or left >= right:
            continue
        if cursor < left:
            spans.append([-1, left - cursor])
        spans.append([matching + left - pos, right - left])
        cursor = right
    if cursor < end:
        spans.append([-1, end - cursor])
    return spans


def encode(data, spans):
    # Signed int32 offset, uint32 length. Payloads over 450 MB use full sync.
    if len(spans) > 128 or all(offset < 0 for offset, _ in spans):
        return None
    result = bytearray(struct.pack(">I", len(spans)))
    pos = 0
    sources = set()
    for offset, count in spans:
        result.extend(struct.pack(">iI", offset, count))
        if offset == -1:
            result.extend(data[pos:pos+count])
        else:
            sources.update(range(offset // PART, (offset + count - 1) // PART + 1))
        pos += count
    if pos != len(data) or len(sources) > 3 or len(result) >= len(data):
        return None
    return bytes(result)


def rebuild(cache, target, grant, guard, progress=None):
    from .world import sha
    old = lookup(index(cache))
    total = grant["bytes"]
    plans = [plan(grant["blocks"], old, i, min(PART, total-i))
             for i in range(0, total, PART)]
    if not any(o >= 0 for spans in plans for o, _ in spans):
        return False

    needed = sum(count for spans in plans for offset, count in spans if offset < 0)
    received = [0] * len(plans)
    lock = threading.Lock()

    def report(n, count):
        if progress:
            with lock:
                received[n] = count
                progress(f"Downloading changes · {sum(received)/1e6:.1f} of {needed/1e6:.1f} MB")

    report(0, 0)

    def fetch(item):
        n, spans = item
        guard()
        ranges = []
        cursor = 0
        for offset, count in spans:
            if offset == -1:
                ranges.extend([cursor, count])
            cursor += count
        if len(ranges) > 256:
            raise ValueError("Too fragmented")
        payload = b""
        if ranges:
            params = {"part":n, "ranges":",".join(map(str, ranges))}
            expected = sum(ranges[1::2])
            for attempt in range(3):
                guard()
                payload = bytearray()
                try:
                    with requests.get(grant["url"], params=params, timeout=(10, 45), stream=True) as response:
                        response.raise_for_status()
                        for chunk in response.iter_content(128 * 1024):
                            guard()
                            payload.extend(chunk)
                            if len(payload) > expected:
                                raise ValueError("Oversized range")
                            report(n, len(payload))
                    if len(payload) != expected:
                        raise requests.ConnectionError("Incomplete part")
                    break
                except requests.RequestException as exc:
                    status = getattr(exc.response, "status_code", None)
                    if attempt == 2 or (status and status < 500 and status not in (408, 429)):
                        raise
                    report(n, 0)
                    time.sleep(2 ** attempt)
        with cache.open("rb") as src, tmp.open("r+b") as dst:
            dst.seek(n * PART)
            pos = 0
            for offset, count in spans:
                guard()
                if offset == -1:
                    data = payload[pos:pos+count]
                    pos += count
                else:
                    src.seek(offset)
                    data = src.read(count)
                if len(data) != count:
                    raise ValueError("Missing span")
                dst.write(data)
            if pos != len(payload):
                raise ValueError("Unexpected data")

    tmp = target.with_suffix(".partial")
    with tmp.open("xb") as f:
        f.truncate(total)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, enumerate(plans)))
        if progress:
            progress("Verifying rebuilt world")
        if sha(tmp) != grant["sha"]:
            raise ValueError("Reconstructed checksum mismatch")
        tmp.rename(target)
        return True
    finally:
        tmp.unlink(missing_ok=True)


def download(root, target, grant, guard, progress=None):
    if not grant.get("blocks"):
        return False
    candidates = list(root.glob("*.zip")) + list(root.glob("*/master.zip"))
    candidates.sort(key=lambda f: f.stat().st_mtime_ns, reverse=True)
    for cached in candidates[:3]:
        if cached == target or not cached.is_file():
            continue
        try:
            if rebuild(cached, target, grant, guard, progress):
                return True
        except (zipfile.BadZipFile, OSError, ValueError, struct.error):
            guard()
    return False
