const { chromium } = require("../private/node_modules/playwright-core");
const fs = require("node:fs");
const assert = require("node:assert/strict");
(async () => {
  const browser = await chromium.launch({ channel: "msedge", headless: true });
  try {
    for (const width of [390, 1280]) {
      const page = await browser.newPage({ viewport: { width, height: 900 } });
      let errors = [];
      page.on("pageerror", (e) => errors.push(e.message));
      let state = "Idle";
      let online = false;
      let admin = true;
      await page.route("**/*", (route) => {
        const u = new URL(route.request().url());
        const data = {
          "/api/config": { url: "https://auth.invalid", key: "test" },
          "/auth/v1/token": { access_token: "test", expires_in: 3600 },
          "/api/status": {
            id: "a",
            name: "Friends SMP",
            admin, generation: 12,
            access: "approved",
            state,
            revision: 15,
            address: state === "Online" ? "xbox.friends" : null,
            port: 19132,
            devices: [{ id: "pc", mine: true, name: "Laptop", online }],
            mine: true,
          },
          "/api/admin/view": {
            packReady: true, packs: [],
            backupEvents:[["a","backups/download","14","Link issued",100]],
            members: { a: { name: "Admin", role: "admin" } },
            devices: {},
            history: {
              12: {pin:"V1 baseline", status:"verified", time:100, bytes:1024},
              14: {status:"verified", time:101, bytes:1024},
              15: {status:"verified", time:102, bytes:1024}
            },
            settings: {},
            commands: {},
            events: [],
          },
          "/api/sessions/claim": {},
        };
        data["/api/backups/view"]={history:data["/api/admin/view"].history,rollback:14};
        data["/api/backups/restore"]={};
        if (u.pathname === "/api/sessions/claim") state = "Online";
        if (u.pathname.startsWith("/api/admin/pack-"))
          return route.fulfill({json:{}});
        if (data[u.pathname])
          return route.fulfill({
            json: data[u.pathname],
            headers: {
              "Access-Control-Allow-Origin": "*",
              "Access-Control-Allow-Headers": "*",
            },
          });
        const file = u.pathname === "/" ? "index.html" : u.pathname.slice(1);
        if (["index.html", "style.css", "app.js", "hills.svg"].includes(file))
          return route.fulfill({ path: "web/" + file });
        return route.abort();
      });
      await page.goto("http://localhost/");
      await page.fill("#email", "user@example.org");
      await page.fill("#password", "test");
      await page.click("#signin button.green", { timeout: 4000 });
      await page.getByText("Start the WorldSync launcher", {exact:false}).waitFor({timeout:4000});
      assert.equal(await page.locator('[data-act="start"]').count(),0);
      await page.getByRole("link", {name:"Backups"}).click();
      await page.getByText(/Pinned .* V1 baseline/).waitFor({timeout:4000});
      await page.locator("#backup-log summary").click();
      await page.getByText(/Download link issued/).waitFor({timeout:4000});
      assert.equal(await page.locator('[data-act="restore"]').count(),2);
      assert.equal(await page.locator('[data-act="delete"]').count(),1);
      assert.equal(await page.locator('[data-act="delete"][data-key="12"]').count(),0);
      online = true;
      await page.getByRole("link",{name:"Packs"}).click();
      await page.click('[data-act="addpack"]');
      await page.locator('input[type=file]').setInputFiles({
        name:"sample.mcpack", mimeType:"application/zip", buffer:Buffer.alloc(2097153)
      });
      const submitted = page.waitForRequest("**/admin/pack-apply",{timeout:8000});
      await page.click("#ok");
      assert.equal((await submitted).postDataJSON().parts,2);
      await page.getByText(/Change submitted/).waitFor({timeout:4000});
      await page.getByRole("link",{name:"Play"}).click();
      await page
        .getByRole("button", { name: "Start Playing" })
        .click({ timeout: 5000 });
      await page.waitForSelector("text=Request save after exit", { timeout: 4000 });
      assert(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      );
      for (const name of [
        "Members",
        "Devices",
        "Backups",
        "Settings",

        "Activity",
      ]) {
        await page.getByRole("link", { name }).click();
        await page
          .getByRole("heading", { name, exact: true })
          .waitFor({ timeout: 3000 });
      }
      assert.equal(await page.getByRole("link", {name:"Console"}).count(), 0);
      await page.getByRole("link", {name:"Backups"}).click();
      await page.getByText(/Pinned .* V1 baseline/).waitFor({timeout:4000});
      assert.equal(await page.locator('[data-act="delete"][data-key="12"]').count(),0);
      assert.equal(await page.locator('[data-act="restore"]').count(),0);
      assert.equal(await page.locator('[data-act="delete"]').count(),0);
      admin = false;
      state = "Idle";
      await page.reload();
      await page.getByText(/Protected rollback/).waitFor({timeout:4000});
      assert.equal(await page.locator("#backup-log").count(),0);
      assert.equal(await page.locator('[data-act="download"]').count(),3);
      assert.equal(await page.locator('[data-act="restore"]').count(),2);
      assert.equal(await page.locator('[data-act="delete"],[data-act="snapshot"]').count(),0);
      page.on("dialog", dialog=>dialog.type()==="prompt" ? dialog.accept("REVISION 14") : dialog.accept());
      const request=page.waitForRequest("**/backups/restore",{timeout:5000});
      await page.click('[data-act="restore"][data-key="14"]');
      assert.deepEqual((await request).postDataJSON(),{generation:12,current:15,revision:14,confirm:"REVISION 14",sure:true});
      assert.deepEqual(errors, []);
      console.log("PASS dashboard", width);
    }
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
