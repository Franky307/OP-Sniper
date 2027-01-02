// Smoke test of the phone app before it is published: opens the built site (_site) at phone size and fails if a
// script error occurs or a tab stays empty. Exit code 1: the app does not start or a tab is empty (never publish);
// 2: only a click test failed (app.yml still publishes new data then). Runs in app.yml; locally: python3 -m http.server 8765 --directory _site
// and then node scripts/smoke_app.js http://localhost:8765 (needs: npm install playwright, npx playwright install chromium).
const { chromium, devices } = require("playwright");

const base = (process.argv[2] || "http://localhost:8765").replace(/\/$/, "");

(async () => {
  const browser = await chromium.launch();
  const blocking = [], clicks = [];
  for (const colorScheme of ["light", "dark"]) {
    const ctx = await browser.newContext({ ...devices["iPhone 13"], colorScheme });
    await ctx.route(/api\.github\.com/, (r) => r.fulfill({ status: 404, body: "{}" }));  // never write from a test
    const page = await ctx.newPage();
    let started = false;
    page.on("pageerror", (e) => (started ? clicks : blocking).push(`${colorScheme}: Skriptfehler: ${e.message}`));
    await page.goto(base + "/index.html", { waitUntil: "load" });
    await page.waitForFunction(() => !document.querySelector("#v-now[aria-busy]"), null, { timeout: 20000 })
      .catch(() => blocking.push(`${colorScheme}: Startseite lädt nicht fertig`));
    const views = { "v-now": null, "v-coll": "v-coll", "v-cal": "v-cal", "v-market": "v-market", "v-search": "v-search" };
    for (const [view, tab] of Object.entries(views)) {
      if (tab) await page.click(`nav button[data-view="${tab}"]`, { timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(300);
      const filled = await page.evaluate((id) => {
        const v = document.getElementById(id);
        return !!v && v.classList.contains("on") && v.innerText.trim().length > 20;
      }, view);
      if (!filled) blocking.push(`${colorScheme}: Bereich ${view} ist leer`);
    }
    started = true;
    const step = async (name, fn) => {
      try { await fn(); } catch (e) { clicks.push(`${colorScheme}: ${name} geht nicht (${e.message.split("\n")[0]})`); }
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
      await row.getByRole("button", { name: /Preis eintragen|Neu eintragen/ }).click({ timeout: 5000 });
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
    await step("Grading-Check mit Fotos", async () => {
      await page.click('nav button[data-view="v-coll"]', { timeout: 5000 });
      await page.locator("#v-coll .seg.big button", { hasText: "Gegradet" }).click({ timeout: 5000 });
      await page.getByRole("button", { name: "Mit der Kamera prüfen" }).click({ timeout: 5000 });
      // drawn card (63 x 88 mm, 18 px per mm) on a dark mat: borders 3.3 and 2.7 mm = 55/45, top and bottom 3 mm
      const photo = async (border) => {
        const url = await page.evaluate((color) => {
          const c = document.createElement("canvas"), x = c.getContext("2d"), k = 18; c.width = 1500; c.height = 2000;
          x.fillStyle = "#4a4d52"; x.fillRect(0, 0, 1500, 2000);
          x.translate(750, 1000); x.rotate(0.03); x.translate(-31.5 * k, -44 * k);
          x.fillStyle = color; x.beginPath(); x.roundRect(0, 0, 63 * k, 88 * k, 3 * k); x.fill();
          x.save(); x.beginPath(); x.rect(3.3 * k, 3 * k, 57 * k, 82 * k); x.clip();
          for (let i = 0; i < 400; i++) { x.fillStyle = `hsl(${(i * 47) % 360} 70% ${25 + (i * 13) % 50}%)`; x.fillRect(((i * 97) % 60) * k, ((i * 61) % 85) * k, 7 * k, 5 * k); }
          x.restore();
          return c.toDataURL("image/jpeg", 0.92);
        }, border);
        await page.locator(".g-file").first().setInputFiles({ name: "karte.jpg", mimeType: "image/jpeg", buffer: Buffer.from(url.split(",")[1], "base64") });
        await page.waitForSelector(".g-axis, .g-place", { timeout: 40000 });
        return page.locator(".g-num").allInnerTexts();
      };
      const values = (await photo("#f4f2ee")).join(" ");
      if (!/^5[56]\/4[45] 50\/50$/.test(values)) throw new Error("Zentrierung vorn falsch: " + values);
      for (const group of await page.locator(".g-rate").all()) await group.getByRole("button", { name: "Makellos" }).click({ timeout: 5000 });
      await page.getByRole("button", { name: "Weiter zur Rückseite" }).click({ timeout: 5000 });
      const back = (await photo("#1c2f55")).join(" ");
      if (!/^5[56]\/4[45] 50\/50$/.test(back)) throw new Error("Zentrierung hinten falsch: " + back);
      await page.getByRole("button", { name: "Weiter zur Oberfläche" }).click({ timeout: 5000 });
      for (const select of await page.locator(".g-field select").all()) await select.selectOption("0");
      await page.getByRole("button", { name: "Zum Ergebnis" }).click({ timeout: 5000 });
      const result = (await page.locator(".g-page").innerText({ timeout: 5000 })).replace(/\s+/g, " ");
      if (!/PSA (10 möglich|9, mit Glück 10)/.test(result) || !/Kein Black Label/.test(result) || !/vorn 5[56]\/4[45], nötig ist 50\/50/.test(result)) throw new Error("Ergebnis falsch: " + result.slice(0, 300));
      const input = page.locator(".g-calc input");
      await input.nth(1).fill("40"); await input.nth(3).fill("160"); await input.nth(4).fill("90");
      if (!/Schon mit einer 9/.test(await page.locator(".g-calc .found").innerText({ timeout: 5000 }))) throw new Error("Rechner falsch");
      await page.getByRole("button", { name: "Schließen" }).click({ timeout: 5000 });
      await page.waitForSelector(".grader", { state: "detached", timeout: 5000 });
    });
    await step("Suche", async () => {
      await page.click('nav button[data-view="v-search"]', { timeout: 5000 });
      await page.fill("#q", "luffy", { timeout: 5000 });
      await page.waitForTimeout(2500);
    });
    await step("Cardmarket im Browser, offener Englisch-Check bleibt", async () => {
      await page.evaluate(() => { window.realLeave = window.leaveTo; window.leaveTo = (url) => { window.left = url; }; window.iosMajor = () => 26; Object.defineProperty(navigator, "standalone", { value: true, configurable: true }); });
      await page.click('nav button[data-view="v-coll"]', { timeout: 5000 });
      await page.locator("#v-coll .seg.big button", { hasText: "Must-have" }).click({ timeout: 5000 });
      const head = page.locator("#v-coll button.sec").first();
      if (await head.getAttribute("aria-expanded") !== "true") await head.click({ timeout: 5000 });
      const row = page.locator("#v-coll .row", { has: page.locator(".check") }).first();
      if (await row.locator(".row-head").getAttribute("aria-expanded") !== "true") await row.locator(".row-head").click({ timeout: 5000 });
      if (await page.evaluate(() => browserChoice()) !== "app") throw new Error("Cardmarket soll sich ohne Auswahl in der App öffnen");
      await page.click("#gear", { timeout: 5000 });
      await page.evaluate(() => renderSettings());
      for (const [value, start] of [["safari", "x-safari-https://"], ["chrome", "googlechromes://"], ["app", null]]) {
        await page.getByLabel("Cardmarket öffnen in").selectOption(value);
        const url = await page.evaluate(() => {  // tap without really leaving the test page
          window.left = null; const a = [...document.querySelectorAll("#v-settings a")].find((x) => x.textContent === "Cardmarket öffnen");
          a.addEventListener("click", (e) => e.preventDefault(), { once: true }); a.click(); return window.left;
        });
        if (start ? url !== start + "www.cardmarket.com/de/OnePiece" : url !== null) throw new Error("Auswahl „" + value + "“ falsch: " + url);
      }
      await page.click('nav button[data-view="v-coll"]', { timeout: 5000 });
      await row.getByRole("button", { name: /Preis eintragen|Neu eintragen/ }).click({ timeout: 5000 });
      await row.locator(".check input").first().fill("24,90");
      await page.evaluate(() => { document.activeElement.blur(); return load(); });
      const kept = await page.locator("#v-coll .row.open .check input").first().inputValue({ timeout: 5000 });
      if (kept !== "24,90") throw new Error("Eingabe beim Zurückkommen verloren: " + kept);
      await page.locator("#v-coll .row.open .check").getByRole("button", { name: "Abbrechen" }).click({ timeout: 5000 });
      await page.evaluate(() => { window.leaveTo = window.realLeave; delete navigator.standalone; });
    });
    await step("Einstellungen", async () => { await page.click("#gear", { timeout: 5000 }); await page.waitForTimeout(150); });
    await ctx.close();
  }
  await browser.close();
  if (blocking.length || clicks.length) {
    console.error("App-Test fehlgeschlagen:\n- " + blocking.concat(clicks).join("\n- "));
    process.exit(blocking.length ? 1 : 2);
  }
  console.log("App-Test bestanden: alle Bereiche hell und dunkel ohne Fehler.");
})().catch((e) => { console.error(e); process.exit(1); });
