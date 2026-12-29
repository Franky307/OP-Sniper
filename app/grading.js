/* Rules of the grading companies as of December 2026: which grade do centering, corners, edges and surface allow?
   Pure functions without the page, tested in Node (tests/grading_check.js). The result is an upper limit: a grader
   sees more under a lamp and a loupe than a phone photo shows.

   Sources: psacard.com/grades (PSA 10: about 55/45 front, 75/25 back), beckett.com/grading/scale and
   beckett.com/news/walking-bgs-process (subgrades, final grade, Black Label), cgccards.com/card-grading/grading-scale.
   PSA publishes no centering for the lower grades on that page; 9 to 6 are the values commonly used by collectors.

   Levels for corners and edges: 0 flawless, 1 tiny (only enlarged), 2 visible, 3 clear.
   Levels for the surface: 0 nothing, 1 tiny print dot or line, 2 one or two fine scratches, 3 several scratches or
   stains, 4 crease or dent. */
var Grading = (function () {
  "use strict";

  // [grade, worst share allowed on the front, on the back] in percent
  var PSA = [[10, 55, 75], [9, 60, 90], [8, 65, 90], [7, 70, 90], [6, 80, 90], [5, 85, 90], [4, 90, 95], [3, 100, 100]];
  // [subgrade, better direction front, other direction front, back]
  var BGS = [[10, 50, 50, 60], [9.5, 50, 55, 60], [9, 55, 55, 70], [8.5, 60, 60, 80], [8, 65, 65, 90], [7.5, 70, 70, 95], [7, 75, 75, 95], [6, 80, 80, 95], [5, 85, 85, 95], [4, 100, 100, 100]];
  var LEVELS = {  // what a level allows: PSA at best, PSA realistic, BGS subgrade
    corners: [[10, 10, 10], [10, 9, 9.5], [9, 8, 9], [7, 6, 7]],
    edges: [[10, 10, 10], [10, 9, 9.5], [9, 8, 9], [7, 6, 7]],
    surface: [[10, 10, 10], [10, 9, 9.5], [9, 8, 9], [7, 6, 7], [4, 3, 4]]
  };
  var NAMES = { corners: "Ecken", edges: "Kanten", surface: "Oberfläche" };
  var LEVEL_TEXT = {
    corners: ["makellos", "winzige Stelle, nur vergrößert zu sehen", "helle Stelle sichtbar", "deutlich abgenutzt"],
    edges: ["makellos", "winzige Stelle, nur vergrößert zu sehen", "helle Stellen sichtbar", "deutlich abgenutzt"],
    surface: ["nichts zu sehen", "winziger Druckpunkt oder feine Drucklinie", "ein, zwei feine Kratzer", "mehrere Kratzer oder Flecken", "Knick oder Delle"]
  };

  /* PSA prices in Europe (Frankfurt), introductory prices as of December 2026; `max` is the highest value of the graded card. */
  var SERVICES = [{ name: "Value", price: 34.99, max: 450 }, { name: "Standard", price: 49.99, max: 900 },
                  { name: "Priority", price: 69.99, max: 1300 }, { name: "Express", price: 199, max: 2200 }];
  var SHIPPING_SHARE = 5;  // your share of postage and insurance per card when several are sent together

  function known(list) { return list.filter(function (x) { return x !== null && x !== undefined; }); }
  function share(axis, lenient) { return axis ? Math.round(axis.value - (lenient ? axis.error || 0 : 0)) : null; }
  function worst(side, lenient) { var v = known([share(side.x, lenient), share(side.y, lenient)]); return v.length ? Math.max.apply(null, v) : null; }
  function gradeText(g) { return String(g).replace(".", ","); }
  function pair(v) { v = Math.round(v); return v + "/" + (100 - v); }

  function psaCentering(front, back, lenient) {
    var f = worst(front, lenient), b = worst(back, lenient);
    if (f === null && b === null) return null;
    for (var i = 0; i < PSA.length; i++) if ((f === null || f <= PSA[i][1]) && (b === null || b <= PSA[i][2])) return PSA[i][0];
    return 3;
  }
  function bgsCentering(front, back, lenient) {
    var f = known([share(front.x, lenient), share(front.y, lenient)]).sort(function (a, b) { return a - b; }), b = worst(back, lenient);
    if (!f.length && b === null) return null;
    for (var i = 0; i < BGS.length; i++) {
      var r = BGS[i], good = !f.length || (f.length === 1 ? f[0] <= r[2] : f[0] <= r[1] && f[1] <= r[2]);
      if (good && (b === null || b <= r[3])) return r[0];
    }
    return 4;
  }

  /* Final BGS grade: close to the average, at most two half steps above the lowest subgrade; 10 needs three 10s. */
  function bgsFinal(subs) {
    if (!subs.length) return null;
    var low = Math.min.apply(null, subs), sum = subs.reduce(function (a, b) { return a + b; }, 0) / subs.length;
    var half = Math.ceil(sum * 2 - 0.5) / 2;  // nearest half, ties down
    return Math.min(low + 1, half);
  }

  function centeringText(side) {
    var part = function (axis, a, b) { return axis ? pair(axis.value) + " (" + a + "/" + b + ")" : null; };
    return known([part(side.x, "links", "rechts"), part(side.y, "oben", "unten")]).join(", ");
  }

  /* input: {front: {x, y, corners, edges, surface}, back: {...}}; x and y are {value, error} or null. `none`: the card
     has no border on this side, its centering cannot be measured and is not missing. */
  function evaluate(input) {
    var front = input.front || {}, back = input.back || {}, rows = [], open = [], best = 10, likely = 10, flaws = [0, 0, 0, 0, 0];
    [["front", front, "Zentrierung vorn"], ["back", back, "Zentrierung hinten"]].forEach(function (s) {
      var only = s[0] === "front" ? [s[1], {}] : [{}, s[1]], b = psaCentering(only[0], only[1], true), l = psaCentering(only[0], only[1], false);
      if (b === null) { if (!s[1].none) open.push(s[2]); rows.push({ key: s[0], name: s[2], text: s[1].none ? "kein Rand, nicht messbar" : "nicht gemessen", best: null, likely: null }); return; }
      var limit = s[0] === "front" ? "55/45" : "75/25";
      rows.push({ key: s[0], name: s[2], text: centeringText(s[1]), best: b, likely: l, limit: l < 10 ? "PSA 10 erlaubt höchstens " + limit : null });
      best = Math.min(best, b); likely = Math.min(likely, l);
    });
    var subs = {}, level = {};
    ["corners", "edges", "surface"].forEach(function (key) {
      var a = front[key], c = back[key], all = known([a, c]);
      if (all.length < 2) open.push(NAMES[key] + (all.length ? (a === null || a === undefined ? " vorn" : " hinten") : ""));
      if (!all.length) { level[key] = null; subs[key] = null; rows.push({ key: key, name: NAMES[key], text: "nicht bewertet", best: null, likely: null }); return; }
      var n = Math.max.apply(null, all), rule = LEVELS[key][n], where = all.length < 2 || !n ? "" : a === n && c === n ? "vorn und hinten: " : a === n ? "vorn: " : "hinten: ";
      level[key] = n; subs[key] = rule[2];
      for (var i = 1; i <= n; i++) flaws[i]++;
      rows.push({ key: key, name: NAMES[key], text: where + LEVEL_TEXT[key][n], best: rule[0], likely: rule[1] });
      best = Math.min(best, rule[0]); likely = Math.min(likely, rule[1]);
    });
    // several flaws together cost more than each one alone (PSA 9 allows only one minor flaw)
    if (flaws[1] >= 2) best = Math.min(best, 9);
    if (flaws[1] >= 3) likely = Math.min(likely, 8);
    if (flaws[2] >= 2) { best = Math.min(best, 8); likely = Math.min(likely, 7); }
    if (flaws[3] >= 2) { best = Math.min(best, 6); likely = Math.min(likely, 5); }
    likely = Math.min(likely, best);

    subs.centering = bgsCentering(front, back, false);
    var order = [subs.centering, subs.corners, subs.edges, subs.surface], list = known(order), final = bgsFinal(list);
    var measured = rows.some(function (r) { return r.best !== null; });
    return { psa: measured ? { best: best, likely: likely } : null, rows: rows, open: open,
             bgs: list.length ? { centering: subs.centering, corners: subs.corners, edges: subs.edges, surface: subs.surface, grade: final } : null,
             blackLabel: blackLabel(front, back, level), cgc: cgc(front, back, level, best) };
  }

  /* Black Label = all four BGS subgrades 10: front 50/50 in both directions, everything else flawless. */
  function blackLabel(front, back, level) {
    var why = [], missing = [], tight = [];
    var f = worst(front, true), b = worst(back, true);
    if (f === null) { if (front.none) tight.push("vorn ohne Rand, dort schätzt Beckett die Mitte am Motiv"); else missing.push("Zentrierung vorn"); }
    else if (f > 50) why.push("vorn " + pair(worst(front)) + ", nötig ist 50/50");
    else if (worst(front) > 50) tight.push("vorn " + pair(worst(front)) + " gemessen, nötig ist 50/50");
    if (b === null) { if (back.none) tight.push("hinten nicht messbar"); else missing.push("Zentrierung hinten"); }
    else if (b > 60) why.push("hinten " + pair(worst(back)) + ", erlaubt sind höchstens 60/40");
    else if (worst(back) > 55) tight.push("hinten " + pair(worst(back)) + ", sicher ist es erst bis 55/45");
    ["corners", "edges", "surface"].forEach(function (key) {
      if (level[key] === null) missing.push(NAMES[key]);
      else if (level[key] > 0) why.push(NAMES[key] + ": " + LEVEL_TEXT[key][level[key]]);
    });
    return { possible: !why.length && !missing.length, excluded: why.length > 0, why: why, missing: missing, tight: tight };
  }

  function cgc(front, back, level, best) {
    var perfect = level.corners === 0 && level.edges === 0 && level.surface === 0, f = worst(front, true), b = worst(back, true);
    if (perfect && f !== null && f <= 50 && b !== null && b <= 60) return { grade: 10, label: "Pristine 10 möglich" };
    return { grade: best, label: best === 10 ? "Gem Mint 10 möglich" : "höchstens " + best };
  }

  /* Headline for the result. */
  function psaText(p) {
    if (!p) return "Noch keine Einschätzung";
    if (p.best === p.likely) return p.best === 10 ? "PSA 10 möglich" : "PSA " + p.best;
    return p.best === 10 && p.likely === 9 ? "PSA 9, mit Glück 10" : "PSA " + p.likely + " bis " + p.best;
  }

  /* Cheapest PSA service for the value of the graded card, or null above the highest limit. */
  function serviceFor(value) {
    for (var i = 0; i < SERVICES.length; i++) if (!value || value <= SERVICES[i].max) return SERVICES[i];
    return null;
  }

  /* Is grading worth it? raw: value today, p10 and p9: price as PSA 10 and 9, cost per card, best: highest grade possible. */
  function worth(v) {
    var paid = v.raw + v.cost, out = { win10: v.p10 ? v.p10 - paid : null, win9: v.p9 ? v.p9 - paid : null, chance: null, verdict: null, cls: "" };
    if (!(v.raw > 0) || !(v.cost > 0)) return out;
    if (v.best && v.best < 9) return Object.assign(out, { verdict: "Mit einer Note unter 9 ist die Karte meist weniger wert als ungegradet.", cls: "skip" });
    if (v.best === 9) {
      if (!v.p9) return Object.assign(out, { verdict: "Eine 10 ist nicht drin. Trag den Preis als PSA 9 ein.", cls: "" });
      return Object.assign(out, out.win9 > 0 ? { verdict: "Auch mit einer 9 bist du im Plus.", cls: "buy" } : { verdict: "Mit einer 9 machst du Verlust.", cls: "skip" });
    }
    if (!(v.p10 > 0)) return out;
    var p9 = v.p9 || v.raw * 0.9;  // without a price: a 9 is usually worth a little less than the ungraded card
    if (p9 >= paid) return Object.assign(out, { chance: 0, verdict: "Schon mit einer 9 bist du im Plus.", cls: "buy" });
    if (v.p10 <= paid) return Object.assign(out, { chance: 1, verdict: "Selbst eine 10 deckt die Kosten nicht.", cls: "skip" });
    out.chance = (paid - p9) / (v.p10 - p9);
    out.verdict = "Rechnet sich, wenn mindestens " + Math.ceil(out.chance * 100) + " von 100 solchen Karten eine 10 werden.";
    out.cls = out.chance <= 0.4 ? "buy" : out.chance <= 0.65 ? "straw" : "skip";
    return out;
  }

  return { evaluate: evaluate, bgsFinal: bgsFinal, psaText: psaText, pair: pair, gradeText: gradeText, serviceFor: serviceFor, worth: worth,
           SERVICES: SERVICES, SHIPPING_SHARE: SHIPPING_SHARE, LEVEL_TEXT: LEVEL_TEXT };
})();
if (typeof module !== "undefined") module.exports = Grading;
