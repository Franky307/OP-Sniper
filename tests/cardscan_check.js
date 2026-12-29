// Picture analysis of the Grading-Check (app/cardscan.js) on drawn photos with known centering and known white spots.
"use strict";
const path = require("path"), assert = require("assert");
const S = require(path.join(__dirname, "..", "app", "cardscan.js"));
const W = S.W, H = S.H, NAVY = [20, 40, 70], WHITE = [238, 236, 232], GOLD = [205, 170, 60];

let failed = 0;
function check(name, fn) { try { fn(); } catch (e) { failed++; console.log("FEHLER " + name + ": " + e.message); } }
const near = (a, b, d, what) => assert.ok(Math.abs(a - b) <= d, `${what}: ${a} statt ${b} (± ${d})`);

function invert(h) {  // photo -> card
  const m = [...h, 1], [a, b, c, d, e, f, g, i, j] = m;
  const A = e * j - f * i, B = f * g - d * j, C = d * i - e * g, det = a * A + b * B + c * C;
  const n = [A, c * i - b * j, b * f - c * e, B, a * j - c * g, c * d - a * f, C, b * g - a * i, a * e - b * d].map((x) => x / det);
  return (x, y) => { const w = n[6] * x + n[7] * y + n[8]; return [(n[0] * x + n[1] * y + n[2]) / w, (n[3] * x + n[4] * y + n[5]) / w]; };
}
const art = (u, v) => [120 + 100 * Math.sin(u * 1.3 + v * 0.4), 120 + 100 * Math.sin(v * 0.9 - u * 0.5), 120 + 100 * Math.cos(u * 0.7 + v * 1.1)];
function inside(u, v) {  // rounded corners, 3 mm
  if (u < 0 || v < 0 || u > W || v > H) return false;
  const dx = Math.max(3 - u, u - (W - 3), 0), dy = Math.max(3 - v, v - (H - 3), 0);
  return dx * dx + dy * dy <= 9;
}

/* o: border colour, frame {l, r, t, b} in mm or null for art up to the edge, ground colour, spots [[u, v, radius]], shade */
function photo(o) {
  const w = 1200, h = 1600, data = new Uint8ClampedArray(w * h * 4), turn = (o.turn || 3) * Math.PI / 180, k = 14.2;
  const place = (u, v) => { const x = (u - W / 2) * k, y = (v - H / 2) * k, z = 1 + 0.00002 * x + 0.00003 * y; return { x: w / 2 + 12 + (x * Math.cos(turn) - y * Math.sin(turn)) / z, y: h / 2 - 9 + (x * Math.sin(turn) + y * Math.cos(turn)) / z }; };
  const corners = [place(0, 0), place(W, 0), place(W, H), place(0, H)], back = invert(S.mapping(corners).h);
  let seed = 11; const noise = () => { seed = (seed * 16807) % 2147483647; return (seed / 2147483647 - 0.5) * 8; };
  const color = (u, v, x, y) => {
    if (!inside(u, v)) { const s = 1 + 0.12 * (x / w - 0.5) - 0.08 * (y / h - 0.5) - (inside(u - 0.6, v - 0.8) ? (o.shade || 0) : 0); return o.ground.map((c) => c * s); }
    if ((o.spots || []).some((p) => Math.hypot(u - p[0], v - p[1]) < p[2])) return WHITE;
    if (!o.frame) return art(u, v);
    const f = o.frame, depth = Math.min(u - f.l, W - f.r - u, v - f.t, H - f.b - v);
    return depth < 0 ? o.border : depth < 0.35 ? GOLD : art(u, v);
  };
  for (let y = 0, i = 0; y < h; y++) for (let x = 0; x < w; x++, i += 4) {
    const c = [0, 0, 0];
    for (const d of [-0.25, 0.25]) { const [u, v] = back(x + d, y + d), p = color(u, v, x, y); for (let q = 0; q < 3; q++) c[q] += p[q] / 2; }
    const n = noise(); data[i] = c[0] + n; data[i + 1] = c[1] + n; data[i + 2] = c[2] + n; data[i + 3] = 255;
  }
  return { img: { width: w, height: h, data }, corners };
}
const off = (found, truth) => Math.max(...found.map((p, i) => Math.hypot(p.x - truth[i].x, p.y - truth[i].y))) / 14.2;

check("Umriss und Zentrierung, heller Rand auf dunkler Unterlage", () => {
  const p = photo({ border: WHITE, frame: { l: 3.24, r: 2.76, t: 2.9, b: 3.1 }, ground: [60, 62, 66], shade: 0.3 }), f = S.findCard(p.img);
  assert.strictEqual(f.ok, true, f.reason); assert.ok(off(f.corners, p.corners) < 0.1, "Ecken " + off(f.corners, p.corners));
  const card = S.straighten(p.img, f.corners), r = S.findFrame(card);
  assert.ok(r.sureX && r.sureY, "Rahmen erkannt"); near(r.left, 3.24, 0.06, "links"); near(r.bottom, 3.1, 0.06, "unten");
  near(S.centering(r.left, r.right).value, 54, 0.6, "links/rechts"); near(S.centering(r.top, r.bottom).value, 51.7, 0.6, "oben/unten");
  assert.strictEqual(r.turn, 0);
  assert.deepStrictEqual(S.wearLevels(S.wear(card)), { corners: null, edges: null }, "heller Rand: keine Aussage zur Abnutzung");
  assert.deepStrictEqual(S.photoNotes(f, card), []);
});

check("Dunkle Rückseite: weiße Stellen an Ecke und Kante, sonst sauber", () => {
  const spots = [[W - 0.95, 0.95, 0.75], [0.2, 40, 0.5]];
  const p = photo({ border: NAVY, frame: { l: 3, r: 3, t: 3, b: 3 }, ground: [96, 104, 100], spots, shade: 0.2 }), f = S.findCard(p.img);
  assert.strictEqual(f.ok, true, f.reason);
  const card = S.straighten(p.img, f.corners), r = S.findFrame(card), w = S.wear(card);
  near(S.centering(r.left, r.right).value, 50, 0.6, "links/rechts");
  assert.ok(w.corners[1] > 0.8, "Ecke oben rechts: " + w.corners[1]); assert.strictEqual(Math.max(w.corners[0], w.corners[2], w.corners[3]), 0, "andere Ecken sauber");
  assert.ok(w.edges[3] > 0.3 && w.edges[3] < 1.6, "linke Kante: " + w.edges[3]); assert.strictEqual(w.edges[0] + w.edges[1] + w.edges[2], 0, "andere Kanten sauber");
  assert.ok(w.spots.some((s) => Math.hypot(s.x - 0.2, s.y - 40) < 1.2), "Stelle an der linken Kante markiert");
  assert.strictEqual(S.wearLevels(w).corners, 2);
  const clean = photo({ border: NAVY, frame: { l: 3, r: 3, t: 3, b: 3 }, ground: [96, 104, 100] }), c = S.findCard(clean.img);
  assert.deepStrictEqual(S.wearLevels(S.wear(S.straighten(clean.img, c.corners))), { corners: 0, edges: 0 }, "saubere Karte");
});

check("Dunkle Karte auf schwarzer Unterlage: der schwache Rand zählt, nicht der Rahmen", () => {
  const p = photo({ border: NAVY, frame: { l: 3.4, r: 2.6, t: 3, b: 3 }, ground: [22, 22, 24] }), f = S.findCard(p.img);
  assert.strictEqual(f.ok, true, f.reason); assert.ok(off(f.corners, p.corners) < 0.15, "Ecken " + off(f.corners, p.corners));
  const same = photo({ border: [24, 24, 26], frame: { l: 3, r: 3, t: 3, b: 3 }, ground: [24, 24, 26] }), g = S.findCard(same.img);
  assert.strictEqual(g.ok, false, "gleiche Farbe: lieber nachfragen als den Rahmen für die Kante halten");
});

check("Karte ohne Rand: kein Rahmen behauptet", () => {
  const p = photo({ border: NAVY, frame: null, ground: [150, 150, 148] }), f = S.findCard(p.img);
  assert.strictEqual(f.ok, true, f.reason);
  const r = S.findFrame(S.straighten(p.img, f.corners));
  assert.ok(!r.sureX && !r.sureY);
});

check("Ecken von Hand: grob gesetzt, genau eingerastet", () => {
  const p = photo({ border: WHITE, frame: { l: 3, r: 3, t: 3, b: 3 }, ground: [70, 90, 60] });
  const rough = p.corners.map((c, i) => ({ x: c.x + [8, -7, 6, -9][i], y: c.y + [-6, 7, 8, -5][i] })), s = S.snap(p.img, rough);
  assert.ok(off(s.corners, p.corners) < 0.1, "Ecken " + off(s.corners, p.corners));
});

check("Ansichten: Rand, Kante und Ausschnitt haben die richtige Größe und Lage", () => {
  const p = photo({ border: WHITE, frame: { l: 3, r: 3, t: 3, b: 3 }, ground: [40, 40, 44] });
  const right = S.borderView(p.img, p.corners, "right", -1, 5, 60), at = (v, x, y) => v.data[(y * v.width + x) * 4];
  assert.ok(at(right, 57, 30) < 80 && at(right, 45, 30) > 200, "rechts im Bild liegt die Unterlage, davor der helle Rand");
  const edge = S.edgeView(p.img, p.corners, 3, 2.5, 10);
  assert.deepStrictEqual([edge.width, edge.height], [880, 30]); assert.ok(at(edge, 440, 1) < 80 && at(edge, 440, 15) > 200, "Kartenkante oben");
  assert.strictEqual(S.contrastView(S.crop(p.img, p.corners, 0, 0, 10, 10, 8)).width, 80);
});

if (failed) process.exit(1);
console.log("Bildauswertung: alles in Ordnung.");
