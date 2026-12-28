// The app's text rules must give the same answers as opsniper/offertext.py, and read copied offer lists.
"use strict";
const fs = require("fs"), path = require("path"), assert = require("assert");
const root = path.join(__dirname, "..");
const T = require(path.join(root, "app", "offertext.js"));
T.init(JSON.parse(fs.readFileSync(path.join(root, "opsniper", "offer_rules.json"), "utf8")));

let failed = 0;
function check(name, fn) { try { fn(); } catch (e) { failed++; console.log("FEHLER " + name + ": " + e.message); } }

for (const c of JSON.parse(fs.readFileSync(path.join(__dirname, "offer_cases.json"), "utf8"))) {
  check(JSON.stringify(c.text), () => {
    const v = T.classify(c.text, c.kind, c.source, c.name);
    const got = { language: v.language, issues: v.issues, hints: v.hints, good: v.good, raw: v.raw, graded: v.graded ? T.gradeName(v.graded) : null };
    for (const key of Object.keys(got)) if (key in c) assert.deepStrictEqual(got[key], c[key], key + " " + JSON.stringify(got));
  });
}

// Phone, German page, one line per field: seller (with misleading names), condition, comment, price, number
const cards = `Verfügbare Artikel
312
ab
9,90 €
Preis-Trend
31,20 €
30-Tages-Durchschnitt
30,05 €
1532
JapanCards24
NM
24,90 €
1
88
karten-hans
NM
japanisch
12,00 €
2
12
PSA-King
NM
26,50 €
1
7
sammler_x
EX
leichte Gebrauchsspuren
18,00 €
1
430
SlabHouse
MT
PSA 10 GEM MINT, cert 81234567
149,00 €
1
430
SlabHouse
MT
BGS 10 Black Label
1.450,00 €
1
9
luffyfan
NM
PSA 10 Kandidat, frisch aus dem Booster
29,95 €
1
3
bilbo
NM
Proxy
2,00 €
1`;
check("Einzelkarten", () => {
  const r = T.parseOffers(cards, { kind: "card", name: "Luffy (OP05-119)" });
  assert.strictEqual(r.total, 8);
  assert.deepStrictEqual([r.best.price, r.best.condition], [24.9, "NM"]);
  assert.deepStrictEqual(r.good.map((o) => o.price), [24.9, 26.5, 29.95]);
  assert.deepStrictEqual(r.rejected.map((o) => o.why.join()), ["Proxy, Custom oder Nachdruck", "Japanisch", "Zustand EX"]);
  assert.deepStrictEqual(r.levels.map((l) => [T.gradeName(l), l.price_eur, l.offers]), [["PSA 10", 149, 1], ["BGS 10 Black Label", 1450, 1]]);
});

// Everything in one line (copied from a computer)
check("eine Zeile je Angebot", () => {
  const r = T.parseOffers("hans\tNM\tenglisch, top\t12,50 €\t1\npeter\tNM\tjapanese\t8,00 €\t3", { kind: "card" });
  assert.deepStrictEqual([r.total, r.best.price, r.rejected.length], [2, 12.5, 1]);
  const s = T.parseOffers("NM englisch 12,50 €\nNM 11,00 €", { kind: "card" });
  assert.deepStrictEqual(s.good.map((o) => o.price), [11, 12.5]);
});

// Sealed product: no condition, comments decide
check("Produkt", () => {
  const r = T.parseOffers(`Preis-Trend 212,50 €\n245\nEmptyPockets\nVersiegelt, sofort lieferbar\n199,00 €\n1\n17\ncardshop\nleere Box\n5,00 €\n1\n4\nluca\nohne Promo\n120,00 €\n1\n55\nNakama-Cards\n205,00 €\n2\n8\nkai\nJapanische Version\n89,00 €\n1`, { kind: "sealed", name: "OP13 Booster Box" });
  assert.strictEqual(r.total, 5);
  assert.deepStrictEqual(r.good.map((o) => o.price), [199, 205]);
  assert.deepStrictEqual(r.rejected.map((o) => o.why[0]), ["leer oder nur Verpackung", "Japanisch", "Inhalt fehlt laut Text"]);
  assert.strictEqual(r.graded.length, 0);
});

// Price above the text of each offer
check("Preis zuerst", () => {
  const r = T.parseOffers("10,00 €\nanna\nNM\njapanisch\n15,00 €\nbert\nNM\nenglisch", { kind: "card" });
  assert.deepStrictEqual([r.best.price, r.rejected[0].price], [15, 10]);
});

// Playset: price per card; flags from copied HTML
check("Playset und Flaggen", () => {
  const r = T.parseOffers(["hans", "[[lang:en]]", "NM", "40,00 €", "(PPU: 10,00 €)", "eva", "[[lang:ja]]", "NM", "6,00 €"], { kind: "card" });
  assert.deepStrictEqual([r.flags, r.best.price, r.rejected[0].why[0]], [true, 10, "Japanisch"]);
});

check("Beträge", () => {
  assert.deepStrictEqual(["12,50", "1.234,50", "1,234.50", "7", "1.450,00", "12.5", "abc"].map(T.amount), [12.5, 1234.5, 1234.5, 7, 1450, 12.5, null]);
  assert.strictEqual(T.parseOffers("nichts zu sehen", {}).best, null);
});

if (failed) { console.log(failed + " Fehler"); process.exit(1); }
console.log("Angebotstexte: App und Python gleich");
