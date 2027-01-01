from .db import *
from cloud import api
from fastapi.testclient import TestClient
from concurrent.futures import ThreadPoolExecutor

api.verify = lambda token: token
client = TestClient(api.app)


def call(user, path, expected=200, **body):
    h = {"Authorization": "Bearer " + user} if user else {}
    r = (
        client.get("/api/" + path, headers=h)
        if path in ("status", "admin/view", "backups/view")
        else client.post("/api/" + path, json=body, headers=h)
    )
    assert r.status_code == expected, (path, r.status_code, r.json().get("message"))
    return r.json()


def pair(user):
    code = call(user, "devices/pair")["code"]
    token = call("", "devices/redeem", code=code, name=user)["token"]
    call("", "devices/redeem", 403, code=code, name=user)
    return token.split(".")[1], token


def setup():
    call("", "status", 401)
    call("owner", "status")
    for who in ["alice", "bob"]:
        assert call(who, "status")["access"] == "pending"
        call(who, "devices/pair", 403)
        call("owner", "admin/member", target=who, status="approved")
    return [pair(who) for who in ("owner", "alice", "bob")]


if __name__ == "__main__":
    with database():
        pcs = setup()
        for d, k in pcs:
            call(k, "agent/poll")
        with transaction() as (w, c, t):
            w["rev"] = 1

        def claim(pair):
            who, (d, k) = pair
            return client.post(
                "/api/sessions/claim",
                headers={"Authorization": "Bearer " + who},
                json={"device": d},
            ).status_code

        assert sorted(
            ThreadPoolExecutor(2).map(claim, zip(["alice", "bob"], pcs[1:]))
        ) == [200, 409]
        for who in ["alice", "bob"]:
            for path in "view member device settings console snapshot stop download restore delete recover".split():
                call(who, "admin/" + path, 403)
            call(who, "agent/download", 403)
        call("owner", "admin/device", target=pcs[1][0], status="revoked", sure=True)
        call(pcs[1][1], "agent/poll", 403)
        print("PASS pending, pairing, two-claim race, admin isolation, revoked device")
