/* Grading-Check: photograph both sides of a card, measure the centering, rate corners, edges and surface, and see which
   grade is possible at PSA and whether a BGS Black Label is still in reach. Plus the calculator "Lohnt sich das Graden?".
   Uses CardScan (picture), Grading (rules) and the helpers of index.html (h, icon, chip, money, toast, ...).
   Photos stay in the memory of this page: nothing is uploaded, and only the result can be remembered. */
var Grader = (function () {
  "use strict";
  var KEY = "opsniper.grader.v1", KEEP = 30;
  var STEPS = [["front", "Vorn"], ["back", "Hinten"], ["surface", "Oberfläche"], ["result", "Ergebnis"]];
  var LEVELS = [["0", "Makellos"], ["1", "Winzig"], ["2", "Sichtbar"], ["3", "Deutlich"]];
  var LEVEL_HELP = { 0: "Auch vergrößert ist nichts zu sehen.", 1: "Nur in der Vergrößerung zu sehen, nicht mit bloßem Auge.", 2: "Mit bloßem Auge zu sehen, eine oder zwei Stellen.", 3: "Deutlich zu sehen oder an mehreren Stellen." };
  var SURFACE = ["Nichts zu sehen", "Winziger Druckpunkt oder feine Drucklinie", "Ein, zwei feine Kratzer", "Mehrere Kratzer, Flecken oder matt", "Knick, Delle oder Riss"];
  var OUT = -1.2;     // how far the enlarged border shows the background, in mm
  var g = null, box = null, before = null, idle = null;

  function newSide() {
    return { img: null, preview: null, found: null, card: null, canvas: null, contrast: null, frame: null, to: 5.3, x: "open", y: "open",
             corners: null, edges: null, surface: null, wear: null, advice: null, notes: [], placing: null };
  }
  function newCheck(card) { return { card: card || null, step: "front", front: newSide(), back: newSide(), look: { side: "front", contrast: false, zoom: 1, x: 0.5, y: 0.5 }, calc: {}, busy: null, problem: null }; }

  /* ---------- open and close ---------- */

  function open(card, step) {
    clearTimeout(idle);
    var running = g && (g.front.img || g.back.img);
    if (!running || (card && (!g.card || g.card.id !== card.id))) g = newCheck(card);
    if (step) g.step = step;
    if (!box) {
      before = document.activeElement;
      box = h("div", { class: "grader", role: "dialog", "aria-modal": "true", "aria-label": "Grading-Check" });
      box.addEventListener("keydown", function (ev) { if (ev.key === "Escape") close(); });
      document.body.appendChild(box);
      document.documentElement.classList.add("grader-open");
      ["header", "main", "nav"].forEach(function (t) { var e = document.querySelector(t); if (e) e.inert = true; });
      history.pushState({ grader: true }, "");
    }
    render(true);
  }
  function close() { if (box) history.back(); }
  function closed() {
    if (!box) return;
    box.remove(); box = null;
    document.documentElement.classList.remove("grader-open");
    ["header", "main", "nav"].forEach(function (t) { var e = document.querySelector(t); if (e) e.inert = false; });
    if (before && before.focus && document.contains(before)) before.focus();
    idle = setTimeout(function () { if (!box) g = null; }, 600000);  // photos need much memory: forget them after 10 minutes
  }
  window.addEventListener("popstate", closed);

  function go(step) { g.step = step; g.problem = null; render(true); }

  /* ---------- picture ---------- */

  function readPhoto(file) {
    return new Promise(function (ok, fail) {
      var url = URL.createObjectURL(file), pic = new Image();
      pic.onload = function () {
        try {
          var f = Math.min(1, 3600 / Math.max(pic.naturalWidth, pic.naturalHeight)), w = Math.round(pic.naturalWidth * f), hh = Math.round(pic.naturalHeight * f);
          var c = document.createElement("canvas"); c.width = w; c.height = hh;
          var x = c.getContext("2d", { willReadFrequently: true }); x.imageSmoothingQuality = "high"; x.drawImage(pic, 0, 0, w, hh);
          var data = x.getImageData(0, 0, w, hh), p = document.createElement("canvas"), k = Math.min(1, 1000 / Math.max(w, hh));
          p.width = Math.round(w * k); p.height = Math.round(hh * k);
          var px = p.getContext("2d"); px.imageSmoothingQuality = "high"; px.drawImage(c, 0, 0, p.width, p.height);
          c.width = c.height = 0;  // free the big canvas, Safari keeps it otherwise
          ok({ img: data, preview: p });
        } catch (e) { fail(e); }
        URL.revokeObjectURL(url);
      };
      pic.onerror = function () { URL.revokeObjectURL(url); fail(new Error("kein Bild")); };
      pic.src = url;
    });
  }
  function canvasOf(part) {
    var c = document.createElement("canvas"); c.width = part.width; c.height = part.height;
    c.getContext("2d").putImageData(new ImageData(part.data, part.width, part.height), 0, 0);
    return c;
  }
  function later(fn) { requestAnimationFrame(function () { setTimeout(fn, 30); }); }  // paint the message first

  function takePhoto(name, file) {
    if (!file) return;
    g.busy = "Foto wird gelesen …"; g.problem = null; render(true);
    var check = g;
    readPhoto(file).then(function (photo) {
      if (g !== check) return;
      var s = newSide(); s.img = photo.img; s.preview = photo.preview; s.surface = g[name].surface;
      g[name] = s; g.busy = "Karte wird gesucht …"; render();
      later(function () {
        s.found = CardScan.findCard(s.img);
        if (!s.found.corners) s.found.corners = middle(s.img);
        if (!s.found.ok) { s.placing = s.found.corners.map(function (p) { return { x: p.x, y: p.y }; }); g.busy = null; render(true); return; }
        measure(s);
      });
    }).catch(function () {
      if (g !== check) return;
      g.busy = null; g.problem = "Das Bild lässt sich nicht öffnen. Nimm ein neues Foto auf oder wähle ein JPG."; render(true);
    });
  }
  function middle(img) {  // starting position for corners set by hand
    var hh = Math.min(img.height * 0.8, img.width * 0.8 * 88 / 63), w = hh * 63 / 88, x = (img.width - w) / 2, y = (img.height - hh) / 2;
    return [{ x: x, y: y }, { x: x + w, y: y }, { x: x + w, y: y + hh }, { x: x, y: y + hh }];
  }
  function measure(s) {
    g.busy = "Karte wird vermessen …"; render();
    later(function () {
      var card = CardScan.straighten(s.img, s.found.corners, 16), f = CardScan.findFrame(card), w = CardScan.wear(card);
      s.card = card; s.canvas = canvasOf(card); s.contrast = null; s.wear = w; s.views = null;
      s.frame = { left: [0, f.left], right: [0, f.right], top: [0, f.top], bottom: [0, f.bottom] };
      s.x = f.sureX ? "set" : "open"; s.y = f.sureY ? "set" : "open"; s.turn = f.turn;
      s.to = Math.max(5.3, Math.min(12, Math.max(f.left, f.right, f.top, f.bottom) + 1.6));
      s.plain = f.sureX || f.sureY;  // art up to the edge is full of light spots: no suggestion there
      s.advice = s.plain ? CardScan.wearLevels(w) : { corners: null, edges: null }; s.corners = s.advice.corners; s.edges = s.advice.edges;
      s.notes = CardScan.photoNotes(s.found, card);
      g.busy = null; render(true);
    });
  }

  /* ---------- values ---------- */

  function axis(s, which) {
    if (!s.img || !s.frame || s[which] !== "set") return null;
    var a = s.frame[which === "x" ? "left" : "top"], b = s.frame[which === "x" ? "right" : "bottom"], c = CardScan.centering(a[1] - a[0], b[1] - b[0]);
    if (c) { c.first = a[1] - a[0] > b[1] - b[0]; if (s.found.bow > CardScan.BENT) c.error += 1; }
    return c;
  }
  function evaluation() {
    var part = function (s) { return { x: axis(s, "x"), y: axis(s, "y"), none: s.x === "none" && s.y === "none", corners: s.corners, edges: s.edges, surface: s.surface }; };
    return Grading.evaluate({ front: part(g.front), back: part(g.back) });
  }
  function psaLimit(name, c) {  // grade the centering alone allows
    var side = { x: c, y: null }, r = Grading.evaluate(name === "front" ? { front: side } : { back: side });
    return r.rows[name === "front" ? 0 : 1].likely;
  }
  function nameOf(card) { return card.title + (card.code && compact(card.title).indexOf(compact(card.code)) < 0 ? " (" + card.code + ")" : ""); }
  function gradeCls(n) { return n === null ? "" : n >= 10 ? "kelp" : n >= 9 ? "straw" : "red"; }
  function number(input) { var v = OfferText.amount(String(input.value).replace(/[€\s]/g, "")); return v === null || isNaN(v) ? null : v; }

  /* ---------- page ---------- */

  function button(text, cls, fn) { var b = h("button", { type: "button", class: cls, text: text }); b.addEventListener("click", function () { fn(b); }); return b; }
  function head(title, text) { return h("div", { class: "g-head" }, h("h3", { text: title }), text ? h("p", { text: text }) : null); }

  function render(top) {
    if (!box) return;
    var keep = box.scrollTop;
    box.textContent = "";
    var bar = h("div", { class: "g-bar" }, h("h2", { tabindex: "-1", text: "Grading-Check" }), button("Schließen", "g-close", close));
    var steps = h("ol", { class: "g-steps", "aria-label": "Schritte" }, STEPS.map(function (s) {
      var done = s[0] === "front" ? !!g.front.card : s[0] === "back" ? !!g.back.card : s[0] === "surface" ? g.front.surface !== null && g.back.surface !== null : false;
      var b = button(s[1], done ? "done" : null, function () { if (!g.busy) go(s[0]); });
      if (g.step === s[0]) b.setAttribute("aria-current", "step");
      return h("li", null, b);
    }));
    box.appendChild(h("div", { class: "g-top" }, bar, steps));
    var page = h("div", { class: "g-page" });
    box.appendChild(page);
    if (g.busy) page.appendChild(h("p", { class: "g-busy", role: "status", text: g.busy }));
    else if (g.step === "front" || g.step === "back") sidePage(page, g.step);
    else if (g.step === "surface") surfacePage(page);
    else resultPage(page);
    box.scrollTop = top ? 0 : keep;
    if (top) bar.firstChild.focus({ preventScroll: true });
  }

  /* ---------- steps 1 and 2: one side of the card ---------- */

  function photoButtons(name, again) {
    var row = h("div", { class: "g-btns" });
    [["Foto aufnehmen", "environment"], ["Bild wählen", null]].forEach(function (o, i) {
      var input = h("input", { type: "file", accept: "image/*", capture: o[1], class: "g-file", tabindex: "-1", "aria-hidden": "true" });
      input.addEventListener("change", function () { takePhoto(name, input.files && input.files[0]); });
      row.appendChild(input);
      row.appendChild(button(again && !i ? "Neues Foto" : o[0], i || again ? "g-btn ghost" : "g-btn", function () { input.value = ""; input.click(); }));
    });
    return row;
  }

  function sidePage(page, name) {
    var s = g[name], front = name === "front";
    if (g.problem) page.appendChild(h("div", { class: "notice", text: g.problem }));
    if (!s.img) {
      page.appendChild(head(front ? "Vorderseite fotografieren" : "Rückseite fotografieren", g.card ? nameOf(g.card) : null));
      page.appendChild(h("ul", { class: "g-tips" }, [
        "Karte ohne Hülle flach auf eine matte, dunkle Unterlage legen, zum Beispiel ein Mousepad.",
        "Handy gerade darüber halten, bis die Karte das Bild fast ausfüllt. Alle vier Ecken müssen drauf sein.",
        "Helles, gleichmäßiges Licht, am besten am Fenster. Kein Blitz, keine Spiegelung auf der Karte.",
        "Auf die Karte tippen, damit sie scharf wird."].map(function (t) { return h("li", { text: t }); })));
      page.appendChild(photoButtons(name, false));
      page.appendChild(h("p", { class: "plain", text: "Die Fotos bleiben auf deinem Handy. Sie werden nicht hochgeladen und nicht gespeichert." }));
      return;
    }
    if (s.placing) { placePage(page, s); return; }
    photoStatus(page, name, s);
    centeringPart(page, name, s);
    cornersPart(page, s);
    edgesPart(page, s);
    page.appendChild(h("div", { class: "g-foot" }, button(front ? "Weiter zur Rückseite" : "Weiter zur Oberfläche", "g-btn", function () { go(front ? "back" : "surface"); })));
  }

  function outline(canvas, preview, img, corners) {
    var x = canvas.getContext("2d"), k = canvas.width / img.width;
    x.drawImage(preview, 0, 0, canvas.width, canvas.height);
    x.beginPath(); corners.forEach(function (p, i) { if (i) x.lineTo(p.x * k, p.y * k); else x.moveTo(p.x * k, p.y * k); }); x.closePath();
    x.lineWidth = 5; x.strokeStyle = "rgba(20,38,61,.75)"; x.stroke(); x.lineWidth = 2.5; x.strokeStyle = "#F2B705"; x.stroke();
  }
  function photoStatus(page, name, s) {
    var c = h("canvas", { width: "240", height: String(Math.round(240 * s.img.height / s.img.width)), role: "img", "aria-label": "Foto mit dem gefundenen Umriss der Karte" });
    outline(c, s.preview, s.img, s.found.corners);
    var side = h("div", null, h("b", { text: "Karte gefunden" }), h("p", { text: s.notes.length ? "Das Foto lässt sich verbessern:" : "Das Foto ist scharf und groß genug." }),
      s.notes.length ? h("ul", null, s.notes.map(function (t) { return h("li", { text: t }); })) : null);
    var row = photoButtons(name, true);
    row.appendChild(button("Ecken selbst setzen", "linkbtn", function () { s.placing = s.found.corners.map(function (p) { return { x: p.x, y: p.y }; }); render(true); }));
    page.appendChild(h("div", { class: "g-photo" }, c, side));
    page.appendChild(row);
  }

  /* Corners set by hand: drag four handles, a loupe shows the place enlarged. */
  function placePage(page, s) {
    page.appendChild(head("Ecken auf die Karte setzen", (s.found.reason ? s.found.reason + " " : "") + "Zieh die vier Punkte auf die Ecken der Karte. Bei runden Ecken dorthin, wo sich die geraden Kanten treffen würden."));
    var ratio = s.img.height / s.img.width, w = 720, c = h("canvas", { width: String(w), height: String(Math.round(w * ratio)) });
    var loupe = h("canvas", { width: "240", height: "240", class: "g-loupe", hidden: "" }), wrap = h("div", { class: "g-place" }, c, loupe), marks = [];
    var names = ["oben links", "oben rechts", "unten rechts", "unten links"];
    var draw = function () {
      outline(c, s.preview, s.img, s.placing);
      s.placing.forEach(function (p, i) { marks[i].style.left = p.x / s.img.width * 100 + "%"; marks[i].style.top = p.y / s.img.height * 100 + "%"; });
    };
    var show = function (i) {  // 12 times the size of the card part around the corner
      var p = s.placing[i], r = s.img.width / 24, x = loupe.getContext("2d"), k = s.preview.width / s.img.width;
      x.fillStyle = "#14263D"; x.fillRect(0, 0, 240, 240);
      var part = photoPart(s.img, p.x - r, p.y - r, 2 * r, 240); x.putImageData(part, 0, 0);
      x.strokeStyle = "#F2B705"; x.lineWidth = 2; x.beginPath(); x.moveTo(120, 0); x.lineTo(120, 240); x.moveTo(0, 120); x.lineTo(240, 120); x.stroke();
      loupe.hidden = false; loupe.classList.toggle("right", p.x * k < s.preview.width / 2);
    };
    s.placing.forEach(function (p, i) {
      var m = h("button", { type: "button", class: "g-mark", "aria-label": "Ecke " + names[i] + ", mit Pfeiltasten verschieben" }), from = null;
      m.addEventListener("pointerdown", function (ev) { from = { x: ev.clientX, y: ev.clientY, px: s.placing[i].x, py: s.placing[i].y }; m.setPointerCapture(ev.pointerId); show(i); ev.preventDefault(); });
      m.addEventListener("pointermove", function (ev) {
        if (!from) return;
        var k = s.img.width / c.getBoundingClientRect().width;
        s.placing[i] = { x: clamp(from.px + (ev.clientX - from.x) * k, 0, s.img.width - 1), y: clamp(from.py + (ev.clientY - from.y) * k, 0, s.img.height - 1) };
        draw(); show(i);
      });
      ["pointerup", "pointercancel"].forEach(function (t) { m.addEventListener(t, function () { from = null; loupe.hidden = true; }); });
      m.addEventListener("keydown", function (ev) {
        var d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[ev.key]; if (!d) return;
        ev.preventDefault(); var k = s.img.width / 700; s.placing[i] = { x: s.placing[i].x + d[0] * k, y: s.placing[i].y + d[1] * k }; draw(); show(i);
      });
      m.addEventListener("blur", function () { loupe.hidden = true; });
      marks.push(m); wrap.appendChild(m);
    });
    draw();
    page.appendChild(wrap);
    var row = photoButtons(g.step, true);
    row.insertBefore(button("Übernehmen", "g-btn", function () {
      s.found = CardScan.snap(s.img, s.placing); s.placing = null; measure(s);
    }), row.firstChild);
    page.appendChild(row);
  }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function photoPart(img, x, y, size, out) {  // square part of the photo as ImageData, nearest pixel
    var d = new ImageData(out, out), k = size / out;
    for (var j = 0, o = 0; j < out; j++) {
      var yy = Math.floor(y + j * k);
      for (var i = 0; i < out; i++, o += 4) {
        var xx = Math.floor(x + i * k), inside = xx >= 0 && yy >= 0 && xx < img.width && yy < img.height, p = (yy * img.width + xx) * 4;
        d.data[o] = inside ? img.data[p] : 20; d.data[o + 1] = inside ? img.data[p + 1] : 38; d.data[o + 2] = inside ? img.data[p + 2] : 61; d.data[o + 3] = 255;
      }
    }
    var tones = []; for (var q = 0; q < d.data.length; q += 164) tones.push(d.data[q] + d.data[q + 1] + d.data[q + 2]);
    var gain = clamp(300 / Math.max(1, tones.sort(function (a, b) { return a - b; })[tones.length >> 1]), 1, 4);  // dark on dark: brighten
    if (gain > 1.2) for (var z = 0; z < d.data.length; z += 4) { d.data[z] *= gain; d.data[z + 1] *= gain; d.data[z + 2] *= gain; }
    return d;
  }

  /* Centering: the borders of two opposite sides next to each other, with a line on the card edge and one on the frame. */
  function centeringPart(page, name, s) {
    var both = function (state) { return button(state === "none" ? "Karte ohne Rand" : "Doch messen", state === "none" ? "g-btn ghost" : "linkbtn", function () { s.x = s.y = state; render(); }); };
    if (s.x === "none" && s.y === "none") {
      page.appendChild(head("Zentrierung", name === "front" ? "Ohne Rand lässt sich vorn nichts messen. Grader schätzen die Mitte dann am Motiv und schauen auf die Rückseite." : "Die Rückseite zählt nicht mit."));
      page.appendChild(both("open"));
      return;
    }
    page.appendChild(head("Zentrierung", "Je zwei Ränder nebeneinander, stark vergrößert. Weiß ist die Kartenkante, Gelb die Innenkante des Rands. Sitzt eine Linie falsch, zieh sie am Punkt zurecht."));
    if (s.x === "open" && s.y === "open") page.appendChild(h("div", { class: "notice warn" }, "Die App findet keinen Rand. Full Arts und viele Parallels haben keinen. ", h("div", { class: "g-btns" }, both("none"))));
    [["x", "Links und rechts", ["left", "right"]], ["y", "Oben und unten", ["top", "bottom"]]].forEach(function (p) { page.appendChild(borderPair(name, s, p[0], p[1], p[2])); });
    if (s.turn >= 0.3) page.appendChild(h("p", { class: "plain", text: "Der Druck liegt leicht schräg zur Kante. Das zieht ein Grader zusätzlich ab." }));
  }
  function borderPair(name, s, which, title, sides) {
    var value = h("b", { class: "g-num" }), note = h("span", { class: "g-note" }), verdict = h("span"), off = button("", "linkbtn", function () { s[which] = s[which] === "none" ? "set" : "none"; update(); });
    var pair = h("div", { class: "g-pair" }), out = h("div", { class: "g-axis" }, h("div", { class: "g-axis-head" }, h("span", { class: "g-name", text: title }), value, verdict), pair, h("div", { class: "g-axis-foot" }, note, off));
    var update = function () {
      var c = axis(s, which); pair.classList.toggle("off", s[which] === "none");
      value.textContent = c ? Grading.pair(c.value) : "–";
      verdict.textContent = ""; note.textContent = "";
      if (c) {
        var n = psaLimit(name, c), v = Math.round(c.value);
        verdict.appendChild(chip(n >= 10 ? (name === "front" && v <= 50 ? "reicht für ein Black Label" : "reicht für PSA 10") : "höchstens PSA " + n, gradeCls(n)));
        note.textContent = (v <= 50 ? "genau mittig" : { left: c.first ? "links breiter" : "rechts breiter", top: c.first ? "oben breiter" : "unten breiter" }[sides[0]]) + ", ± " + Math.max(1, Math.round(c.error));
      } else note.textContent = s[which] === "none" ? "Zählt nicht mit." : "Hat die Karte hier einen Rand, schieb die gelben Linien auf seine Innenkante.";
      off.textContent = s[which] === "none" ? "Doch werten" : c ? "Nicht werten" : ""; off.hidden = !off.textContent;
    };
    sides.forEach(function (side) { pair.appendChild(borderStrip(s, side, which, update)); });
    update();
    return out;
  }
  function borderStrip(s, side, which, update) {
    s.views = s.views || {};
    if (!s.views[side]) s.views[side] = canvasOf(CardScan.borderView(s.img, s.found.corners, side, OUT, s.to, 300));
    var flat = side === "top" || side === "bottom", far = side === "right" || side === "bottom", names = { left: "links", right: "rechts", top: "oben", bottom: "unten" };
    var strip = h("div", { class: "g-strip" + (flat ? " flat" : "") }, s.views[side]);
    [0, 1].forEach(function (n) {
      var line = h("div", { class: "g-line " + (n ? "frame" : "edge") + (far ? " far" : "") }), knob = h("button", { type: "button", class: "g-knob", role: "slider", "aria-orientation": flat ? "vertical" : "horizontal",
        "aria-label": (n ? "Innenkante des Rands " : "Kartenkante ") + names[side], "aria-valuemin": String(OUT), "aria-valuemax": String(s.to) }), from = null;
      var place = function () {
        var p = (s.frame[side][n] - OUT) / (s.to - OUT); if (far) p = 1 - p;
        line.style[flat ? "top" : "left"] = p * 100 + "%";
        knob.setAttribute("aria-valuenow", s.frame[side][n].toFixed(2)); knob.setAttribute("aria-valuetext", s.frame[side][n].toFixed(2).replace(".", ",") + " mm");
      };
      var move = function (mm) {
        var other = s.frame[side][1 - n];
        s.frame[side][n] = n ? clamp(mm, other + 0.1, s.to - 0.05) : clamp(mm, OUT + 0.05, other - 0.1);
        s[which] = "set"; place(); update();
      };
      knob.addEventListener("pointerdown", function (ev) { from = { at: flat ? ev.clientY : ev.clientX, mm: s.frame[side][n] }; knob.setPointerCapture(ev.pointerId); ev.preventDefault(); knob.focus({ preventScroll: true }); });
      knob.addEventListener("pointermove", function (ev) {
        if (!from) return;
        var r = strip.getBoundingClientRect(), d = ((flat ? ev.clientY : ev.clientX) - from.at) / (flat ? r.height : r.width) * (s.to - OUT);
        move(from.mm + (far ? -d : d));
      });
      ["pointerup", "pointercancel"].forEach(function (t) { knob.addEventListener(t, function () { from = null; }); });
      knob.addEventListener("keydown", function (ev) {
        var d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[ev.key]; if (!d) return;
        ev.preventDefault(); move(s.frame[side][n] + (far ? -d : d) * 0.05);
      });
      place(); line.appendChild(knob); strip.appendChild(line);
    });
    return strip;
  }

  /* Rating of corners and edges: the app suggests, you decide with the enlarged pictures. */
  function rating(s, key, title, hint) {
    var help = h("p", { class: "g-help" }), seg = h("div", { class: "seg big g-seg", role: "group", "aria-label": title });
    var update = function () {
      seg.childNodes.forEach(function (b, i) { b.setAttribute("aria-pressed", s[key] === i ? "true" : "false"); });
      help.textContent = s[key] === null ? "Bitte in der Vergrößerung ansehen und wählen." : LEVEL_HELP[s[key]];
    };
    LEVELS.forEach(function (l) { seg.appendChild(button(l[1], null, function () { s[key] = Number(l[0]); update(); })); });
    update();
    return h("div", { class: "g-rate" }, h("p", { class: "g-hint", text: hint }), seg, help);
  }
  function clusters(spots, gap) {  // neighbouring light spots become one mark
    var out = [];
    spots.forEach(function (p) {
      var c = out.filter(function (o) { return Math.hypot(o.x - p.x, o.y - p.y) < gap; })[0];
      if (c) { c.x = (c.x * c.n + p.x) / (c.n + 1); c.y = (c.y * c.n + p.y) / (c.n + 1); c.n++; } else out.push({ x: p.x, y: p.y, n: 1 });
    });
    return out;
  }
  function ring(x, cx, cy, r) { x.beginPath(); x.arc(cx, cy, r, 0, 7); x.lineWidth = 4; x.strokeStyle = "rgba(20,38,61,.8)"; x.stroke(); x.lineWidth = 2; x.strokeStyle = "#F2B705"; x.stroke(); }
  function mmText(v) { return (Math.round(v * 10) / 10).toFixed(1).replace(".", ",") + " mm"; }

  function cornersPart(page, s) {
    var A = 5.6, k = 44, W = CardScan.W, H = CardScan.H, names = ["oben links", "oben rechts", "unten rechts", "unten links"], at = [[-0.6, -0.6], [W + 0.6 - A, -0.6], [W + 0.6 - A, H + 0.6 - A], [-0.6, H + 0.6 - A]];
    page.appendChild(head("Ecken", "Achte auf weiße Stellen, runde oder gestauchte Spitzen. Gelbe Kreise zeigen, wo die App etwas Helles gefunden hat."));
    var marks = clusters(s.wear.spots, 1.1), grid = h("div", { class: "g-corners" });
    [0, 1, 3, 2].forEach(function (n) {
      var c = canvasOf(CardScan.crop(s.img, s.found.corners, at[n][0], at[n][1], A, A, k)), x = c.getContext("2d");
      marks.forEach(function (m) { var px = (m.x - at[n][0]) * k, py = (m.y - at[n][1]) * k; if (px > 0 && py > 0 && px < c.width && py < c.height && s.wear.corners[n] > 0) ring(x, px, py, 0.75 * k); });
      c.setAttribute("role", "img"); c.setAttribute("aria-label", "Ecke " + names[n]);
      grid.appendChild(h("figure", null, c, h("figcaption", { text: names[n] })));
    });
    page.appendChild(grid);
    var worst = Math.max.apply(null, s.wear.corners), where = names[s.wear.corners.indexOf(worst)];
    page.appendChild(rating(s, "corners", "Zustand der Ecken", s.advice.corners === null ? blind(s) : worst < 0.3 ? "Die App findet keine hellen Stellen." : "Die App findet Helles " + where + ", rund " + mmText(worst) + " lang."));
  }

  function blind(s) {  // why there is no suggestion
    return !s.plain ? "Ohne einfarbigen Rand kann die App Abnutzung nicht vom Bild unterscheiden." : s.wear.pale ? "Auf dem hellen Rand erkennt die App keine Abnutzung."
      : s.wear.glow ? "Auf der hellen Unterlage erkennt die App keine Abnutzung. Eine dunkle hilft." : "Hier ist die App nicht sicher.";
  }

  function edgesPart(page, s) {
    var names = ["Oben", "Rechts", "Unten", "Links"], depth = 2.6, k = 28, marks = clusters(s.wear.spots, 1.4);
    page.appendChild(head("Kanten", "Jede Kante der Länge nach, zum Wischen. Oben im Bild ist die Kartenkante."));
    names.forEach(function (label, n) {
      var len = n % 2 ? CardScan.H : CardScan.W, c = canvasOf(CardScan.edgeView(s.img, s.found.corners, n, depth, k)), x = c.getContext("2d"), first = null;
      var along = [function (m) { return [m.x, m.y]; }, function (m) { return [m.y, CardScan.W - m.x]; }, function (m) { return [CardScan.W - m.x, CardScan.H - m.y]; }, function (m) { return [CardScan.H - m.y, m.x]; }][n];
      marks.forEach(function (m) { var p = along(m); if (p[1] > 1 || p[0] < 3.4 || p[0] > len - 3.4) return; ring(x, p[0] * k, (p[1] + 0.5) * k, 0.8 * k); if (first === null || p[0] < first) first = p[0]; });
      c.setAttribute("role", "img"); c.setAttribute("aria-label", "Kante " + label.toLowerCase());
      var scroll = h("div", { class: "g-edge", tabindex: "0", role: "region", "aria-label": "Kante " + label.toLowerCase() + ", wischen" }, c);
      page.appendChild(h("div", { class: "g-edge-row" }, h("span", { text: label }), scroll));
      if (first !== null) later(function () { scroll.scrollLeft = Math.max(0, first / len * scroll.scrollWidth - scroll.clientWidth / 2); });
    });
    var known = s.wear.edges.filter(function (e) { return e !== null; }), sum = known.reduce(function (a, b) { return a + b; }, 0);
    page.appendChild(rating(s, "edges", "Zustand der Kanten", s.advice.edges === null ? blind(s) : sum < 0.5 ? "Die App findet keine hellen Stellen." : "Die App findet helle Stellen, zusammen rund " + mmText(sum) + "."));
  }

  /* ---------- step 3: surface ---------- */

  function surfacePage(page) {
    var L = g.look, sides = ["front", "back"].filter(function (n) { return g[n].card; });
    page.appendChild(head("Oberfläche", "Halte die Karte schräg unter eine Lampe und kipp sie langsam. Kratzer, Dellen und Drucklinien blitzen dabei auf. Ein Foto zeigt davon nur einen Teil."));
    if (sides.length) {
      if (sides.indexOf(L.side) < 0) L.side = sides[0];
      var s = g[L.side], view = s.canvas;
      if (L.contrast) { if (!s.contrast) s.contrast = canvasOf(CardScan.contrastView(s.card)); view = s.contrast; }
      var pick = function (key, options) {
        var seg = h("div", { class: "seg", role: "group" });
        options.forEach(function (o) { var b = button(o[1], null, function () { L[key] = o[0]; render(); }); b.setAttribute("aria-pressed", L[key] === o[0] ? "true" : "false"); seg.appendChild(b); });
        return seg;
      };
      view.style.width = L.zoom * 100 + "%"; view.setAttribute("role", "img"); view.setAttribute("aria-label", (L.side === "front" ? "Vorderseite" : "Rückseite") + (L.contrast ? " mit starkem Kontrast" : ""));
      page.appendChild(h("div", { class: "g-tools" }, sides.length > 1 ? pick("side", [["front", "Vorn"], ["back", "Hinten"]]) : null, pick("contrast", [[false, "Farbe"], [true, "Kontrast"]]), pick("zoom", [[1, "Ganz"], [2.5, "Nah"], [5, "Lupe"]])));
      var frame = h("div", { class: "g-view", tabindex: "0", role: "region", "aria-label": "Karte zum Verschieben" }, view);
      page.appendChild(frame);
      later(function () {  // keep the place when the zoom or the side changes
        frame.scrollLeft = L.x * frame.scrollWidth - frame.clientWidth / 2; frame.scrollTop = L.y * frame.scrollHeight - frame.clientHeight / 2;
        frame.addEventListener("scroll", function () { if (L.zoom > 1) { L.x = (frame.scrollLeft + frame.clientWidth / 2) / frame.scrollWidth; L.y = (frame.scrollTop + frame.clientHeight / 2) / frame.scrollHeight; } });
      });
      page.appendChild(h("p", { class: "plain", text: "„Kontrast“ zeigt feine Linien und Kratzer deutlicher. Gleichmäßige Muster gehören zum Druck." }));
    } else page.appendChild(empty("Ohne Foto kannst du die Oberfläche trotzdem selbst bewerten."));
    [["front", "Vorderseite"], ["back", "Rückseite"]].forEach(function (o) {
      var sel = h("select", null, [h("option", { value: "", text: "Ansehen und wählen" })].concat(SURFACE.map(function (t, i) { return h("option", { value: String(i), text: t }); })));
      sel.value = g[o[0]].surface === null ? "" : String(g[o[0]].surface);
      sel.addEventListener("change", function () { g[o[0]].surface = sel.value === "" ? null : Number(sel.value); });
      page.appendChild(h("label", { class: "g-field" }, o[1], sel));
    });
    page.appendChild(h("div", { class: "g-foot" }, button("Zum Ergebnis", "g-btn", function () { go("result"); })));
  }

  /* ---------- step 4: result and calculator ---------- */

  function resultPage(page) {
    var r = evaluation(), p = r.psa;
    if (p) {
      page.appendChild(h("div", { class: "g-label" }, h("div", null, h("b", { text: g.card ? nameOf(g.card) : "Deine Karte" }), h("span", { text: "Einschätzung der App, keine echte Note" })),
        h("strong", { "aria-hidden": "true", text: p.best === p.likely ? String(p.best) : p.likely + "–" + p.best })));
      page.appendChild(h("h3", { class: "g-title", text: Grading.psaText(p) }));
      page.appendChild(h("p", { class: "g-lead", text: p.best === 10 && p.likely === 10 ? "Auf den Fotos spricht nichts gegen eine 10. Unter Lupe und Lampe sieht ein Grader mehr, rechne also mit 9 bis 10."
        : "Nimm das als Obergrenze: Unter Lupe und Lampe sieht ein Grader mehr als ein Handyfoto." }));
      if (r.open.length) page.appendChild(h("div", { class: "notice warn" }, h("b", { text: "Noch offen: " }), r.open.join(", ") + "."));
      page.appendChild(h("dl", { class: "g-rows" }, r.rows.map(function (x) {
        return h("div", null, h("dt", { text: x.name }), h("dd", { text: x.text + (x.limit ? ". " + x.limit : "") }), x.best === null ? h("span", { class: "g-grade none", text: "–" })
          : h("span", { class: "g-grade " + gradeCls(x.likely), "aria-label": "PSA " + (x.best === x.likely ? x.best : x.likely + " bis " + x.best), text: x.best === x.likely ? String(x.best) : x.likely + "–" + x.best }));
      })));
      blackLabelPart(page, r);
      page.appendChild(h("p", { class: "plain", text: "CGC: " + r.cgc.label + ". Dort gelten für die 10 ähnliche Grenzen wie bei PSA, dazu gibt es halbe Noten." }));
    } else page.appendChild(empty(g.front.card || g.back.card ? "Noch nichts bewertet. Wähle bei Ecken, Kanten und Oberfläche den Zustand, dann rechnet die App die Note aus."
      : "Noch keine Fotos. Für die Note zuerst Vorder- und Rückseite fotografieren. Den Rechner unten kannst du auch so nutzen."));
    calculator(page, p);
    var foot = h("div", { class: "g-foot" });
    if (p) foot.appendChild(button("Ergebnis merken", "g-btn", function () { remember(r); }));
    var photos = !!(g.front.card || g.back.card);
    foot.appendChild(button(p ? "Nächste Karte" : photos ? "Zur Vorderseite" : "Fotos aufnehmen", p ? "g-btn ghost" : "g-btn", function () { if (p) g = newCheck(null); go("front"); }));
    page.appendChild(foot);
  }

  function blackLabelPart(page, r) {
    var b = r.blackLabel, title = b.excluded ? "Kein Black Label" : b.possible ? "Black Label möglich" : "Black Label noch offen";
    page.appendChild(head(title, "Bei Beckett (BGS) müssen dafür alle vier Teilnoten eine 10 sein: vorn 50/50, Ecken, Kanten und Oberfläche auch unter der Lupe makellos."));
    var lines = b.excluded ? b.why : b.missing.length ? ["Es fehlt noch: " + b.missing.join(", ") + "."] : b.tight.length ? ["Knapp: " + b.tight.join("; ") + "."] : ["Auf den Fotos spricht nichts dagegen. Black Labels sind trotzdem sehr selten."];
    page.appendChild(h("ul", { class: "g-why" }, lines.map(function (t) { return h("li", { text: t }); })));
    if (!r.bgs) return;
    page.appendChild(h("div", { class: "g-subs" }, [["Zentrierung", r.bgs.centering], ["Ecken", r.bgs.corners], ["Kanten", r.bgs.edges], ["Oberfläche", r.bgs.surface]].map(function (x) {
      return h("div", null, h("b", { text: x[1] === null ? "–" : Grading.gradeText(x[1]) }), h("span", { text: x[0] }));
    })));
    if (!r.open.length) page.appendChild(h("p", { class: "plain", text: "Als Endnote bei Beckett ergibt das höchstens " + Grading.gradeText(r.bgs.grade) + "." }));
  }

  function knownPrice(card, grade) {  // cheapest graded offer the app already knows
    if (!card || !card.id) return null;
    var hit = gradedItems().filter(function (it) { return it.key === "g" + card.id + ":PSA " + grade; })[0];
    return hit ? hit.price : null;
  }
  function soldUrl(card, grade) { return "https://www.ebay.de/sch/i.html?_nkw=" + encodeURIComponent("one piece " + (card.code || card.title) + " " + grade) + "&LH_Complete=1&LH_Sold=1"; }

  function calculator(page, psa) {
    var c = g.calc, card = g.card;
    if (card && c.of !== card.id) { c = g.calc = { of: card.id, raw: card.ref || null, p10: knownPrice(card, 10), p9: knownPrice(card, 9), cost: null }; }
    page.appendChild(head("Lohnt sich das Graden?", null));
    var form = h("div", { class: "check g-calc" });
    if (card) form.appendChild(h("p", null, h("b", { text: nameOf(card) }), " ", button("Andere Karte", "linkbtn", function () { g.card = null; render(); })));
    else form.appendChild(cardPicker());
    var field = function (label, key) {
      var input = h("input", { type: "text", inputmode: "decimal", value: c[key] ? String(Math.round(c[key] * 100) / 100).replace(".", ",") : "", placeholder: "€" });
      input.addEventListener("input", function () { c[key] = number(input); update(); });
      return h("label", null, label, input);
    };
    var cost = h("input", { type: "text", inputmode: "decimal" });
    cost.addEventListener("input", function () { c.cost = number(cost); update(); });
    form.appendChild(h("div", { class: "two" }, field("Wert ungegradet", "raw"), h("label", null, "Kosten je Karte", cost), field("Preis als PSA 10", "p10"), field("Preis als PSA 9", "p9")));
    var service = h("p", { class: "plain" }), out = h("div", { class: "found", "aria-live": "polite" });
    form.appendChild(service);
    if (card) form.appendChild(linksEl({ "PSA 10 verkauft (eBay)": soldUrl(card, "PSA 10"), "PSA 9 verkauft (eBay)": soldUrl(card, "PSA 9") }));
    form.appendChild(out);
    form.appendChild(h("details", { class: "fold" }, h("summary", { text: "Was das Graden kostet" }),
      h("ul", { class: "g-costs" }, Grading.SERVICES.map(function (s) { return h("li", { text: "PSA " + s.name + ": " + money(s.price) + ", gegradet bis " + money(s.max) + " wert" }); }).concat([
        h("li", { text: "CGC München: ab rund 23 €" }), h("li", { text: "Beckett Europa: ab rund 23 €, im Dezember 2026 zeitweise ausgebucht" })])),
      h("p", { class: "plain", text: "Einführungspreise von PSA in Frankfurt, Stand Dezember 2026, dazu Versand und Versicherung. Vor dem Einsenden beim Anbieter nachsehen. PSA braucht je nach Stufe zwei bis fünf Monate." }),
      linksEl({ "Notenregeln PSA": "https://www.psacard.com/grades", "Notenregeln Beckett": "https://www.beckett.com/grading/scale", "Notenregeln CGC": "https://www.cgccards.com/card-grading/grading-scale/" })));
    page.appendChild(form);
    var update = function () {
      var level = Grading.serviceFor(psa && psa.best < 10 ? c.p9 || c.raw : c.p10 || c.raw), auto = level ? level.price + Grading.SHIPPING_SHARE : null;
      var paid = c.cost !== null && c.cost !== undefined ? c.cost : auto;
      if (document.activeElement !== cost) cost.value = paid === null ? "" : String(Math.round(paid * 100) / 100).replace(".", ",");
      service.textContent = c.cost !== null && c.cost !== undefined ? "Eigene Kosten eingetragen." : level ? "PSA " + level.name + " (" + money(level.price) + ") plus " + money(Grading.SHIPPING_SHARE) + " Anteil am Versand." : "Über " + money(2200) + " wird es teurer. Trag die Kosten selbst ein.";
      var w = Grading.worth({ raw: c.raw, cost: paid, p10: c.p10, p9: c.p9, best: psa ? psa.best : null });
      out.textContent = "";
      if (!w.verdict) { out.appendChild(h("p", { text: !paid ? "Trag die Kosten je Karte ein." : "Trag ein, was die Karte ungegradet und als PSA 10 kostet. Verkaufte Angebote auf eBay zeigen den echten Preis." })); return; }
      out.appendChild(h("p", null, chip(w.cls === "buy" ? "Ja" : w.cls === "straw" ? "Knapp" : "Eher nein", w.cls), " ", h("b", { text: w.verdict })));
      var gain = function (n, v) { return h("li", { text: "Mit PSA " + n + " bleiben dir nach Kosten " + money(Math.abs(v)) + (v >= 0 ? " mehr" : " weniger") + " als ungegradet." }); };
      out.appendChild(h("ul", null, [w.win10 !== null && !(psa && psa.best < 10) ? gain(10, w.win10) : null,
        psa && psa.best < 9 ? null : w.win9 !== null ? gain(9, w.win9) : psa && psa.best < 10 ? null : h("li", { text: "Ohne Preis für PSA 9 rechnet die App mit 10 % unter dem ungegradeten Wert." })]));
    };
    update();
  }

  /* Choose the card by name or code (search index of the app). */
  function cardPicker() {
    var input = h("input", { type: "search", placeholder: "Name oder Code, z. B. OP05-119", autocomplete: "off", autocapitalize: "off", spellcheck: "false" }), hits = h("div", { class: "g-hits" }), timer = null;
    var find = function () {
      var q = norm(input.value); hits.textContent = "";
      if (q.length < 2) return;
      if (!state.cards) { hits.appendChild(h("p", { class: "plain", text: state.cardsFailed ? "Der Kartenindex ist gerade nicht erreichbar." : "Lade alle Karten …" })); loadCards(); if (!state.cardsFailed) timer = setTimeout(find, 600); return; }
      var words = q.split(" "), found = state.cards.filter(function (c) { return words.every(function (w) { return c.hay.indexOf(w) >= 0; }); }).sort(function (a, b) { return (b.now || 0) - (a.now || 0); });
      found.slice(0, 6).forEach(function (c) {
        hits.appendChild(button(nameOf({ title: c.name, code: c.code }) + (c.ref ? ", " + money(c.ref) : ""), "g-hit", function () { g.card = fromIndex(c); render(); }));
      });
      if (!found.length) hits.appendChild(h("p", { class: "plain", text: "Keine Karte gefunden." }));
    };
    input.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(find, 200); });
    return h("div", null, h("label", null, "Welche Karte ist es? Dann trägt die App den Wert ein.", input), hits);
  }
  function fromIndex(c) { return { id: c.id, title: c.cmName || c.name, code: c.code, ref: c.ref || c.now || null }; }
  function fromItem(it) { return { id: it.check ? it.check.productId || it.productId : it.productId, title: it.title, code: it.code, ref: it.ref || it.price || null }; }

  /* ---------- remembered results (only values, on this phone) ---------- */

  function saved() { try { return JSON.parse(localStorage.getItem(KEY) || "[]") || []; } catch (e) { return []; } }
  function store(list) { try { localStorage.setItem(KEY, JSON.stringify(list.slice(0, KEEP))); return true; } catch (e) { return false; } }
  function remember(r) {
    var one = { id: Date.now(), on: todayIso(), title: g.card ? nameOf(g.card) : "Karte ohne Namen", product: g.card ? g.card.id : null, psa: r.psa, bl: r.blackLabel.possible ? "möglich" : r.blackLabel.excluded ? "nein" : "offen",
                bgs: r.open.length ? null : r.bgs && r.bgs.grade, rows: r.rows.map(function (x) { return [x.name, x.text]; }) };
    var ok = store([one].concat(saved().filter(function (o) { return !one.product || o.product !== one.product; })));
    toast(ok ? "Gemerkt. Du findest es unter Sammlung › Gegradet." : "Das Handy erlaubt gerade kein Speichern.");
    renderCollection();
  }
  function savedRow(o) {
    var acts = h("div", { class: "acts" }, button("Eintrag löschen", "linkbtn", function () { store(saved().filter(function (x) { return x.id !== o.id; })); renderCollection(); }));
    return row({ key: "check:" + o.id, label: "Geprüft am " + dayText(o.on), title: o.title, price: "", ph: true, phIcon: "medal", img: o.product ? cardImage(o.product) : null,
      status: [chip(Grading.psaText(o.psa), gradeCls(o.psa.likely))], meta: [h("span", { text: "Black Label: " + o.bl }), o.bgs ? h("span", { text: "Beckett höchstens " + Grading.gradeText(o.bgs) }) : null],
      facts: o.rows, actions: acts });
  }

  /* Entry in Sammlung › Gegradet. */
  function panel(v) {
    v.appendChild(h("div", { class: "g-panel" }, h("h2", { text: "Eigene Karte prüfen" }),
      h("p", { text: "Vorder- und Rückseite fotografieren, die App misst die Zentrierung, vergrößert Ecken und Kanten und schätzt die Note bei PSA. Sie sagt auch, ob ein Black Label noch möglich ist." }),
      h("div", { class: "g-btns" }, button("Mit der Kamera prüfen", "g-btn", function () { open(null, "front"); }), button("Lohnt sich das Graden?", "g-btn ghost", function () { open(null, "result"); }))));
    var mine = saved();
    if (mine.length) { v.appendChild(groupHead("check", "Deine geprüften Karten", "Werte ohne Fotos, nur auf diesem Handy", mine.length, "calm")); v.appendChild(h("div", { class: "g-saved" }, list(mine.map(savedRow)))); }
  }
  /* Button in the details of a single card. */
  function link(card) { return checkButton("Für Grading prüfen", "linkbtn", function () { open(card, "front"); }); }

  return { open: open, panel: panel, link: link, fromItem: fromItem, fromIndex: fromIndex };
})();
