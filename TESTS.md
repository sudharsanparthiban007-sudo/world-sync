# Release evidence

Run from the source root on Windows x64 with Python 3.12 and Node installed. The commands below use the project virtual environment. The npm package files in tests/ pin the local PostgreSQL distribution and Playwright Core. Edge and a licensed BDS installation are external. Set the BDS fixture source path in tests/local.py and tests/e2e.py for another machine. No game client or player credential is included.

## Recreate the test environment

~~~powershell
New-Item -Type Directory private
python -m venv private/venv
. ./private/venv/Scripts/Activate.ps1
python -m pip install -r tests/requirements.lock
Copy-Item tests/package*.json private
npm.cmd ci --prefix private --ignore-scripts
[guid]::NewGuid().ToString() | Set-Content private/dbpass
& private/node_modules/@embedded-postgres/windows-x64/native/bin/initdb.exe -D private/db -U dev -E UTF8 -A scram-sha-256 --pwfile=private/dbpass
~~~

Use a fresh private directory for this initialization only. The database fixtures rebuild the worldsync schema inside that isolated test cluster on loopback. Never reuse a production data directory. Run tests serially. Local ports 54982–54984, 29646–29647 and 29824–29825 must be available.

| Result | Command | Observed evidence |
| --- | --- | --- |
| Passed | python inventory.py | Two distinct legacy folders copied and rehashed. No import or legacy start. |
| Passed | python -m tests.local | BDS 1.26.66.1 created a disposable world. Port collision and wrong build rejected. Hold/query/resume produced a stable file set. Clean restart found the gold block at 0,100,0. Wrong hash rejected. |
| Passed | python -m tests.archives | Nine rejection cases including traversal, drive and stream paths, links, duplicate names and expansion limits. |
| Passed | python -m tests.access | PostgreSQL race returned one 200 and one 409. Single-use codes, pending denial, revoked PC denial and all 11 admin routes checked for both members. |
| Passed | python -m tests.rls | Dedicated service could lock and write. Untrusted role could neither see rows nor update them despite table grants. |
| Passed | python -m tests.sync | HTTP multipart transfer and partial resume, replay, decline and accept, delayed host, failed target, recovery, mismatch, expiry, 13 revisions to 11 retained objects, master protection, valid and failed restore, idle snapshot. |
| Passed | python -m tests.e2e | Real BDS, Python host, HTTP API, PostgreSQL and local S3 service. First live snapshot committed revision 1, final shutdown revision 2, fresh session downloaded it and verified the test block, final shutdown revision 3. |
| Passed | node tests/ui.cjs | Headless Edge at 390 and 1280 pixels. Sign-in, claim and six admin views with isolated HTTP fixtures. No script errors or horizontal overflow on Play. |
| Passed | ./build.ps1 | Packaged one Windows x64 executable. A build-only environment may install agent/requirements.txt. |
| Passed | (Start-Process ./dist/WorldSyncSetup.exe -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru).ExitCode | Exit 0. Packaged Tk initialization, temporary Credential Manager entry, isolated install and repair, isolated registration and uninstall, pending SQLite record retained. |

PostgreSQL is real. Supabase identity verification is substituted only in test processes. Moto provides a loopback S3-compatible service for automated HTTP tests. The tests do not establish R2 interoperability or internet reachability. The installer smoke test uses temporary paths and registry keys. Interactive production installation, Windows sign-in startup, actual tray operation through a reboot, code signing, and removal of the currently executing installed binary on a clean VM remain untested.

## Remaining acceptance work

* Untested with real accounts and cloud services. Apply the runbook to a disposable Supabase project and private R2 bucket. Deploy the dashboard. Verify a second account cannot query the schema or list objects. Confirm email, pair and invalidate an agent, interrupt host verification and repeat interrupted transfers against R2.
* Untested with live players. Pair two separate Windows hosts, connect an Android client and Windows players using allowlisted accounts. Place distinct structures and items in all dimensions and record player coordinates and inventories. Decline a transfer, let another expire and then accept. Verify the prior server exits and the new host loads the exact accepted revision. Reconnect and compare every recorded item.
* Untested under sustained network failure, power loss, full disk and large real-world saves. Disconnect a running host, check the warning and shutdown before expiry, and verify an administrator can recover the local copy. Run through a full 30-minute automatic interval, then test rollback and retention under load.
* Untested from a second network or with 5–10 simultaneous players. Record TCP handshake success, UDP reachability, packet loss, reconnect downtime and host utilization. No remote-play, capacity or continuity guarantee is made.
