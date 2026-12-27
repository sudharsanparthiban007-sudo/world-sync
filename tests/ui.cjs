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
      await page.route("**/*", (route) => {
        const u = new URL(route.request().url());
        const data = {
          "/api/config": { url: "https://auth.invalid", key: "test" },
          "/auth/v1/token": { access_token: "test", expires_in: 3600 },
          "/api/status": {
            id: "a",
            name: "Friends SMP",
            admin: true,
            access: "approved",
            state,
            revision: 1,
            port: 19132,
            devices: [{ id: "pc", mine: true, name: "Laptop", online: true }],
            mine: true,
          },
          "/api/admin/view": {
            members: { a: { name: "Admin", role: "admin" } },
            devices: {},
            history: {},
            settings: {},
            commands: {},
            events: [],
          },
          "/api/sessions/claim": {},
        };
        if (u.pathname === "/api/sessions/claim") state = "Online";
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
      await page
        .getByRole("button", { name: "Start hosting" })
        .click({ timeout: 5000 });
      await page.click("#ok");
      await page.waitForSelector("text=Stop and sync", { timeout: 4000 });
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
        "Console",
        "Activity",
      ]) {
        await page.getByRole("link", { name }).click();
        await page
          .getByRole("heading", { name, exact: true })
          .waitFor({ timeout: 3000 });
      }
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
