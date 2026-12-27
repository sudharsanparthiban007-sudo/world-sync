import os, subprocess, time, sys
from pathlib import Path
from cloud.store import *

base = Path("private/node_modules/@embedded-postgres/windows-x64/native/bin")
os.environ.update(
    DATABASE_URL="postgresql://dev:"
    + Path("private/dbpass").read_text().strip()
    + "@127.0.0.1:54982/postgres",
    ADMIN_USER_ID="owner",
    R2_REGION="us-east-1",
    R2_BUCKET="worlds",
    R2_ENDPOINT="http://127.0.0.1:54983",
    R2_ACCESS_KEY_ID="local",
    R2_SECRET_ACCESS_KEY="local",
)


@contextmanager
def database():
    import socket

    with socket.socket() as check:
        check.bind(("127.0.0.1", 54982))
    proc = subprocess.Popen(
        [base / "postgres.exe", "-D", "private/db", "-p", "54982", "-h", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                conn = psycopg.connect(os.environ["DATABASE_URL"])
                break
            except psycopg.Error:
                time.sleep(0.4)
        with conn:
            assert proc.poll() is None
            assert Path(conn.execute("show data_directory").fetchone()[0]).samefile(
                "private/db"
            )
            conn.execute("drop schema if exists worldsync cascade")
            conn.execute(Path("cloud/schema.sql").read_text(encoding="utf-8-sig"))
        yield
    finally:
        if proc.poll() == None:
            subprocess.run(
                [base / "pg_ctl.exe", "-D", "private/db", "stop"],
                stdout=subprocess.DEVNULL,
            )
