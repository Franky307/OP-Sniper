/* What the text of an offer says: language, completeness, grading. Same rules and test cases as
   opsniper/offertext.py (rules: data/offer-rules.json, a copy of opsniper/offer_rules.json).
   parseOffers() reads an offer list copied from Cardmarket. Everything stays on the phone: the app keeps only
   prices, counts, grading company and grade, never the text or the names of sellers. */
var OfferText = (function () {
  "use strict";
  var R = null, C = null;
  var UMLAUTS = [["\u2019", "'"], ["\u2013", "-"], ["\u2014", "-"], ["ä", "ae"], ["ö", "oe"], ["ü", "ue"],
                 ["Ä", "Ae"], ["Ö", "Oe"], ["Ü", "Ue"], ["ß", "ss"]];
  var KANA = /[\u3040-\u30ff]/, HANGUL = /[\uac00-\ud7af]/, HAN = /[\u4e00-\u9fff]/;
  var SEP = "[\\s:;,/\\-+(\\[#|]*";
  var CERTIFICATE = /(?:\b(?:cert\w*|zertifikat\w*|nr|no)|#)[\s.:#]*[0-9]{7,10}\b/;

  var AUTHENTIC = /\b(?:authentic|auth)\b/;

  function words(list) { return new RegExp("\\b(?:" + list.join("|") + ")\\b"); }

  function init(rules) {
    R = rules;
    var number = R.grade_number + "(?![0-9]|[.,][0-9]|(?:st|nd|rd|th|x)\\b| ?%| ?€| ?eur\\b| ?[-/] ?(?:10|9)\\b| ?\\?)";
    C = {
      languages: R.languages.map(function (r) { return { id: r.id, words: words(r.words), cased: r["case"] ? words(r["case"]) : null }; }),
      languageLabel: { mixed: "mehrere Sprachen genannt" },
      negated: R.negated.map(function (p) { return new RegExp(p.split("DEFECT").join(R.defect), "g"); }),
      issues: R.issues.map(function (r) { return { rule: r, words: words(r.words) }; }),
      good: R.good.map(function (r) { return { rule: r, words: words(r.words) }; }),
      issueLabel: {},
      after: new RegExp("^" + SEP + "(?:" + R.grade_fill + "\\b" + SEP + "){0,5}" + number),
      before: new RegExp("(?:^|[^0-9a-z.,\\-])((?:(?:grade|note|gem|mint|mt|pristine|label|score)[\\s:\\-]*)?)" + R.grade_number +
                         "[\\s\\-/]*(?:(?:gem|mint|mt|pristine|graded|by|from|von|bei|black|label)\\b[\\s\\-]*){0,3}$"),
      labels: R.labels.map(function (r) { return { id: r.id, pattern: new RegExp(r.pattern), grader: r.grader }; }),
      notGraded: words(R.not_graded), gradedWords: words(R.graded_words)
    };
    R.languages.forEach(function (r) { C.languageLabel[r.id] = r.label; });
    R.issues.concat(R.good).forEach(function (r) { C.issueLabel[r.id] = r.label; });
  }

  function fold(text) {
    text = String(text || "");
    UMLAUTS.forEach(function (u) { text = text.split(u[0]).join(u[1]); });
    return text.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/\s+/g, " ").trim();
  }

  function hideNegated(cased, low) {
    C.negated.forEach(function (p) {
      p.lastIndex = 0;
      low = low.replace(p, function () {
        var hit = arguments[0], at = arguments[arguments.length - 2], blank = " ".repeat(hit.length);
        cased = cased.slice(0, at) + blank + cased.slice(at + hit.length);
        return blank;
      });
    });
    return [cased, low];
  }

  function languageOf(original, cased, low, own) {
    var found = {};
    Object.keys(R.flags).forEach(function (f) { if (original.indexOf(f) >= 0) found[R.flags[f]] = true; });
    if (KANA.test(original)) found.ja = true;
    else if (HANGUL.test(original)) found.ko = true;
    else if (HAN.test(original)) found.zh = true;
    C.languages.forEach(function (l) {
      if ((l.words.test(low) || (l.cased && l.cased.test(cased))) && !(own && l.words.test(own))) found[l.id] = true;
    });
    var ids = Object.keys(found);
    if (!ids.length) return null;
    if (ids.length === 1 && found.en) return "en";
    if (found.en) return ids.length === 2 && found.asia ? "asia" : "mixed";
    for (var i = 0; i < C.languages.length; i++) if (found[C.languages[i].id]) return C.languages[i].id;
    return null;
  }

  function labelOf(grader, grade, near) {
    if (grade !== "10") return "";
    for (var i = 0; i < C.labels.length; i++) {
      var l = C.labels[i];
      if ((!l.grader || l.grader === grader) && l.pattern.test(near)) return l.id;
    }
    return grader === "BGS" ? "Pristine" : "";
  }

  function hits(pattern, text) {
    var re = new RegExp(pattern, "g"), out = [], m;
    while ((m = re.exec(text))) { out.push([m.index, m.index + m[0].length]); if (!m[0].length) re.lastIndex++; }
    return out;
  }

  function gradingOf(cased, low) {
    var found = [], named = false;
    R.graders.forEach(function (rule) {
      var at = [], list = rule.words.join("|");
      if (rule.any_case) at = hits("\\b(?:" + list + ")(?![a-z])", low);
      else if (!(rule.not_if && new RegExp(rule.not_if).test(low))) at = hits("\\b(?:" + list + ")(?![A-Za-z])", cased);
      if (rule.named) at = at.concat(hits("\\b(?:" + rule.named.join("|") + ")\\b", low));
      at.forEach(function (span) {
        named = true;
        var near = low.slice(Math.max(0, span[0] - 30), span[1] + 45);
        var after = C.after.exec(low.slice(span[1])), before = C.before.exec(low.slice(0, span[0])), grade = null;
        if (after) grade = after[1];
        else if (before && (before[1] || ["10", "9.5", "9,5"].indexOf(before[2]) >= 0)) grade = before[2];
        else if (rule.id === "BGS" && /black ?label/.test(near)) grade = "10";
        if (!grade) return;
        grade = grade.replace(",", ".");
        var g = { grader: rule.id, grade: grade, label: labelOf(rule.id, grade, near) };
        if (!found.some(function (x) { return x.grader === g.grader && x.grade === g.grade && x.label === g.label; })) found.push(g);
      });
    });
    if (!found.length && !named && /black ?label/.test(low)) found = [{ grader: "BGS", grade: "10", label: "Black Label" }];
    if (C.notGraded.test(low) && !CERTIFICATE.test(low)) return [null, false];
    if (found.length === 1) return [found[0], false];
    return [null, found.length > 0 || C.gradedWords.test(low) || (named && AUTHENTIC.test(low))];
  }

  function gradeName(g) { return [g.grader, String(g.grade).replace(".", ","), g.label].filter(Boolean).join(" "); }

  function classify(text, kind, source, name) {
    kind = kind || "card"; source = source || "cardmarket";
    var original = String(text || ""), cased = fold(original), low = cased.toLowerCase();
    if (low.length !== cased.length) cased = low;
    var own = fold(name).toLowerCase();
    var g = kind === "card" ? gradingOf(cased, low) : [null, false];
    var plain = low, hidden = hideNegated(cased, low);
    cased = hidden[0]; low = hidden[1];
    var v = { language: languageOf(original, cased, low, own), issues: [], hints: [], good: [], graded: g[0], gradedUnknown: g[1] };
    C.issues.forEach(function (x) {
      var r = x.rule;
      if (r.only && r.only !== source) return;
      if (!x.words.test(low) || (own && x.words.test(own))) return;
      if ((r.block || []).indexOf(kind) >= 0) v.issues.push(r.id);
      else if ((r.hint || []).indexOf(kind) >= 0) v.hints.push(r.id);
    });
    C.good.forEach(function (x) {
      if (x.words.test(plain) && !x.rule.unless.some(function (id) { return v.issues.indexOf(id) >= 0 || v.hints.indexOf(id) >= 0; })) v.good.push(x.rule.id);
    });
    v.raw = !v.graded && !v.gradedUnknown;
    v.usable = !v.issues.length && (v.language === null || v.language === "en");
    v.problems = (v.language === null || v.language === "en" ? [] : [C.languageLabel[v.language]])
      .concat(v.issues.map(function (id) { return C.issueLabel[id]; }));
    return v;
  }

  /* ---------- offer lists copied from Cardmarket ---------- */

  var CONDITION = /^(MT|NM|EX|GD|LP|PL|PO)(?:\s+(.*))?$/;
  var PRICE = /(?:€|\bEUR)\s?(\d[\d.,]*\d|\d)|(\d[\d.,]*\d|\d)\s?(?:€|EUR\b)/;
  var STATS = /trend|durchschnitt|average|verf(?:ü|ue)gbare? artikel|available items|^(?:ab|from|von)(?:\s+\d.*)?$/i;
  var NOISE = /^(?:[\d.,]{1,8}|[\d.,]+ ?k|x ?\d+|[+\-–•·]|(?:in den |zum )?warenkorb.*|add to .*cart|verk(?:ä|ae)ufer|seller|produktinformationen|product information|angebote?|offers?|anzahl|amount|menge|kommentare?|comments?|profi|professionell|professional|powerseller|mehr (?:anzeigen|laden|ergebnisse)|show more|load more|filter|sprache|language|zustand|condition)$/i;

  function amount(s) {
    var m = /^(\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,](\d{1,2}))?$/.exec(String(s || "").replace(/\s/g, ""));
    return m ? Number(m[1].replace(/[.,]/g, "") + "." + (m[2] || "0")) : null;
  }

  /* One offer: seller, then condition (single cards), then the comment. Seller names must not count as text. */
  function offerOf(buf, price) {
    var o = { price: price, condition: null, comment: "", language: null }, at = -1, m = null;
    buf.forEach(function (b, i) {
      if (b.lang) { o.language = b.lang; return; }
      var c = CONDITION.exec(b.text);
      if (c) { at = i; m = c; }
    });
    var texts = function (list) { return list.filter(function (b) { return b.text; }).map(function (b) { return b.text; }); };
    if (m) {
      o.condition = m[1];
      o.comment = (m[2] ? [m[2]] : []).concat(texts(buf.slice(at + 1))).join(", ");
    } else {
      var t = texts(buf);
      if (t.length && !/\s/.test(t[0])) t = t.slice(1);  // Cardmarket user names have no spaces
      o.comment = t.join(", ");
    }
    return o;
  }

  function parseOffers(lines, opts) {
    opts = opts || {};
    var kind = opts.kind || "card", rows = [], buf = [], skip = false;
    if (typeof lines === "string") lines = lines.split(/\r?\n|\t/);
    lines.forEach(function (raw) {
      var line = String(raw).replace(/\s+/g, " ").trim(), lang = /^\[\[lang:(\w+)\]\]$/.exec(line);
      if (!line) return;
      if (lang) { buf.push({ lang: lang[1] }); return; }
      var p = PRICE.exec(line), value = p ? amount(p[1] || p[2]) : null;
      if (/^\(?\s*PPU\b/i.test(line)) {  // price per card of a playset
        if (value !== null && rows.length) rows[rows.length - 1].price = value;
        return;
      }
      if (STATS.test(line)) { skip = value === null; buf = []; return; }
      if (value !== null) {
        if (skip) { skip = false; buf = []; return; }
        var before = line.slice(0, p.index).trim();
        if (before) buf.push({ text: before });
        rows.push({ price: value, buf: buf });
        buf = [];
        return;
      }
      skip = false;
      if (!NOISE.test(line)) buf.push({ text: line });
    });
    // price first, text after it: move every text to the price above
    var known = function (b) { return b.some(function (x) { return x.lang || CONDITION.test(x.text); }); };
    if (rows.length && !rows[0].buf.length && known(buf)) {
      rows.forEach(function (r, i) { r.buf = i + 1 < rows.length ? rows[i + 1].buf : buf; });
    }
    var offers = rows.map(function (r) { return offerOf(r.buf, r.price); });
    if (kind === "card" && offers.some(function (o) { return o.condition; })) {
      offers = offers.filter(function (o) { return o.condition; });  // no prices from the page header
    }
    var out = { total: offers.length, flags: offers.some(function (o) { return o.language; }), good: [], rejected: [], graded: [] };
    offers.forEach(function (o) {
      var v = classify(o.comment, kind, "cardmarket", opts.name), why = v.problems.slice();
      if (o.language && o.language !== "en" && why.indexOf(C.languageLabel[o.language]) < 0) why.unshift(C.languageLabel[o.language] || "andere Sprache");
      o.hints = v.hints.map(function (id) { return C.issueLabel[id]; });
      if (!why.length && v.graded) { o.graded = v.graded; out.graded.push(o); return; }
      if (!why.length && v.gradedUnknown) why.push("gegradet, Anbieter oder Note unklar");
      if (!why.length && o.condition && o.condition !== "NM" && o.condition !== "MT") why.push("Zustand " + o.condition);
      if (why.length) { o.why = why; out.rejected.push(o); } else out.good.push(o);
    });
    var cheapest = function (a, b) { return a.price - b.price; };
    out.good.sort(cheapest); out.graded.sort(cheapest); out.rejected.sort(cheapest);
    out.best = out.good[0] || null;
    out.levels = levels(out.graded);
    return out;
  }

  /* Graded offers by company and grade: cheapest price and number of offers, best grades first. */
  function levels(offers) {
    var by = {}, out = [];
    offers.forEach(function (o) {
      var k = gradeName(o.graded);
      if (!by[k]) { by[k] = { grader: o.graded.grader, grade: o.graded.grade, label: o.graded.label, price_eur: o.price, offers: 0 }; out.push(by[k]); }
      by[k].offers += 1;
      by[k].price_eur = Math.min(by[k].price_eur, o.price);
    });
    return out.sort(compareLevels);
  }
  function graderRank(id) { var i = R ? R.grader_order.indexOf(id) : -1; return i < 0 ? 99 : i; }
  function labelRank(l) { return l === "Black Label" ? 0 : l ? 1 : 2; }
  function compareLevels(a, b) {
    return graderRank(a.grader) - graderRank(b.grader) || (a.grader < b.grader ? -1 : a.grader > b.grader ? 1 : 0) ||
           Number(b.grade) - Number(a.grade) || labelRank(a.label) - labelRank(b.label);
  }

  /* Copied web pages also bring HTML: there the language flag is an icon with its name in an attribute. */
  function flagOf(node) {
    if ((node.textContent || "").trim()) return null;
    for (var i = 0; i < node.attributes.length; i++) {
      var a = node.attributes[i];
      if (/^(?:class|style|href|src|id)$/.test(a.name)) continue;
      var m = /^(?:(?:language|sprache|langue|lingua|idioma)\s*:?\s*)?([\wäöüßéèçñ-]+)$/i.exec(a.value.trim()) || /showMsgBox\(this, ?[`'"]([^`'"]+)[`'"]/.exec(a.value);
      var word = m ? fold(m[1]).toLowerCase() : "";
      if (!word) continue;
      for (var k = 0; k < C.languages.length; k++) {
        var l = C.languages[k], hit = l.words.exec(word);
        if (hit && hit[0] === word) return l.id;
      }
      if (/^(?:deutsch|german|allemand|tedesco|aleman)$/.test(word)) return "de";
    }
    return null;
  }
  function linesFromHtml(html) {
    var out = [], line = "";
    var flush = function () { if (line.trim()) out.push(line.trim()); line = ""; };
    var walk = function (node) {
      if (node.nodeType === 3) { line += node.nodeValue; return; }
      if (node.nodeType !== 1 || /^(?:SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(node.tagName)) return;
      flush();
      var flag = flagOf(node);
      if (flag) out.push("[[lang:" + flag + "]]");
      Array.prototype.forEach.call(node.childNodes, walk);
      flush();
    };
    walk(new DOMParser().parseFromString(html, "text/html").body);
    return out;
  }

  return { init: init, ready: function () { return !!R; }, fold: fold, classify: classify, parseOffers: parseOffers,
           linesFromHtml: linesFromHtml, gradeName: gradeName, compareLevels: compareLevels, graderRank: graderRank,
           graders: function () { return R ? R.graders.map(function (g) { return g.id; }) : []; }, amount: amount };
})();
if (typeof module !== "undefined") module.exports = OfferText;
