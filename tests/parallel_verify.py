"""Validate parallel archive hashing without contacting production."""
from unittest.mock import patch
import hashlib
import threading
import time
from cloud import worker


class Part:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        for start in range(0, len(self.data), size):
            yield self.data[start:start + size]


def run():
    data = [bytes([n]) * (16 * 1024**2) for n in range(2)] + [b"last"]
    expected = hashlib.sha256()
    for block in data:
        expected.update(block)
    u = {"relay": {"parts": ["a", "b", "c"]}, "bytes": sum(map(len, data))}
    gate = threading.Barrier(3, timeout=5)

    def fetch(url, params, **kwargs):
        i = params["chunk"]
        gate.wait()
        time.sleep((2-i)*0.03)
        return Part(data[i])

    with patch.object(worker, "read_url", return_value="unused"), patch.object(worker.requests, "get", fetch):
        assert worker.relay_checksum(u) == (u["bytes"], expected.hexdigest())
    with patch.object(worker, "read_url", return_value="unused"), patch.object(worker.requests, "get", return_value=Part(b"short")):
        try:
            worker.relay_checksum(u)
        except worker.requests.RequestException:
            pass
        else:
            raise AssertionError("Truncated part accepted")
    print("PASS concurrent retrieval, ordered SHA-256 and incomplete part rejection")


if __name__ == "__main__":
    run()
