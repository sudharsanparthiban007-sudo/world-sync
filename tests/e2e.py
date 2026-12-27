from .sync import *
from agent.client import Host
import uvicorn, threading


def scenario():
    r2().create_bucket(Bucket=bucket())
    (d, k), _, _ = setup()
    with transaction() as (w, c, t):
        w["settings"].update(port=29824, viewDistance=6)
    base = Path(tempfile.mkdtemp(dir="private")).resolve()
    cfg = dict(
        url="http://127.0.0.1:54984",
        data=str(base),
        bds="C:/MinecraftSMP/Server",
        address="127.0.0.1",
    )
    host = Host(cfg, k)
    server = uvicorn.Server(
        uvicorn.Config(api.app, host="127.0.0.1", port=54984, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()

    h = threading.Thread(target=host.run, daemon=True)
    h.start()

    def wait_for(state, rev=None):
        last = None
        for i in range(150):
            status = call("owner", "status")
            if last != (status["state"], host.status):
                last = (status["state"], host.status)
                print(*last, status["revision"])
            if status["state"] == state and (rev == None or rev == status["revision"]):
                return
            assert status["state"] != "Recovery required"
            time.sleep(1)
        raise TimeoutError(state)

    try:
        time.sleep(4)
        for gen in (1, 2):
            call("owner", "sessions/claim", device=d)
            wait_for("Online")
            b = host.server
            b.send("tickingarea add circle 0 80 0 2 probe")
            time.sleep(4)
            if gen == 1:
                b.send("setblock 0 100 0 gold_block")
                b.wait("Block placed", 10)
                call("owner", "admin/snapshot", generation=gen)
                wait_for("Online", 1)
                time.sleep(5)
            else:
                b.send("testforblock 0 100 0 gold_block")
                b.wait("Successfully found", 10)
            call("owner", "sessions/stop", generation=gen)
            wait_for("Idle", gen + 1)
            time.sleep(5)
        print(
            "PASS new world, snapshot, final sync, new folder rejoin and block persistence"
        )
    finally:
        host.quit.set()
        host.retry.set()
        h.join(90)
        server.should_exit = True


if __name__ == "__main__":
    srv = ThreadedMotoServer(ip_address="127.0.0.1", port=54983, verbose=False)
    srv.start()
    try:
        with database():
            scenario()
    finally:
        srv.stop()
