// Smoke test of the phone app before it is published: opens the built site (_site) at phone size and fails if a
// script error occurs or a tab stays empty. Runs in app.yml; locally: python3 -m http.server 8765 --directory _site
// and then node scripts/smoke_app.js http://localhost:8765 (needs: npm install playwright, npx playwright install chromium).
const { chromium, devices } = require("playwright");

const base = (process.argv[2] || "http://localhost:8765").replace(/\/$/, "");

(async () => {
  const browser = await chromium.launch();
  const problems = [];
  for (const colorScheme of ["light", "dark"]) {
    const ctx = await browser.newContext({ ...devices["iPhone 13"], colorScheme });
    await ctx.route(/api\.github\.com/, (r) => r.fulfill({ status: 404, body: "{}" }));  // never write from a test
    const page = await ctx.newPage();
    page.on("pageerror", (e) => problems.push(`${colorScheme}: Skriptfehler: ${e.message}`));
    await page.goto(base + "/index.html", { waitUntil: "load" });
    await page.waitForFunction(() => !document.querySelector("#v-now[aria-busy]"), null, { timeout: 20000 })
      .catch(() => problems.push(`${colorScheme}: Startseite lädt nicht fertig`));
    const views = { "v-now": null, "v-coll": "v-coll", "v-cal": "v-cal", "v-market": "v-market", "v-search": "v-search" };
    for (const [view, tab] of Object.entries(views)) {
      if (tab) await page.click(`nav button[data-view="${tab}"]`, { timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(300);
      const filled = await page.evaluate((id) => {
        const v = document.getElementById(id);
        return !!v && v.classList.contains("on") && v.innerText.trim().length > 20;
      }, view);
      if (!filled) problems.push(`${colorScheme}: Bereich ${view} ist leer`);
    }
    const step = async (name, fn) => {
      try { await fn(); } catch (e) { problems.push(`${colorScheme}: ${name} geht nicht (${e.message.split("\n")[0]})`); }
    };
    for (const label of ["Turnier-Meta", "Display-Markt", "Tipps", "Überblick"]) {
      await step(`Markt › ${label}`, async () => {
        await page.click('nav button[data-view="v-market"]', { timeout: 5000 });
        await page.locator("#v-market .filters button", { hasText: label }).click({ timeout: 5000 });
        await page.waitForTimeout(150);
      });
    }
    for (const label of ["Nice-to-have", "Gegradet", "Besitz", "Must-have"]) {
      await step(`Sammlung › ${label}`, async () => {
        await page.click('nav button[data-view="v-coll"]', { timeout: 5000 });
        await page.locator("#v-coll .seg.big button", { hasText: label }).click({ timeout: 5000 });
        await page.waitForTimeout(150);
      });
    }
    await step("Sammlung › Bereich auf- und zuklappen", async () => {
      await page.locator("#v-coll button.sec").first().click({ timeout: 5000 });
      await page.waitForTimeout(150);
      await page.locator("#v-coll button.sec").first().click({ timeout: 5000 });
    });
    await step("Englisch-Check mit eingefügter Angebotsliste", async () => {
      await page.click('nav button[data-view="v-coll"]', { timeout: 5000 });
      const section = page.locator("#v-coll button.sec").first();
      if (await section.getAttribute("aria-expanded") !== "true") await section.click({ timeout: 5000 });
      const row = page.locator("#v-coll .row", { has: page.locator(".check") }).first();
      const title = await row.locator(".title").first().innerText();
      await row.locator(".row-head").click({ timeout: 5000 });
      await row.getByRole("button", { name: "Preis eintragen" }).click({ timeout: 5000 });
      await row.locator("summary", { hasText: "Angebotsliste" }).click({ timeout: 5000 });
      const offer = (seller, condition, comment, price) => [seller, condition, comment, price + " €", "1"].filter(Boolean).join("\n");
      await row.locator("textarea").fill([offer("japan-shop", "NM", "", "9.999,00"), offer("hans", "NM", "japanisch", "9.000,00"),
        offer("eva", "NM", "PSA 10", "9.998,00")].join("\n"), { timeout: 5000 });
      const text = (await row.locator(".found").innerText({ timeout: 5000 })).replace(/\s+/g, " ");
      if (!/9\.999 €/.test(text) || !/Japanisch/.test(text) || !/PSA 10 ab 9\.998 €/.test(text)) throw new Error("falsch ausgewertet: " + text.slice(0, 250));
      await row.getByRole("button", { name: "Übernehmen" }).click({ timeout: 5000 });
      await page.waitForTimeout(200);
      const again = page.locator("#v-coll .row", { hasText: title }).first();
      if (!/Englisch geprüft/.test(await again.innerText({ timeout: 5000 }))) throw new Error("geprüfter Preis fehlt in der Liste");
      await page.locator("#v-coll .seg.big button", { hasText: "Gegradet" }).click({ timeout: 5000 });
      if (!/PSA 10/.test(await page.locator("#v-coll .subhead").first().innerText({ timeout: 5000 }))) throw new Error("gegradete Karte fehlt");
    });
    await step("Suche", async () => {
      await page.click('nav button[data-view="v-search"]', { timeout: 5000 });
      await page.fill("#q", "luffy", { timeout: 5000 });
      await page.waitForTimeout(2500);
    });
    await step("Einstellungen", async () => { await page.click("#gear", { timeout: 5000 }); await page.waitForTimeout(150); });
    await ctx.close();
  }
  await browser.close();
  if (problems.length) {
    console.error("App-Test fehlgeschlagen:\n- " + problems.join("\n- "));
    process.exit(1);
  }
  console.log("App-Test bestanden: alle Bereiche hell und dunkel ohne Fehler.");
})().catch((e) => { console.error(e); process.exit(1); });
