# WorldSync contract v2

The server uses web/contract.v2.json for required input types and request methods. The same file is served as /contract.v2.json. Send JSON over HTTPS with Authorization Bearer using the Supabase access token, or the paired agent token on agent routes. No session cookies are used. GET /api/config returns public Auth settings and the protocol version. POST /api/devices/redeem accepts the one-time code without a bearer. Pairing attempts are limited to eight per ten-minute window per user or request IP. Ensure the hosting proxy supplies a trustworthy client IP header.

GET /api/status returns only access and account ID while pending. Approved accounts receive state, revision, generation, host, address, port, players, progress, offer and eligible devices. Do not cache authenticated results. All paths below are relative to /api. Examples use illustrative IDs. Always use IDs returned by the current server.

~~~json
{"device":"e822fd15d9194abb99acbb1ba74cc827"}
~~~

POST sessions/claim with the owned device above. POST sessions/stop with {"generation":9}, sessions/transfer with {"generation":9,"target":"other-device-id"} or sessions/respond with {"generation":9,"accept":true}. A conflict requires a new GET status. Decline or expiration after 120 seconds cancels a proposal.

POST agent/poll returns either a null session or an assignment and policy. Use its exact session object for authenticated writes.

~~~json
{"session":{"id":"session-id","device":"device-id","generation":9,"base":15,"mode":"play"},"players":3,"progress":"Online"}
~~~

POST this body to agent/heartbeat. Acknowledge scoped commands through agent/ack with command, ok and optional output. agent/download issues a signed GET and manifest during startup. agent/online reports the reachable address. agent/saving signals final shutdown. agent/warn records unsupported snapshot behavior. agent/fail enters recovery.

Generate one random 32-character hexadecimal op per package. POST agent/init with session, op, final, bytes and sha. Use the returned size and received part numbers to resume. Request a part URL via agent/part with session, op and one-based part. PUT precisely the signed length directly to storage. Do not forward the agent token. POST agent/complete with session and op. Download the sealed object using the returned grant. Verify SHA-256 and extract into isolation. POST agent/verify with session, op and sha, then poll agent/result with op until done or failed. In restore mode the assigned admin device uses agent/restore with session to receive before and source grants. Repeated completion of a committed op returns its original revision. Refresh the session base after a live publication. SHA-256 is checked by the backend, independent of multipart ETags.

GET admin/view returns membership, devices, policy, commands, revision history, pending uploads and activity. Example admin/restore body is {"revision":12,"confirm":"REVISION 12","sure":true}. The same confirmation applies to delete. Recovery additionally requires generation and retry. Admin console input is limited to one allowlisted BDS command. Example admin/console body is {"generation":9,"line":"list"}. Settings use the complete settings object returned by admin/view. Device and membership actions take target and status. Revocation also requires sure set to true.

Errors include code, message and requestId. 401 AUTH indicates missing identity, 403 DENIED indicates a permission failure, 409 CONFLICT requires refreshing status, 422 INVALID indicates incorrect input, 429 RATE requires backoff, and 503 UNAVAILABLE indicates an unavailable dependency. Asynchronous package rejection is reported through the operation state and audit history. Never include tokens, signed URLs or raw world files in issue reports.

## Shared recovery

Approved accounts use GET backups/view for verified revision metadata and POST backups/download with a revision number for a temporary private download link. A link grant records the account, time and revision. Offline file use cannot be observed.

POST backups/restore accepts a revision, current master number in current, generation from status, confirm equal to REVISION followed by a space and the selected number, and sure set to true. Requires an idle world and the requesting user's online paired launcher. Only the selected archive can be published. The latest successful restore protects its former master against pruning and deletion until the next successful restore. Failed verification leaves the master unchanged.

Admins see the latest 200 backup events under Backups. Only admins can delete eligible archives or resolve an uncertain play session. A failed cache check reported during startup before an online address or upload exists releases the play lock. Failures after play still require recovery review.
