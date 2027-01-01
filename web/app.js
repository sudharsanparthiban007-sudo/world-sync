"use strict";
const $ = (id) => document.getElementById(id);
const esc = (x) =>
  String(x ?? "Unknown").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const btn = (text, act, key = "", cls = "") =>
  `<button class="${cls}" data-act="${act}" data-key="${esc(key)}">${esc(text)}</button>`;
const date = (t) => (t ? new Date(t * 1000).toLocaleString() : "Unknown");
const note = (text) => ($("note").textContent = text);
const pre = (x) =>
  `<pre>${esc(typeof x === "string" ? x : JSON.stringify(x, null, 2))}</pre>`;
let conf,
  auth = JSON.parse(sessionStorage.getItem("auth") || "null"),
  s,
  a,
  busy = false,
  refreshing = false;
let page = () => location.hash.slice(1) || "Play";
function saveAuth(v) {
  auth = v && {
    access_token: v.access_token,
    refresh_token: v.refresh_token,
    expires_at: v.expires_at || Math.floor(Date.now() / 1000) + v.expires_in,
  };
  sessionStorage.setItem("auth", JSON.stringify(auth));
}
async function login(path, data) {
  if (!conf.url || !conf.key)
    throw Error("Connect Supabase in the server environment first.");
  const r = await fetch(conf.url + "/auth/v1/" + path, {
    method: "POST",
    headers: { apikey: conf.key, "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const v = await r.json();
  if (!r.ok)
    throw Error(v.msg || v.message || v.error_description || "Sign in failed");
  return v;
}
async function api(path, body) {
  if (auth.expires_at < Date.now() / 1000 + 45) {
    try {
      saveAuth(
        await login("token?grant_type=refresh_token", {
          refresh_token: auth.refresh_token,
        }),
      );
    } catch (e) {
      saveAuth(null);
      throw e;
    }
  }
  const r = await fetch("/api/" + path, {
    method: body ? "POST" : "GET",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + auth.access_token,
    },
    body: JSON.stringify(body),
  });
  const v = await r.json();
  if (r.status === 401) saveAuth(null);
  if (!r.ok) throw Error(v.message + " · " + v.requestId.slice(0, 8));
  return v;
}
function ask(title, html, ok = "Continue") {
  $("heading").textContent = title;
  $("fields").innerHTML = html;
  $("ok").textContent = ok;
  $("dialog").returnValue = "";
  $("dialog").showModal();
  return new Promise(
    (resolve) =>
      ($("dialog").onclose = () =>
        resolve(
          $("dialog").returnValue === "ok"
            ? Object.fromEntries(
                new FormData($("dialog").querySelector("form")),
              )
            : null,
        )),
  );
}
const input = (label, name, value = "") =>
  `<label>${esc(label)}<input required name="${name}" value="${esc(value)}"></label>`;
function choose(devices, title) {
  if (!devices.length)
    throw Error(
      "No eligible PC is online. Start the Windows tray agent and retry.",
    );
  return ask(
    title,
    `<label>Available PC<select name="id">${devices.map((x) => `<option value="${esc(x.id)}">${esc(x.player && x.player !== x.name ? x.player + " · " + x.name : x.name)} · ${x.id.slice(0, 6)}</option>`).join("")}</select></label>`,
  );
}
function play() {
  const mine = s.devices.filter((x) => x.mine);
  const idle = s.state === "Idle",
    online = ["Online", "Transferring"].includes(s.state);
  let actions = "";
  if (idle && mine.some(x => x.online && !x.playerIssue) && conf.storage !== false && (s.revision || s.admin))
    actions += btn(
      s.revision ? "Start Playing" : "Create new world",
      "start",
      "",
      "green",
    );
  if (online) actions += btn("How to join", "join", "", "green");
  if (online && s.mine)
    actions +=
      btn(s.address === "xbox.friends" ? "Request save after exit" : "Stop and sync", "stop") +
      (s.state === "Online" ? btn("Transfer host", "transfer") : "");
  if (s.state === "Recovery required" && s.admin)
    actions += btn("Review recovery", "review", "", "green");
  let invite =
    s.offer &&
    s.state === "Transferring" &&
    mine.find((x) => x.id === s.offer.target);
  const message =
    s.reason ||
    (s.state === "Starting" && s.mine && "Keep Minecraft closed while WorldSync prepares your world. It will open automatically.") ||
    (idle && mine.length > 0 && !mine.some(x => x.online && !x.playerIssue) &&
      (mine.find(x => x.online && x.playerIssue)?.playerIssue || "Start the WorldSync launcher on your paired PC.")) ||
    (idle && conf.storage === false && "Private storage is pending. You can pair your PC now and start hosting once storage is ready.") ||
    (!s.revision && idle
      ? "The admin can start a fresh world on a paired PC."
      : idle
        ? "Close Minecraft first, then click Start Playing. WorldSync opens Minecraft when your world is ready. Choose Play → Worlds → WorldSync - Friends SMP."
        : s.state === "Transferring"
          ? "Waiting for acceptance until " + date(s.offer.until)
          : online
            ? "Open WorldSync - Friends SMP in Minecraft. Invite Xbox friends from the pause menu. Use Save & Quit to sync."
            : "Keep the host running. Use Retry sync in the tray if progress stalls.");
  return `<section class="hero"><div class="badge">${esc(s.state)}</div><h1>${esc(s.name)}</h1><p>${esc(message)}</p><footer>${actions}</footer></section>
 ${invite ? `<section><h2>Host on ${esc(invite.name)}?</h2><p>The current host will save and stop first.</p>${btn("Accept", "accept", "", "green")} ${btn("Decline", "decline")}</section>` : ""}
 <section><dl>${[
   ["Host", s.host || (idle ? "None" : "Unknown")],
   ["Players", s.players ?? "Unknown"],
   ["Revision", s.revision ? "#" + s.revision : "None"],
   ["Last sync", date(s.synced)],
 ]
   .map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`)
   .join("")}</dl>
 ${s.progress ? `<p>${esc(s.progress)}</p>` : ""}
 ${s.address === "xbox.friends" ? "<p>Xbox friends multiplayer · Save &amp; Quit in Minecraft, then wait for Idle.</p>" : s.address ? `<div class="row"><div><small>Join address</small><h2>${esc(s.address || "Unavailable")} · UDP ${s.port}</h2></div>${s.address ? btn("Copy address", "copy") : ""}</div>` : ""}</section>
 <section><div class="row"><h2>Your Windows PCs</h2>${btn("Pair a PC", "pair", "", mine.length ? "" : "green")}</div>
 <p><a href="https://github.com/sudharsanparthiban007-sudo/world-sync/releases/download/v2.4.0/WorldSyncSetup-v2.4.0.exe">Download Windows launcher v2.4.0</a> · <a href="https://github.com/sudharsanparthiban007-sudo/world-sync/releases/download/v2.4.0/SHA256SUMS.txt">SHA-256</a></p>
 <p>WorldSync matches the last Xbox account saved by Minecraft for Windows. Use the same account when playing. The installer is unsigned.</p>
 ${mine.map((x) => `<p>${esc(x.name)} · ${x.online ? esc(x.playerIssue || "Available") : "Offline"}</p>`).join("") || "<p>Pair a trusted PC to host. Joining requires only Minecraft.</p>"}<p>Your display name · ${esc(s.profileName || "Not set")}</p>${btn("Edit display name", "profile")}</section>`;
}
function workspace(tab) {
  const cards = (obj, fn) =>
    Object.entries(obj)
      .map(([k, v]) => `<article>${fn(k, v)}</article>`)
      .join("") || "<p>No entries yet.</p>";
  let html = `<h2>${tab}</h2>`;
  if (tab === "Members" || tab === "Devices") {
    const people = tab === "Members";
    html += cards(
      people ? a.members : a.devices,
      (
        k,
        v,
      ) => `<strong>${esc(v.name)}</strong> · ${esc(v.role || a.members[v.owner]?.name)} · ${v.status}<p>${esc(k)} ${people ? "" : date(v.seen)}</p>
  ${people && a.playerLinks && v.status === "approved" ? `<p>Bedrock player · ${esc(a.roster[a.playerLinks[k]] || "Not linked")}</p>${btn("Link inventory", "linkPlayer", k)}` : ""}
  ${
    v.status !== "revoked" && k !== s.id
      ? ["approved", "suspended", "revoked"]
          .filter((st) => st !== v.status)
          .map((st) =>
            btn(
              { approved: "Approve", suspended: "Suspend", revoked: "Revoke" }[
                st
              ],
              st,
              k,
              st === "revoked" ? "danger" : "",
            ),
          )
          .join(" ")
      : ""
  }`,
    );
  }
  if (tab === "Packs") {
    const ready = s.state === "Idle" && s.revision && a.packReady;
    const status = s.state !== "Idle" ? (s.progress || "Wait for the world to be idle.")
      : !s.revision ? "Save your world first."
      : !a.packReady ? "Open your paired admin launcher (v2.4.0 or later). The installer is on Play."
      : "Ready for changes";
    html = `<h2>Resource packs</h2><article>
      <div class="row"><strong>${esc(status)}</strong>${ready ? btn("Upload pack", "addpack", "", "green") : ""}</div>
      <p>Upload one standalone Bedrock .mcpack or .zip up to 32 MiB. To update a pack, upload a higher version.</p>
      <p>Each change creates a new world backup. Every host gets the packs with the world. Guests may need to accept a download to join.</p>
      ${s.reason ? esc(s.reason) : ""}</article><h3>Shared packs · Revision #${s.revision}</h3>`;
    html += (a.packs || []).map(pack => `<article class="row"><strong>${esc(pack.name)}</strong>
      <span>v${esc(pack.version.join("."))}</span>${ready ? btn("Remove", "delpack", pack.id) : ""}</article>`).join("")
      || "<p>No packs added through WorldSync yet.</p>";
  }
  if (tab === "Backups") {
    if (s.admin) {
      const actions = {
        "backups/download":"Download link issued", "admin/download":"Download link issued",
        "backups/restore":"Restore requested", "admin/restore":"Restore requested",
        "restore published":"Restored", "admin/delete":"Deletion requested",
        "admin/recover":"Recovery action",
      };
      html += `<details id="backup-log"><summary>Backup activity · Admin only</summary>
        <p>Latest 200 events in your local time. Download links are logged when issued. Files opened offline cannot be tracked.</p>
        ${(a.backupEvents || []).map(([user,action,n,result,when]) => {
          const who = a.members[user]?.name || user;
          return `<article><strong>${esc(who)}</strong> · ${esc(actions[action] || action)} · ${/^\d+$/.test(n) ? "#" : ""}${esc(n)}
            <p>${esc(date(when))} · ${esc(result)}</p><small>Account ${esc(user)}</small></article>`;
        }).join("") || "<p>No backup activity yet.</p>"}</details>`;
    }
    if (s.admin && s.state === "Recovery required")
      html += `<article><h3>Recovery required</h3><p>Committed revision ${s.revision}. Check the previous PC first. Discarding pending changes can lose all progress since the last sync.</p>${pre(a.recovery)}${pre(a.uploads)}${btn("Retry local save", "retry")} ${btn("Fence and use committed world", "fence", "", "danger")}</article>`;
    if (s.admin && ((s.state === "Online" && s.address !== "xbox.friends") || (s.state === "Idle" && s.revision)))
      html += btn("Create snapshot", "snapshot");
    html += `<p>Downloads contain the shared world and player data. Keep them private. Downloads and restores are logged for admins.</p>
      <p>To restore, open your paired launcher. This changes the world for everyone. The previous world stays protected until the next successful restore.</p>`;
    if (a.rollback) html += `<article>Protected rollback · #${a.rollback}</article>`;
    if (s.reason) html += `<p>${esc(s.reason)}</p>`;
    if (s.state !== "Idle") html += "<p>Wait for Idle before restoring or removing a backup.</p>";
    html += Object.entries(a.history)
      .reverse()
      .filter(([, r]) => r.status !== "deleted")
      .map(
        ([
          n,
          r,
        ]) => `<article><strong>#${n} ${+n === s.revision ? "· Master" : ""}${r.pin ? " · Pinned · " + esc(r.pin) : ""}</strong> · ${date(r.time)} · ${(r.bytes / 1048576).toFixed(2)} MiB · ${r.status}
  ${r.source ? `<p>Restored from #${r.source}${s.admin ? " by "+esc(a.members[r.actor]?.name || r.actor) : ""}</p>` : ""}
  <details><summary>Integrity and manifest</summary>${pre(r)}</details><footer>${r.status === "verified" ? btn("Download", "download", n) : ""}${s.state === "Idle" && r.status === "verified" && +n !== s.revision ? btn("Restore", "restore", n) + (!s.admin || r.pin || +n === a.rollback ? "" : btn("Remove", "delete", n, "danger")) : ""}</footer></article>`,
      )
      .join("");
  }
  if (tab === "Settings")
    html += `<p>Dedicated server settings only. For native play, manage friends and multiplayer in Minecraft. Change ports and capacity while idle. Rules accept boolean values.</p>${pre(a.settings)}${btn("Edit policy", "settings", "", "green")}`;
  if (tab === "Console")
    html += `<p>Send a Bedrock command such as list, say or kick. Results appear below.</p>${btn("Run command", "console", "", "green")} ${btn("Emergency stop", "force", "", "danger")}`;
  if (tab === "Activity")
    html += a.events
      .map(
        ([actor, action, target, result, time]) =>
          `<article><small>${esc(time)}</small><br>${esc(actor)} · ${esc(action)} · ${esc(target)} · ${esc(result)}</article>`,
      )
      .join("");
  if (s.admin && ["Console", "Settings", "Backups"].includes(tab))
    html +=
      "<h3>Agent commands</h3>" +
      cards(
        Object.fromEntries(Object.entries(a.commands).slice(-30)),
        (_, v) => esc(v.action) + " · " + esc(v.status) + pre(v.output || ""),
      );
  return "<section>" + html + "</section>";
}
async function refresh() {
  if (refreshing || busy || $("dialog").open) return;
  refreshing = true;
  try {
    if (!conf) conf = await (await fetch("/api/config")).json();
    if (!auth) {
      $("nav").innerHTML = $("who").innerHTML = "";
      $("view").dataset.html = "";
      if (!$("email"))
        $("view").innerHTML =
          `<section class="login"><small>Minecraft Bedrock</small><h1>Welcome back</h1><p>Sign in to your shared survival world.</p><form id="signin"><label>Email<input id="email" type="email" autocomplete="email" required></label><label>Password<input id="password" type="password" autocomplete="current-password" required></label><footer><button class="green">Sign in</button><button type="button" data-act="signup">Request access</button></footer></form></section>`;
      if (!conf.url)
        note(
          "Setup required. Connect Supabase before signing in.",
        );
      if (conf.url && conf.storage === false && !$("note").textContent)
        note("Sign-in is available. The owner is still connecting world storage.");
      return;
    }
    s = await api("status");
    $("who").innerHTML =
      (s.admin ? "Admin" : "Member") + btn("Sign out", "logout");
    if (s.access !== "approved") {
      $("nav").innerHTML = "";
      $("view").dataset.html = "";
      $("view").innerHTML =
        `<section><h2>Access ${esc(s.access)}</h2><p>Share your account ID with the admin for approval.</p>${pre(s.id)}</section>`;
      return;
    }
    let pages = s.admin
      ? [
          "Play",
          "Members",
          "Devices",
          "Backups",
          "Packs",
          "Settings",
          ...(s.address === "xbox.friends" ? [] : ["Console"]),
          "Activity",
        ]
      : ["Play", "Backups"];
    let tab = pages.includes(page()) ? page() : "Play";
    if (tab !== "Play") a = await api(s.admin ? "admin/view" : "backups/view");
    $("nav").innerHTML = pages
      .map(
        (x) => `<a class="${x === tab ? "active" : ""}" href="#${x}">${x}</a>`,
      )
      .join("");
    let html = tab === "Play" ? play() : workspace(tab);
    if (!busy && $("view").dataset.html !== html) {
      $("view").innerHTML = html;
      $("view").dataset.html = html;
    }
  } catch (e) {
    note(e.message);
  } finally {
    refreshing = false;
  }
}
async function act(action, key) {
  const generation = s?.generation;
  const admin = (path, body = {}) =>
    api("admin/" + path, { generation, ...body });
  if (action === "addpack" || action === "delpack") {
    const job = { revision: s.revision, batch: crypto.randomUUID().replaceAll("-", "") };
    let parts = 0, digest = "", remove = "";
    if (action === "delpack") {
      if (!confirm("Remove this resource pack for every host?")) return;
      remove = key;
    } else {
      const form = await ask("Upload resource pack",
        '<label>Bedrock resource pack<input required type="file" name="pack" accept=".mcpack,.zip"></label>', "Upload");
      if (!form) return;
      if (!form.pack.size || form.pack.size > 32 * 1048576) throw Error("Choose a nonempty pack up to 32 MiB.");
      const bytes = new Uint8Array(await form.pack.arrayBuffer());
      digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
        x => x.toString(16).padStart(2, "0")).join("");
      const size = 2097152;
      for (let i = 0; i < bytes.length; i += size) {
        note(`Uploading part ${parts + 1} of ${Math.ceil(bytes.length / size)}…`);
        const chunk = bytes.subarray(i, i + size);
        let data = "";
        for (let j = 0; j < chunk.length; j += 16384)
          data += String.fromCharCode(...chunk.subarray(j, j + 16384));
        await admin("pack-part", { ...job, part: parts++, data: btoa(data) });
      }
    }
    await admin("pack-apply", { ...job, parts, digest, remove });
    note("Change submitted. Keep your launcher open until the revision updates.");
    return;
  }
  if (action === "signin" || action === "signup") {
    const data = { email: $("email").value, password: $("password").value };
    const result = await login(
      action === "signin" ? "token?grant_type=password" : "signup",
      data,
    );
    if (result.access_token) saveAuth(result);
    else note("Check your email, then sign in to request approval.");
  } else if (action === "logout") {
    saveAuth(null);
    $("view").dataset.html = "";
    location.hash = "";
  } else if (action === "pair") {
    if (
      !confirm(
        "Only pair trusted PCs. Anyone controlling the host can copy or edit the world. Continue?",
      )
    )
      return;
    let { code } = await api("devices/pair", {});
    await ask(
      "Pair a Windows PC",
      `<p>Enter this dashboard address and code in WorldSync Setup within five minutes.</p>${pre(location.origin)}<h2>${esc(code)}</h2>`,
      "Done",
    );
  } else if (action === "linkPlayer") {
    const revision = s.revision;
    const current = a.playerLinks[key];
    const options = Object.entries(a.roster)
      .filter(([id]) => id === current || !Object.values(a.playerLinks).includes(id))
      .map(([id, label]) => `<option value="${esc(id)}" ${id === current ? "selected" : ""}>${esc(label)}</option>`).join("");
    const data = await ask("Link " + a.members[key].name,
      `<p>Choose the record from when this person joined as an Xbox guest. Check XP and coordinates with them first. If unsure, cancel. New players must join once as a guest and wait for the host to sync.</p>
       <label>Bedrock guest record<select name="player" style="max-width:100%"><option value="">Unlinked</option>${options}</select></label>
       <p>Hosting uses this record. The old shared inventory is archived separately on the first protected save.</p>`);
    if (data && data.player !== (current || "") && confirm("Confirm this inventory link for " + a.members[key].name + "?"))
      await admin("player", {target:key, revision, player:data.player});
  } else if (action === "profile") {
    let data = await ask("WorldSync profile", input("Display name shown to friends", "name", s.profileName || ""));
    if (data) await api("profile", data);
  } else if (action === "join")
    await ask(
      "Join with Bedrock",
      s.address === "xbox.friends" ? "<p>Sign in to Xbox, add the host as a friend, and accept their Minecraft invitation or join through Play → Friends. No server IP required.</p>" : `<p>Open Play → Servers → Add server. Enter ${esc(s.address)} and port ${s.port}. Save and join with an allowlisted Microsoft account. Use the same account after a transfer.</p>`,
      "Done",
    );
  else if (action === "copy") {
    await navigator.clipboard.writeText(s.address);
    note("Address copied");
  } else if (action === "review") location.hash = "Backups";
  else if (action === "start" || action === "transfer") {
    let start = action === "start";
    let available = s.devices.filter((x) => x.online && !x.playerIssue && x.mine);
    let choice = start && available.length === 1 ? available[0] : await choose(
      s.devices.filter((x) => x.online && !x.playerIssue && (start ? x.mine : x.id !== s.active)),
      start ? "Choose your host" : "Transfer to a friend",
    );
    if (choice)
      await api("sessions/" + (start ? "claim" : "transfer"), {
        generation,
        [start ? "device" : "target"]: choice.id,
      });
  } else if (action === "stop") await api("sessions/stop", { generation });
  else if (["accept", "decline"].includes(action))
    await api("sessions/respond", { generation, accept: action === "accept" });
  else if (["approved", "suspended", "revoked"].includes(action)) {
    if (action === "revoked" && !confirm("Permanently revoke " + key + "?"))
      return;
    await admin(page() === "Members" ? "member" : "device", {
      target: key,
      status: action,
      sure: true,
    });
  } else if (action === "download")
    location.assign((await api("backups/download", { revision: +key })).url);
  else if (action === "restore") {
    const current = s.revision, revision = Number(key);
    const typed = prompt(`Type REVISION ${revision} to replace #${current} for everyone. #${current} will become the protected rollback.`);
    if (typed === "REVISION " + revision && confirm(`Restore #${revision} for everyone now?`)) {
      await api("backups/restore", { generation, current, revision, confirm:typed, sure:true });
      note("Restore requested. Keep your launcher open until verification finishes.");
    }
  } else if (["delete", "retry", "fence"].includes(action)) {
    let revision = key ? Number(key) : s.revision;
    let typed = prompt(
      "Type REVISION " +
        revision +
        " to " +
        action +
        ". Unsynced progress may be lost.",
    );
    if (
      typed === "REVISION " + revision &&
      confirm("Confirm " + action + " for revision " + revision + "?")
    )
      await admin(key ? action : "recover", {
        revision,
        confirm: typed,
        sure: true,
        retry: action === "retry",
      });
  } else if (action === "force") {
    if (confirm("Stop the active server and synchronize now?"))
      await admin("stop", { sure: true });
  } else if (action === "snapshot") await admin(action);
  else if (action === "console") {
    let data = await ask("Bedrock console", input("Command", "line"));
    if (data) await admin(action, data);
  } else if (action === "settings") {
    let data = await ask(
      "Server policy",
      `<label>Settings JSON<textarea name="policy">${esc(JSON.stringify(a.settings, null, 2))}</textarea></label>`,
      "Save changes",
    );
    if (data) await admin(action, { settings: JSON.parse(data.policy) });
  }
}
async function execute(action, key) {
  if (busy) return;
  busy = true;
  note("");
  try {
    await act(action, key);
  } catch (e) {
    note(e.message);
  } finally {
    busy = false;
    refresh();
  }
}
document.addEventListener("submit", (e) => {
  if (e.target.id === "signin") {
    e.preventDefault();
    execute("signin");
  }
});
document.addEventListener("click", (e) => {
  let b = e.target.closest("[data-act]");
  if (b) execute(b.dataset.act, b.dataset.key);
});
window.onhashchange = refresh;
refresh();
setInterval(refresh, 5000);
