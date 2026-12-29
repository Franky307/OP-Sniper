// Grading rules (app/grading.js): limits of PSA, BGS with Black Label, CGC, and the calculator.
"use strict";
const path = require("path"), assert = require("assert");
const G = require(path.join(__dirname, "..", "app", "grading.js"));

let failed = 0;
function check(name, fn) { try { fn(); } catch (e) { failed++; console.log("FEHLER " + name + ": " + e.message); } }
const at = (value, error = 1) => ({ value, error });
const side = (x, y, corners = 0, edges = 0, surface = 0) => ({ x: x === null ? null : at(x), y: y === null ? null : at(y), corners, edges, surface });
const psa = (front, back) => { const r = G.evaluate({ front, back }).psa; return [r.likely, r.best]; };

check("Makellos und mittig: PSA 10 und Black Label möglich", () => {
  const r = G.evaluate({ front: side(50.3, 50.1), back: side(53, 52) });
  assert.deepStrictEqual(r.psa, { best: 10, likely: 10 });
  assert.strictEqual(G.psaText(r.psa), "PSA 10 möglich");
  assert.deepStrictEqual([r.bgs.centering, r.bgs.corners, r.bgs.edges, r.bgs.surface, r.bgs.grade], [10, 10, 10, 10, 10]);
  assert.strictEqual(r.blackLabel.possible, true);
  assert.strictEqual(r.cgc.label, "Pristine 10 möglich");
  assert.deepStrictEqual(r.open, []);
});

check("PSA-Grenzen der Zentrierung", () => {
  assert.deepStrictEqual(psa(side(55, 52), side(75, 60)), [10, 10]);
  assert.deepStrictEqual(psa(side(56, 52), side(60, 60)), [9, 10], "Grenzfall innerhalb des Messfehlers");
  assert.deepStrictEqual(psa(side(58, 52), side(60, 60)), [9, 9]);
  assert.deepStrictEqual(psa(side(52, 52), side(80, 60)), [9, 9]);
  assert.deepStrictEqual(psa(side(64, 52), side(60, 60)), [8, 8]);
  assert.deepStrictEqual(psa(side(69, 52), side(60, 60)), [7, 7]);
  assert.deepStrictEqual(psa(side(78, 52), side(60, 60)), [6, 6]);
});

check("Kleine Mängel: einer kostet meist die 10, mehrere sicher", () => {
  assert.deepStrictEqual(psa(side(51, 51, 1), side(52, 52)), [9, 10]);
  assert.strictEqual(G.psaText({ best: 10, likely: 9 }), "PSA 9, mit Glück 10");
  assert.deepStrictEqual(psa(side(51, 51, 1, 1), side(52, 52)), [9, 9]);
  assert.deepStrictEqual(psa(side(51, 51, 1, 1, 1), side(52, 52)), [8, 9]);
  assert.deepStrictEqual(psa(side(51, 51, 0, 2), side(52, 52)), [8, 9]);
  assert.deepStrictEqual(psa(side(51, 51, 2, 2), side(52, 52)), [7, 8]);
  assert.deepStrictEqual(psa(side(51, 51, 3), side(52, 52)), [6, 7]);
  assert.deepStrictEqual(psa(side(51, 51), side(52, 52, 0, 0, 4)), [3, 4], "Knick");
});

check("Black Label: jeder kleine Mangel schließt es aus, die Gründe stehen dabei", () => {
  const off = G.evaluate({ front: side(53, 50), back: side(52, 52) }).blackLabel;
  assert.strictEqual(off.possible, false); assert.match(off.why[0], /vorn 53\/47, nötig ist 50\/50/);
  const near = G.evaluate({ front: side(51.2, 50), back: side(58, 52) }).blackLabel;
  assert.strictEqual(near.possible, true); assert.strictEqual(near.tight.length, 2);
  const corner = G.evaluate({ front: side(50, 50), back: side(52, 52, 1) }).blackLabel;
  assert.match(corner.why.join(), /Ecken: winzige Stelle/);
  const open = G.evaluate({ front: side(null, null), back: side(52, 52) }).blackLabel;
  assert.deepStrictEqual([open.possible, open.excluded, open.missing], [false, false, ["Zentrierung vorn"]]);
});

check("BGS-Endnote aus den vier Unternoten", () => {
  assert.strictEqual(G.bgsFinal([10, 6, 10, 10]), 7);        // examples from beckett.com
  assert.strictEqual(G.bgsFinal([9.5, 9.5, 8.5, 9]), 9);
  assert.strictEqual(G.bgsFinal([9.5, 9.5, 9.5, 9]), 9.5);
  assert.strictEqual(G.bgsFinal([10, 10, 10, 9.5]), 10);     // Pristine
  assert.strictEqual(G.bgsFinal([10, 10, 9.5, 9.5]), 9.5);
  assert.strictEqual(G.bgsFinal([9.5, 9.5, 9, 9]), 9);
  const r = G.evaluate({ front: side(50, 54), back: side(58, 52, 1) }).bgs;
  assert.deepStrictEqual([r.centering, r.corners, r.grade], [9.5, 9.5, 9.5]);
  assert.strictEqual(G.evaluate({ front: side(54, 54), back: side(58, 52) }).bgs.centering, 9);
});

check("Karte ohne Rand: nur die Rückseite zählt, das steht dabei", () => {
  const r = G.evaluate({ front: side(null, null), back: side(60, 52) });
  assert.deepStrictEqual(r.psa, { best: 10, likely: 10 });
  assert.deepStrictEqual(r.open, ["Zentrierung vorn"]);
  assert.strictEqual(r.rows[0].text, "nicht gemessen");
  const art = G.evaluate({ front: Object.assign(side(null, null), { none: true }), back: side(52, 52) });
  assert.deepStrictEqual([art.open, art.rows[0].text, art.blackLabel.possible], [[], "kein Rand, nicht messbar", true]);
  assert.match(art.blackLabel.tight[0], /ohne Rand/);
});

check("Ohne Fotos keine Note", () => {
  const r = G.evaluate({ front: {}, back: {} });
  assert.strictEqual(r.psa, null); assert.strictEqual(r.bgs, null); assert.strictEqual(r.blackLabel.possible, false);
  assert.strictEqual(G.psaText(r.psa), "Noch keine Einschätzung");
});

check("Rechner: lohnt sich das Graden?", () => {
  const sure = G.worth({ raw: 40, cost: 40, p10: 160, p9: 90 });
  assert.strictEqual(sure.cls, "buy"); assert.strictEqual(sure.win10, 80); assert.strictEqual(sure.win9, 10);
  const maybe = G.worth({ raw: 40, cost: 40, p10: 160, p9: 40 });
  assert.ok(Math.abs(maybe.chance - 1 / 3) < 1e-9); assert.match(maybe.verdict, /mindestens 34 von 100/);
  const never = G.worth({ raw: 40, cost: 40, p10: 70, p9: 40 });
  assert.strictEqual(never.cls, "skip"); assert.match(never.verdict, /Selbst eine 10/);
  assert.strictEqual(G.worth({ raw: 40, cost: 40, p10: 160, p9: 60, best: 9 }).cls, "skip");
  assert.strictEqual(G.worth({ raw: 40, cost: 40, p10: 160, p9: 95, best: 9 }).cls, "buy");
  assert.strictEqual(G.worth({ raw: 40, cost: 40, p10: 160, p9: 95, best: 8 }).cls, "skip");
  assert.match(G.worth({ raw: 40, cost: 40, best: 8 }).verdict, /unter 9/);
  assert.match(G.worth({ raw: 40, cost: 40, p10: 160, best: 9 }).verdict, /Preis als PSA 9/);
  assert.strictEqual(G.worth({ raw: 40, cost: 40, p10: 0 }).verdict, null);
  assert.strictEqual(G.worth({ raw: 40, cost: null, p10: 160 }).verdict, null, "ohne Kosten keine Aussage");
});

check("PSA-Stufe nach dem Wert der Karte", () => {
  assert.strictEqual(G.serviceFor(200).name, "Value");
  assert.strictEqual(G.serviceFor(451).name, "Standard");
  assert.strictEqual(G.serviceFor(2000).name, "Express");
  assert.strictEqual(G.serviceFor(5000), null);
});

if (failed) process.exit(1);
console.log("Grading-Regeln: alles in Ordnung.");
