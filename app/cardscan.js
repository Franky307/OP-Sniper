/* Card in a photo: find it, straighten it, measure the centering and look for white spots on corners and edges.
   Plain JavaScript without libraries, works on {width, height, data} (ImageData) in the browser and in Node (tests).
   Units after straightening are millimetres on the card (63 x 88 mm), origin at the top left corner of the card. */
var CardScan = (function () {
  "use strict";
  var W = 63, H = 88;  // size of a standard trading card in mm

  /* ---------- small helpers ---------- */

  function median(list) {
    if (!list.length) return 0;
    var a = Float64Array.from(list).sort(), m = a.length >> 1;
    return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2;
  }
  function quantile(list, q) {
    if (!list.length) return 0;
    var a = Float64Array.from(list).sort();
    return a[Math.min(a.length - 1, Math.max(0, Math.round(q * (a.length - 1))))];
  }
  function dist(a, b) { return Math.hypot(a.x - b.x, a.y - b.y); }

  /* Smaller copy (area average) as float RGB. */
  function shrink(img, longest) {
    var f = Math.max(1, Math.max(img.width, img.height) / longest);
    var w = Math.max(1, Math.floor(img.width / f)), h = Math.max(1, Math.floor(img.height / f));
    var out = new Float32Array(w * h * 3), d = img.data;
    for (var y = 0; y < h; y++) {
      var y0 = Math.floor(y * f), y1 = Math.max(y0 + 1, Math.min(img.height, Math.floor((y + 1) * f)));
      for (var x = 0; x < w; x++) {
        var x0 = Math.floor(x * f), x1 = Math.max(x0 + 1, Math.min(img.width, Math.floor((x + 1) * f)));
        var r = 0, g = 0, b = 0, n = 0;
        for (var yy = y0; yy < y1; yy++) {
          for (var xx = x0, i = (yy * img.width + x0) * 4; xx < x1; xx++, i += 4) { r += d[i]; g += d[i + 1]; b += d[i + 2]; n++; }
        }
        var o = (y * w + x) * 3;
        out[o] = r / n; out[o + 1] = g / n; out[o + 2] = b / n;
      }
    }
    return { width: w, height: h, data: out, factor: f };
  }

  /* Colour at a point between the pixels (bilinear), written to `out` at `o`. */
  function sample(img, x, y, out, o) {
    var w = img.width, h = img.height, d = img.data;
    x = x < 0 ? 0 : x > w - 1.001 ? w - 1.001 : x;
    y = y < 0 ? 0 : y > h - 1.001 ? h - 1.001 : y;
    var x0 = x | 0, y0 = y | 0, fx = x - x0, fy = y - y0, i = (y0 * w + x0) * 4, j = i + w * 4;
    for (var c = 0; c < 3; c++) {
      out[o + c] = (d[i + c] * (1 - fx) + d[i + 4 + c] * fx) * (1 - fy) + (d[j + c] * (1 - fx) + d[j + 4 + c] * fx) * fy;
    }
  }

  /* Straight line through points, robust against outliers: n.x * x + n.y * y = c. */
  function fitLine(points, tolerance, least) {
    if (points.length < (least || 6)) return null;
    var best = null, n = points.length, seed = 7;
    var rand = function () { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
    for (var k = 0; k < 160; k++) {
      var a = points[Math.floor(rand() * n)], b = points[Math.floor(rand() * n)], len = dist(a, b);
      if (len < 1) continue;
      var nx = (b.y - a.y) / len, ny = (a.x - b.x) / len, c = nx * a.x + ny * a.y, hit = 0;
      for (var i = 0; i < n; i++) if (Math.abs(nx * points[i].x + ny * points[i].y - c) <= tolerance) hit++;
      if (!best || hit > best.hit) best = { nx: nx, ny: ny, c: c, hit: hit };
    }
    if (!best) return null;
    for (var round = 0; round < 3; round++) {  // least squares on the points close to the line
      var sx = 0, sy = 0, m = 0, sel = [];
      for (var j = 0; j < n; j++) {
        var p = points[j];
        if (Math.abs(best.nx * p.x + best.ny * p.y - best.c) <= tolerance) { sel.push(p); sx += p.x; sy += p.y; m++; }
      }
      if (m < 4) break;
      sx /= m; sy /= m;
      var xx = 0, xy = 0, yy = 0;
      sel.forEach(function (q) { xx += (q.x - sx) * (q.x - sx); xy += (q.x - sx) * (q.y - sy); yy += (q.y - sy) * (q.y - sy); });
      var angle = 0.5 * Math.atan2(2 * xy, xx - yy);  // direction of the line
      best = { nx: -Math.sin(angle), ny: Math.cos(angle), c: -Math.sin(angle) * sx + Math.cos(angle) * sy, hit: m };
    }
    best.share = best.hit / n;
    return best;
  }
  function cross(l, m) {
    var det = l.nx * m.ny - m.nx * l.ny;
    if (Math.abs(det) < 1e-6) return null;
    return { x: (l.c * m.ny - m.c * l.ny) / det, y: (l.nx * m.c - m.nx * l.c) / det };
  }

  /* Perspective map: card (mm) -> photo (pixels), from the four corners tl, tr, br, bl. */
  function mapping(corners) {
    var src = [[0, 0], [W, 0], [W, H], [0, H]], a = [], b = [];
    for (var i = 0; i < 4; i++) {
      var u = src[i][0], v = src[i][1], x = corners[i].x, y = corners[i].y;
      a.push([u, v, 1, 0, 0, 0, -u * x, -v * x]); b.push(x);
      a.push([0, 0, 0, u, v, 1, -u * y, -v * y]); b.push(y);
    }
    for (var col = 0; col < 8; col++) {
      var piv = col;
      for (var r = col + 1; r < 8; r++) if (Math.abs(a[r][col]) > Math.abs(a[piv][col])) piv = r;
      var t = a[col]; a[col] = a[piv]; a[piv] = t; var tb = b[col]; b[col] = b[piv]; b[piv] = tb;
      if (Math.abs(a[col][col]) < 1e-12) return null;
      for (var q = 0; q < 8; q++) {
        if (q === col) continue;
        var f = a[q][col] / a[col][col];
        if (!f) continue;
        for (var k = col; k < 8; k++) a[q][k] -= f * a[col][k];
        b[q] -= f * b[col];
      }
    }
    var h = b.map(function (value, idx) { return value / a[idx][idx]; });
    var map = function (u, v) {
      var w = h[6] * u + h[7] * v + 1;
      return { x: (h[0] * u + h[1] * v + h[2]) / w, y: (h[3] * u + h[4] * v + h[5]) / w };
    };
    map.h = h;
    return map;
  }

  /* Width to height of the outline without the perspective, 1 = exactly a card. The printed frame inside a card gives
     about 0.97. The focal length is the one of a usual phone camera; for small tilts it hardly matters. */
  function format(corners, img) {
    var map = mapping(corners); if (!map) return 0;
    var h = map.h, cx = img.width / 2, cy = img.height / 2, f = 0.62 * Math.hypot(img.width, img.height);
    var side = function (a, b, w) { return Math.hypot((a - cx * w) / f, (b - cy * w) / f, w); };
    return side(h[0], h[3], h[6]) / side(h[1], h[4], h[7]);
  }

  /* ---------- 1. where is the card? ---------- */

  /* Background as a plane per colour channel, fitted to the rim of the photo without outliers. */
  function background(s) {
    var rim = Math.max(3, Math.round(Math.min(s.width, s.height) * 0.05)), pts = [];
    for (var y = 0; y < s.height; y += 2) {
      for (var x = 0; x < s.width; x += 2) {
        if (x >= rim && y >= rim && x < s.width - rim && y < s.height - rim) continue;
        pts.push(x, y);
      }
    }
    var n = pts.length / 2, keep = new Uint8Array(n).fill(1), plane = [], noise = 0;
    var px = function (i, c) { return s.data[(pts[2 * i + 1] * s.width + pts[2 * i]) * 3 + c]; };
    // start from the median colour, so that a corner of another object does not pull the plane
    var mid = [0, 1, 2].map(function (c) { var v = []; for (var i = 0; i < n; i++) v.push(px(i, c)); return median(v); });
    var far = []; for (var i0 = 0; i0 < n; i0++) far.push(Math.hypot(px(i0, 0) - mid[0], px(i0, 1) - mid[1], px(i0, 2) - mid[2]));
    var cut = Math.max(18, 2.5 * median(far));
    for (var i1 = 0; i1 < n; i1++) keep[i1] = far[i1] <= cut ? 1 : 0;
    for (var round = 0; round < 4; round++) {
      plane = [0, 1, 2].map(function (c) {
        var m = [0, 0, 0, 0, 0, 0], v = [0, 0, 0];
        for (var i = 0; i < n; i++) {
          if (!keep[i]) continue;
          var x = pts[2 * i] / s.width - 0.5, y = pts[2 * i + 1] / s.height - 0.5, z = px(i, c);
          m[0]++; m[1] += x; m[2] += y; m[3] += x * x; m[4] += x * y; m[5] += y * y; v[0] += z; v[1] += x * z; v[2] += y * z;
        }
        var det = m[0] * (m[3] * m[5] - m[4] * m[4]) - m[1] * (m[1] * m[5] - m[4] * m[2]) + m[2] * (m[1] * m[4] - m[3] * m[2]);
        if (Math.abs(det) < 1e-9) return [mid[c], 0, 0];
        return [(v[0] * (m[3] * m[5] - m[4] * m[4]) - m[1] * (v[1] * m[5] - m[4] * v[2]) + m[2] * (v[1] * m[4] - m[3] * v[2])) / det,
                (m[0] * (v[1] * m[5] - v[2] * m[4]) - v[0] * (m[1] * m[5] - m[4] * m[2]) + m[2] * (m[1] * v[2] - v[1] * m[2])) / det,
                (m[0] * (m[3] * v[2] - m[4] * v[1]) - m[1] * (m[1] * v[2] - v[1] * m[2]) + v[0] * (m[1] * m[4] - m[3] * m[2])) / det];
      });
      var res = [];
      for (var i2 = 0; i2 < n; i2++) res.push(away(s, plane, pts[2 * i2], pts[2 * i2 + 1]));
      noise = median(res);
      for (var i3 = 0; i3 < n; i3++) keep[i3] = res[i3] <= Math.max(8, 3 * noise) ? 1 : 0;
    }
    return { plane: plane, noise: noise };
  }
  function away(s, plane, x, y) {
    var u = x / s.width - 0.5, v = y / s.height - 0.5, o = (y * s.width + x) * 3, sum = 0;
    for (var c = 0; c < 3; c++) { var e = s.data[o + c] - (plane[c][0] + plane[c][1] * u + plane[c][2] * v); sum += e * e; }
    return Math.sqrt(sum);
  }

  function otsu(values, top) {
    var bins = 128, hist = new Float64Array(bins), n = values.length, sum = 0;
    for (var i = 0; i < n; i++) { var b = Math.min(bins - 1, Math.floor(values[i] / top * bins)); hist[b]++; sum += b; }
    var w0 = 0, s0 = 0, best = 0, at = 0;
    for (var t = 0; t < bins; t++) {
      w0 += hist[t]; if (!w0) continue;
      var w1 = n - w0; if (!w1) break;
      s0 += t * hist[t];
      var d = s0 / w0 - (sum - s0) / w1, v = w0 * w1 * d * d;
      if (v > best) { best = v; at = t; }
    }
    return (at + 1) / bins * top;
  }

  function spread(mask, w, h, r, value) {  // grow the pixels with `value` by r (square)
    var tmp = new Uint8Array(mask), x, y, k;
    for (y = 0; y < h; y++) for (x = 0; x < w; x++) if (mask[y * w + x] === value) for (k = -r; k <= r; k++) if (x + k >= 0 && x + k < w) tmp[y * w + x + k] = value;
    var out = new Uint8Array(tmp);
    for (y = 0; y < h; y++) for (x = 0; x < w; x++) if (tmp[y * w + x] === value) for (k = -r; k <= r; k++) if (y + k >= 0 && y + k < h) out[(y + k) * w + x] = value;
    return out;
  }

  /* Everything that is not background and not connected to the rim, largest piece near the middle. */
  function cardMask(s, bg, threshold) {
    var w = s.width, h = s.height, n = w * h, mask = new Uint8Array(n), i;
    for (var y = 0; y < h; y++) for (var x = 0; x < w; x++) mask[y * w + x] = away(s, bg.plane, x, y) > threshold ? 1 : 0;
    mask = spread(spread(mask, w, h, 2, 1), w, h, 2, 0);  // close small gaps
    var out = new Uint8Array(n), queue = new Int32Array(n), head = 0, tail = 0;
    var push = function (k) { if (!mask[k] && !out[k]) { out[k] = 1; queue[tail++] = k; } };
    for (i = 0; i < w; i++) { push(i); push((h - 1) * w + i); }
    for (i = 0; i < h; i++) { push(i * w); push(i * w + w - 1); }
    while (head < tail) {
      var k = queue[head++], kx = k % w;
      if (kx > 0) push(k - 1); if (kx < w - 1) push(k + 1); if (k >= w) push(k - w); if (k < n - w) push(k + w);
    }
    var solid = new Uint8Array(n); for (i = 0; i < n; i++) solid[i] = out[i] ? 0 : 1;
    solid = spread(spread(solid, w, h, 3, 0), w, h, 3, 1);  // cut thin bridges to other things
    var label = new Int32Array(n), best = null, id = 0;
    for (i = 0; i < n; i++) {
      if (!solid[i] || label[i]) continue;
      id++; head = 0; tail = 0; queue[tail++] = i; label[i] = id;
      var sx = 0, sy = 0;
      while (head < tail) {
        var q = queue[head++], qx = q % w, qy = (q - qx) / w; sx += qx; sy += qy;
        if (qx > 0 && solid[q - 1] && !label[q - 1]) { label[q - 1] = id; queue[tail++] = q - 1; }
        if (qx < w - 1 && solid[q + 1] && !label[q + 1]) { label[q + 1] = id; queue[tail++] = q + 1; }
        if (q >= w && solid[q - w] && !label[q - w]) { label[q - w] = id; queue[tail++] = q - w; }
        if (q < n - w && solid[q + w] && !label[q + w]) { label[q + w] = id; queue[tail++] = q + w; }
      }
      var off = Math.hypot(sx / tail / w - 0.5, sy / tail / h - 0.5), value = tail * (1 - Math.min(0.8, off));
      if (!best || value > best.value) best = { id: id, size: tail, value: value };
    }
    if (!best) return null;
    var piece = new Uint8Array(n); for (i = 0; i < n; i++) piece[i] = label[i] === best.id ? 1 : 0;
    return { mask: piece, share: best.size / n };
  }

  /* Four straight sides around a piece: first the tightest rectangle, then one line per side. */
  function sidesOf(piece, w, h) {
    var edge = [], x, y;
    for (y = 0; y < h; y++) for (x = 0; x < w; x++) {
      if (!piece[y * w + x]) continue;
      if (x === 0 || y === 0 || x === w - 1 || y === h - 1 || !piece[y * w + x - 1] || !piece[y * w + x + 1] || !piece[(y - 1) * w + x] || !piece[(y + 1) * w + x]) edge.push({ x: x, y: y });
    }
    if (edge.length < 40) return null;
    var best = null;
    for (var deg = -45; deg < 45; deg += 1) {
      var a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), u0 = 1e9, u1 = -1e9, v0 = 1e9, v1 = -1e9;
      for (var i = 0; i < edge.length; i += 2) {
        var u = edge[i].x * c + edge[i].y * s, v = -edge[i].x * s + edge[i].y * c;
        if (u < u0) u0 = u; if (u > u1) u1 = u; if (v < v0) v0 = v; if (v > v1) v1 = v;
      }
      var area = (u1 - u0) * (v1 - v0);
      if (!best || area < best.area) best = { area: area, c: c, s: s, u0: u0, u1: u1, v0: v0, v1: v1 };
    }
    var bw = best.u1 - best.u0, bh = best.v1 - best.v0, near = 0.09 * Math.min(bw, bh), groups = [[], [], [], []];  // left, right, top, bottom
    edge.forEach(function (p) {
      var u = p.x * best.c + p.y * best.s, v = -p.x * best.s + p.y * best.c;
      var fu = (u - best.u0) / bw, fv = (v - best.v0) / bh;
      if (fv > 0.1 && fv < 0.9) { if (u - best.u0 < near) groups[0].push(p); else if (best.u1 - u < near) groups[1].push(p); }
      if (fu > 0.12 && fu < 0.88) { if (v - best.v0 < near) groups[2].push(p); else if (best.v1 - v < near) groups[3].push(p); }
    });
    var lines = groups.map(function (g) { return fitLine(g, 1.2); });
    if (lines.some(function (l) { return !l; })) return null;
    return { lines: lines, share: Math.min.apply(null, lines.map(function (l) { return l.share; })) };
  }

  /* Corners in the order tl, tr, br, bl; a card lying on its side is turned upright. */
  function cornersOf(lines) {
    var tl = cross(lines[0], lines[2]), tr = cross(lines[1], lines[2]), br = cross(lines[1], lines[3]), bl = cross(lines[0], lines[3]);
    if (!tl || !tr || !br || !bl) return null;
    var q = [tl, tr, br, bl], wide = (dist(tl, tr) + dist(bl, br)) / 2, tall = (dist(tl, bl) + dist(tr, br)) / 2;
    return wide > tall ? [bl, tl, tr, br] : q;
  }

  /* Move each side exactly to the card edge, measured in the full photo. `reach` in mm. The edge is the outermost clear
     step that neighbouring rows share: a printed frame further in is often much stronger than the edge itself. The side
     is looked at in eight parts, because a slightly bent card has slightly bent edges. With `skipShadow` a step from the
     ground to the same ground, only darker, does not count if another one follows close behind. */
  var PARTS = 8;
  function refine(img, corners, reach, skipShadow) {
    var center = { x: 0, y: 0 }; corners.forEach(function (p) { center.x += p.x / 4; center.y += p.y / 4; });
    var perMm = (dist(corners[0], corners[3]) + dist(corners[1], corners[2])) / 2 / H, lines = [], widths = [], sides = [], tint = [], bow = 0, buf = new Float32Array(3), ok = 1;
    var common, size, need, near;
    var edgeFrom = function (start, end) {  // next clear step from `start` towards the card
      for (var y = Math.min(size - 2, start); y >= end; y--) {
        if (common[y] < need || common[y] < common[y - 1] || common[y] <= common[y + 1]) continue;
        var inner = common[y], outer = common[y];
        for (var v = 1; v <= near; v++) { if (y - v >= 0) inner = Math.min(inner, common[y - v]); if (y + v < size) outer = Math.min(outer, common[y + v]); }
        if (common[y] - Math.max(inner, outer) >= need * 0.8) return y;
      }
      return -1;
    };
    var colorAt = function (own, at) {
      at = Math.max(0, Math.min(size - 1, at));
      return [0, 1, 2].map(function (c) { return median(own.map(function (row) { return row.p[at * 3 + c]; })); });
    };
    for (var side = 0; side < 4; side++) {
      var a = corners[side], b = corners[(side + 1) % 4], len = dist(a, b);
      if (len < 20) return null;
      var tx = (b.x - a.x) / len, ty = (b.y - a.y) / len, nx = ty, ny = -tx;
      if ((center.x - a.x) * nx + (center.y - a.y) * ny > 0) { nx = -nx; ny = -ny; }  // pointing away from the card
      var r = Math.max(6, Math.round(reach * perMm)), count = Math.max(48, Math.min(240, Math.round(len * 0.8))), rows = [];
      size = 2 * r + 1;
      var blur = Math.max(1, Math.round(perMm * 0.05)), prof = new Float32Array((size + 2 * blur) * 3);
      for (var q = 0; q < count; q++) {
        var t = len * (0.1 + 0.8 * (q + 0.5) / count);
        for (var k = -r - blur, o = 0; k <= r + blur; k++, o += 3) {
          var acc0 = 0, acc1 = 0, acc2 = 0;
          for (var m = -1; m <= 1; m++) {  // three neighbours along the side against noise
            sample(img, a.x + tx * (t + m * 1.5) + nx * k, a.y + ty * (t + m * 1.5) + ny * k, buf, 0);
            acc0 += buf[0]; acc1 += buf[1]; acc2 += buf[2];
          }
          prof[o] = acc0 / 3; prof[o + 1] = acc1 / 3; prof[o + 2] = acc2 / 3;
        }
        var d = new Float32Array(size * 3), g = new Float32Array(size);
        for (var i = 0; i < size; i++) {
          var j = (i + blur) * 3, e0 = 0;
          for (var c = 0; c < 3; c++) { var diff = prof[j + blur * 3 + c] - prof[j - blur * 3 + c]; d[i * 3 + c] = diff; e0 += diff * diff; }
          g[i] = Math.sqrt(e0);
        }
        rows.push({ t: t, d: d, g: g, p: prof.slice(blur * 3, (blur + size) * 3) });
      }
      var parts = [], width = [], steps = [], outside = [], within = [];
      for (var part = 0; part < PARTS; part++) {
        var own = rows.slice(Math.floor(part * count / PARTS), Math.floor((part + 1) * count / PARTS)), top = 0;
        common = new Float32Array(size);
        for (var z = 0; z < size; z++) {
          var ch = [[], [], []];
          for (var w = 0; w < own.length; w++) for (var c2 = 0; c2 < 3; c2++) ch[c2].push(own[w].d[z * 3 + c2]);
          common[z] = Math.hypot(median(ch[0]), median(ch[1]), median(ch[2]));
          if (common[z] > top) top = common[z];
        }
        // a soft shadow is a long slope, the card edge stands out from its neighbourhood
        need = Math.max(4, top * 0.22); near = Math.max(3, Math.round(0.35 * perMm));
        var where = edgeFrom(size - 2, 1);
        for (var again = 0; skipShadow && again < 3 && where > 0; again++) {
          var behind = edgeFrom(where - 2 * blur - 1, Math.max(1, where - Math.round(1.7 * perMm)));
          if (behind < 0 || !darker(colorAt(own, where + 2 * blur + 1), colorAt(own, where - 2 * blur - 1))) break;
          where = behind;
        }
        if (where < 0) continue;
        // width of the blurred edge: a measure of sharpness
        var lo = where, hi = where; while (lo > 0 && common[lo] > common[where] / 2) lo--; while (hi < size - 1 && common[hi] > common[where] / 2) hi++;
        width.push((hi - lo) / perMm); steps.push(common[where]);
        outside.push(colorAt(own, where + 2 * blur + 2)); within.push(colorAt(own, where - 2 * blur - 2));
        parts.push({ x: own[own.length >> 1].t, y: where, rows: own });
      }
      var chain = fitLine(parts, Math.max(2, perMm * 0.17), 5);  // the parts have to agree
      if (!chain || chain.hit < 5) return null;
      if (parts.length === PARTS) {  // how far the middle of the side bulges
        var ys = parts.map(function (p) { return p.y; }), ends = (ys[0] + ys[1] + ys[PARTS - 2] + ys[PARTS - 1]) / 4;
        bow = Math.max(bow, Math.abs((ys[PARTS / 2 - 1] + ys[PARTS / 2]) / 2 - ends) / perMm);
      }
      var around = Math.max(3, Math.round(0.3 * perMm)), pts = [];
      parts.forEach(function (part) {
        var line = (chain.c - chain.nx * part.x) / chain.ny, middle = Math.abs(part.y - line) <= Math.max(2, perMm * 0.2) ? part.y : Math.round(line);
        part.rows.forEach(function (row) {
          var g = row.g, best = 0, at = -1;
          for (var i = Math.max(1, middle - around); i <= Math.min(size - 2, middle + around); i++) if (g[i] >= 5 && g[i] >= g[i - 1] && g[i] >= g[i + 1] && g[i] * (1 - 0.6 * Math.abs(i - middle) / around) > best) { best = g[i] * (1 - 0.6 * Math.abs(i - middle) / around); at = i; }
          if (at < 0) return;
          var den = g[at - 1] - 2 * g[at] + g[at + 1], off = at - r + (den ? Math.max(-1, Math.min(1, 0.5 * (g[at - 1] - g[at + 1]) / den)) : 0);
          pts.push({ x: a.x + tx * row.t + nx * off, y: a.y + ty * row.t + ny * off });
        });
      });
      var line = fitLine(pts, Math.max(1.5, perMm * 0.17));
      if (!line) return null;
      ok = Math.min(ok, line.hit / count);
      widths.push(median(width)); sides.push(median(steps)); lines.push(line);
      tint.push([outside, within].map(function (list) { return [0, 1, 2].map(function (c) { return median(list.map(function (v) { return v[c]; })); }); }));
    }
    var out = [cross(lines[3], lines[0]), cross(lines[0], lines[1]), cross(lines[1], lines[2]), cross(lines[2], lines[3])];
    if (out.some(function (p) { return !p; })) return null;
    return { corners: out, share: ok, edgeWidth: median(widths), step: median(sides), sides: sides, tint: tint, bow: bow };
  }

  function darker(ground, inner) {  // the same colour with less light
    var gg = ground[0] * ground[0] + ground[1] * ground[1] + ground[2] * ground[2], k = (ground[0] * inner[0] + ground[1] * inner[1] + ground[2] * inner[2]) / Math.max(1, gg);
    return k > 0.5 && k < 0.97 && tones(inner, ground.map(function (v) { return v * k; })) < 0.25 * tones(ground, inner);
  }

  /* A weak outer rim (dark blue card on a black mat) is easily missed: then the found outline is the frame inside
     the card. Look for a clear straight edge further out on all four sides. */
  function outerRim(img, corners, reach) {
    var map = mapping(corners); if (!map) return null;
    var buf = new Float32Array(3), found = [], step = 0.1, sides = 4;
    for (var side = 0; side < sides; side++) {
      var n = Math.round(reach / step), acc = [], rows = 70;
      for (var d = 0; d <= n; d++) acc.push([]);
      for (var i = 0; i < rows; i++) {
        var along = 0.14 + 0.72 * i / (rows - 1), prev = null;
        for (var k = 0; k <= n; k++) {
          var off = k * step + 0.5, u = side === 0 ? along * W : side === 1 ? W + off : side === 2 ? along * W : -off;
          var v = side === 0 ? -off : side === 1 ? along * H : side === 2 ? H + off : along * H;
          var p = map(u, v);
          if (p.x < 2 || p.y < 2 || p.x > img.width - 3 || p.y > img.height - 3) { prev = null; continue; }
          sample(img, p.x, p.y, buf, 0);
          var now = [buf[0], buf[1], buf[2]];
          if (prev) acc[k].push(now[0] - prev[0], now[1] - prev[1], now[2] - prev[2]);
          prev = now;
        }
      }
      var value = acc.map(function (list) {
        if (list.length < rows * 1.5) return 0;
        var s = [[], [], []]; for (var q = 0; q < list.length; q++) s[q % 3].push(list[q]);
        return Math.hypot(median(s[0]), median(s[1]), median(s[2]));  // the same step in most rows
      });
      var base = quantile(value, 0.6), best = 0, at = -1;
      for (var z = 1; z < value.length - 1; z++) if (value[z] > best) { best = value[z]; at = z; }
      found.push(best > Math.max(1.2, 4 * base) ? at * step + 0.45 : null);
    }
    if (found.some(function (f) { return f === null; })) return null;
    var grown = [map(-found[3], -found[0]), map(W + found[1], -found[0]), map(W + found[1], H + found[2]), map(-found[3], H + found[2])];
    return shapeOk(grown) ? grown : null;
  }

  function shapeOk(c) {
    var wide = (dist(c[0], c[1]) + dist(c[3], c[2])) / 2, tall = (dist(c[0], c[3]) + dist(c[1], c[2])) / 2, ratio = wide / tall;
    var pairs = [dist(c[0], c[1]) / dist(c[3], c[2]), dist(c[0], c[3]) / dist(c[1], c[2])];
    return ratio > 0.64 && ratio < 0.79 && pairs.every(function (p) { return p > 0.8 && p < 1.25; });
  }
  /* Two outlines that differ on some sides, `d` as from insideBy: is the strip between them a shadow (then the inner one
     is the card) or the border of the card? The other sides show the border colour. */
  function shadowBetween(outer, inner, d) {
    var apart = [], same = [];
    d.forEach(function (x, k) { (x > 0.25 ? apart : same).push(k); });
    if (!apart.length || same.length < 2) return false;  // a shadow falls to one or two sides
    var border = [0, 1, 2].map(function (c) { return median(same.map(function (k) { return outer.tint[k][1][c]; })); });
    var plain = same.every(function (k) { return tones(outer.tint[k][1], border) < 30; });
    return apart.every(function (k) {
      var strip = outer.tint[k][1], behind = inner.tint[k][1];
      return plain ? tones(behind, border) + 10 < tones(strip, border) : darker(outer.tint[k][0], strip) && inner.sides[k] > 1.3 * outer.sides[k];
    });
  }

  /* How far the sides of outline `b` lie inside outline `a`, in mm. */
  function insideBy(a, b) {
    var perMm = (dist(a[0], a[3]) + dist(a[1], a[2])) / 2 / H, c = { x: (a[0].x + a[2].x) / 2, y: (a[0].y + a[2].y) / 2 };
    return a.map(function (p, i) {
      var q = a[(i + 1) % 4], len = dist(p, q), nx = (q.y - p.y) / len, ny = (p.x - q.x) / len, m = { x: (b[i].x + b[(i + 1) % 4].x) / 2, y: (b[i].y + b[(i + 1) % 4].y) / 2 };
      return ((m.x - p.x) * nx + (m.y - p.y) * ny) * ((c.x - p.x) * nx + (c.y - p.y) * ny > 0 ? 1 : -1) / perMm;
    });
  }
  function cardFormat(c, img) { return shapeOk(c) && Math.abs(format(c, img) - 1) < 0.016; }

  /* Finds the card: {ok, corners, perMm (pixels per mm), edgeWidth (mm), share (how much of the outline is certain)}. */
  function findCard(img) {
    var s = shrink(img, 520), bg = background(s), values = [], top = 1;
    for (var y = 0; y < s.height; y += 2) for (var x = 0; x < s.width; x += 2) { var d = away(s, bg.plane, x, y); values.push(d); if (d > top) top = d; }
    var base = Math.max(9, 4 * bg.noise), tries = [Math.max(base, otsu(values, top) * 0.55), base, Math.max(base, otsu(values, top))], best = null;
    tries.forEach(function (t) {
      var piece = cardMask(s, bg, t);
      if (!piece || piece.share < 0.06 || piece.share > 0.97) return;
      var sides = sidesOf(piece.mask, s.width, s.height); if (!sides) return;
      var c = cornersOf(sides.lines); if (!c) return;
      c = c.map(function (p) { return { x: (p.x + 0.5) * s.factor - 0.5, y: (p.y + 0.5) * s.factor - 0.5 }; });
      var good = shapeOk(c), value = sides.share + (good ? 1 : 0);
      if (!best || value > best.value) best = { corners: c, value: value, good: good };
    });
    if (!best) return { ok: false, reason: "Im Foto ist keine Karte zu erkennen." };
    // candidates: a weaker rim further out, if there is one, then the outline of the mask with and without skipping
    // shadows; a deep shadow can shift that outline by more than a millimetre, so the search goes that far
    var found = [];
    [[outerRim(img, best.corners, 7), 0.8, false], [best.corners, 1.8, false], [best.corners, 1.8, true], [best.corners, 2.8, true]].forEach(function (start) {
      if (!start[0]) return;
      var fine = refine(img, start[0], start[1], start[2]);
      if (fine && shapeOk(fine.corners)) fine = refine(img, fine.corners, 0.45, start[2]) || fine;
      if (!fine) return;
      fine.value = fine.share + (shapeOk(fine.corners) ? 1 : 0) + (cardFormat(fine.corners, img) ? 1 : 0);
      found.push(fine);
    });
    found.sort(function (a, b) { return b.value - a.value; });
    var result = found[0];
    found.slice(1).forEach(function (other) {
      if (other.value < result.value - 0.2 || !cardFormat(other.corners, img)) return;
      var d = insideBy(result.corners, other.corners);
      if (d.every(function (x) { return x > -0.25; })) { if (shadowBetween(result, other, d)) result = other; }
      else if (d.every(function (x) { return x < 0.25; }) && !shadowBetween(other, result, insideBy(other.corners, result.corners))) result = other;
    });
    if (!result) return { ok: false, corners: best.corners, reason: "Der Umriss ist nicht klar zu erkennen." };
    return measure(img, result);
  }
  function measure(img, r) {
    var c = r.corners, perMm = (dist(c[0], c[3]) + dist(c[1], c[2])) / 2 / H, right = cardFormat(c, img), good = right && r.share > 0.6;
    return { ok: good, corners: c, perMm: perMm, edgeWidth: r.edgeWidth, share: r.share, step: r.step, bow: r.bow, format: format(c, img),
             reason: good ? null : right ? "Der Umriss ist an einer Seite unsicher." : "Der gefundene Umriss hat nicht genau das Format einer Karte." };
  }
  /* Corners set by hand: snap to the edge next to them. */
  function snap(img, corners) {
    var r = refine(img, corners, 1, true);
    if (r && r.corners.every(function (p, i) { return dist(p, corners[i]) < 2.5 * dist(corners[0], corners[3]) / H; })) return measure(img, r);
    return { ok: true, corners: corners, perMm: (dist(corners[0], corners[3]) + dist(corners[1], corners[2])) / 2 / H, edgeWidth: null, share: 0, bow: 0, reason: null };
  }

  /* ---------- 2. straight view of the card ---------- */

  /* Part of the card as an image: x, y, w, h in mm, `scale` in pixels per mm. */
  function crop(img, corners, x, y, w, h, scale) {
    var map = mapping(corners), cw = Math.round(w * scale), ch = Math.round(h * scale), out = new Uint8ClampedArray(cw * ch * 4), buf = new Float32Array(3);
    var perMm = (dist(corners[0], corners[3]) + dist(corners[1], corners[2])) / 2 / H, sub = perMm > scale * 1.4 ? 2 : 1;
    for (var j = 0; j < ch; j++) {
      for (var i = 0; i < cw; i++) {
        var r = 0, g = 0, b = 0;
        for (var q = 0; q < sub * sub; q++) {
          var p = map(x + (i + (q % sub + 0.5) / sub) / scale, y + (j + ((q / sub | 0) + 0.5) / sub) / scale);
          sample(img, p.x, p.y, buf, 0); r += buf[0]; g += buf[1]; b += buf[2];
        }
        var o = (j * cw + i) * 4, n = sub * sub;
        out[o] = r / n; out[o + 1] = g / n; out[o + 2] = b / n; out[o + 3] = 255;
      }
    }
    return { width: cw, height: ch, data: out, scale: scale, x: x, y: y };
  }
  /* Free view of the card: `at(u, v)` gives the place on the card in mm for a point of the picture (both 0 to 1).
     `across` and `down` samples are averaged per pixel, for views that squeeze the card in one direction. */
  function view(img, corners, cw, ch, at, across, down) {
    var map = mapping(corners), out = new Uint8ClampedArray(cw * ch * 4), buf = new Float32Array(3), n = (across || 1) * (down || 1);
    for (var j = 0, o = 0; j < ch; j++) {
      for (var i = 0; i < cw; i++, o += 4) {
        var r = 0, g = 0, b = 0;
        for (var q = 0; q < n; q++) {
          var m = at((i + (q % across + 0.5) / across) / cw, (j + ((q / across | 0) + 0.5) / down) / ch), p = map(m[0], m[1]);
          sample(img, p.x, p.y, buf, 0); r += buf[0]; g += buf[1]; b += buf[2];
        }
        out[o] = r / n; out[o + 1] = g / n; out[o + 2] = b / n; out[o + 3] = 255;
      }
    }
    return { width: cw, height: ch, data: out };
  }
  /* The border at one side, the whole side squeezed into the picture: `from` and `to` are the depth in mm from the edge. */
  function borderView(img, corners, side, from, to, size) {
    var at = { left: function (u, v) { return [from + u * (to - from), v * H]; }, right: function (u, v) { return [W - to + u * (to - from), v * H]; },
               top: function (u, v) { return [u * W, from + v * (to - from)]; }, bottom: function (u, v) { return [u * W, H - to + v * (to - from)]; } }[side];
    var flat = side === "top" || side === "bottom";
    return view(img, corners, size, size, at, flat ? 6 : 1, flat ? 1 : 6);
  }
  /* One edge lying flat with the card edge on top: 0 top, 1 right, 2 bottom, 3 left, as in `wear`. `depth` in mm. */
  function edgeView(img, corners, n, depth, scale) {
    var len = n % 2 ? H : W, out = 0.5;
    var at = [function (a, d) { return [a, d]; }, function (a, d) { return [W - d, a]; }, function (a, d) { return [W - a, H - d]; }, function (a, d) { return [d, H - a]; }][n];
    return view(img, corners, Math.round(len * scale), Math.round((depth + out) * scale), function (u, v) { return at(u * len, v * (depth + out) - out); }, 1, 1);
  }
  var MARGIN = 1.5;
  function straighten(img, corners, scale) { return crop(img, corners, -MARGIN, -MARGIN, W + 2 * MARGIN, H + 2 * MARGIN, scale || 16); }

  /* ---------- 3. centering ---------- */

  /* Pixel index for a depth (pixels from the edge) and a position along the side (mm). */
  function reader(card, side) {
    var s = card.scale, w = card.width;
    return function (depth, along) {
      var a = (MARGIN + along) * s, d = MARGIN * s + depth, x, y;
      if (side === "left") { x = d; y = a; } else if (side === "right") { x = (MARGIN * 2 + W) * s - 1 - d; y = a; }
      else if (side === "top") { x = a; y = d; } else { x = a; y = (MARGIN * 2 + H) * s - 1 - d; }
      return (Math.round(y) * w + Math.round(x)) * 4;
    };
  }

  /* Where does the plain border end? Each row gives the depth at which the colour leaves the border colour; the border
     is real if most rows say the same. Works for art that starts right at the border without a printed line.
     {mm, share, tilt, color} or null. */
  function borderEnd(card, side) {
    var s = card.scale, vertical = side === "left" || side === "right", length = vertical ? H : W, rows = 120, data = card.data, at = reader(card, side);
    var last = Math.round(Math.min(9, (vertical ? W : H) / 6) * s), start = Math.round(0.9 * s), refs = [], own = [], pts = [], r, d;
    var along = function (r) { return length * (0.12 + 0.76 * r / (rows - 1)); };
    for (r = 0; r < rows; r++) {
      var c = [[], [], []];
      for (d = Math.round(0.45 * s); d <= Math.round(0.85 * s); d++) { var i = at(d, along(r)); c[0].push(data[i]); c[1].push(data[i + 1]); c[2].push(data[i + 2]); }
      own.push(c.map(median));
    }
    for (r = 0; r < rows; r++) refs.push([0, 1, 2].map(function (k) { return median(own.slice(Math.max(0, r - 6), r + 7).map(function (o) { return o[k]; })); }));
    var all = [0, 1, 2].map(function (k) { return median(refs.map(function (o) { return o[k]; })); });
    if (quantile(own.map(function (o, i) { return tones(o, refs[i]); }), 0.7) > 14 || quantile(refs.map(function (o) { return tones(o, all); }), 0.8) > 42) return null;  // no plain border
    var gap = function (r, d) { var i = at(d, along(r)); return Math.hypot(data[i] - refs[r][0], data[i + 1] - refs[r][1], data[i + 2] - refs[r][2]); };
    for (r = 0; r < rows; r++) {
      for (d = start; d < last; d++) if (gap(r, d) > 26 && gap(r, d + 1) > 26 && gap(r, d + 2) > 26) break;
      if (d >= last || d < start + 2) continue;  // no end found, or no border at all in this row
      var deep = Math.max(gap(r, d + 2), gap(r, d + 3), gap(r, d + 4)) / 2, k = d + 1;
      while (k > start && gap(r, k - 1) > deep) k--;
      while (k < d + 5 && gap(r, k) <= deep) k++;
      var a = gap(r, k - 1), b = gap(r, k);
      pts.push({ x: along(r), y: (k - 1 + (b > a ? Math.max(0, Math.min(1, (deep - a) / (b - a))) : 0.5) + 0.5) / s });
    }
    var line = fitLine(pts, 0.09, 24);
    if (!line || Math.abs(line.nx / line.ny) > 0.012) return null;
    return { mm: (line.c - line.nx * length / 2) / line.ny, share: line.hit / rows, tilt: -line.nx / line.ny * length * 0.74, color: all };
  }

  /* Straight lines parallel to a side, as depth in mm from the edge: [{mm, value, before, after, tilt}]. */
  function frameLines(card, side) {
    var s = card.scale, vertical = side === "left" || side === "right", length = vertical ? H : W, inner = Math.min(12, (vertical ? W : H) / 4);
    var first = Math.round(0.5 * s), last = Math.round(inner * s), rows = 110, data = card.data, half = Math.max(1, Math.round(0.07 * s)), at = reader(card, side);
    // colour step at every depth and row
    var n = last + 6 * s | 0, steps = [];
    for (var r = 0; r < rows; r++) {
      var along = length * (0.13 + 0.74 * r / (rows - 1)), line = new Float32Array(n * 3), col = [];
      for (var d = 0; d < n; d++) { var i = at(d, along); line[d * 3] = data[i]; line[d * 3 + 1] = data[i + 1]; line[d * 3 + 2] = data[i + 2]; }
      for (var e = 0; e < n; e++) {
        var sum = [0, 0, 0];
        for (var k = 1; k <= half; k++) for (var c = 0; c < 3; c++) sum[c] += (line[Math.min(n - 1, e + k) * 3 + c] - line[Math.max(0, e - k) * 3 + c]) / half;
        col.push(sum);
      }
      steps.push(col);
    }
    var out = [], tilts = [0, -0.2, 0.2, -0.4, 0.4, -0.6, 0.6], score = new Float32Array(n), tiltAt = new Float32Array(n);
    for (var z = first; z < last; z++) {
      for (var t = 0; t < tilts.length; t++) {
        var ch = [[], [], []];
        for (var q = 0; q < rows; q++) {
          var dd = Math.round(z + tilts[t] * s * (q / (rows - 1) - 0.5)), g = steps[q][Math.max(0, Math.min(n - 1, dd))];
          ch[0].push(g[0]); ch[1].push(g[1]); ch[2].push(g[2]);
        }
        // the same colour step in most rows (median) is a frame line, art gives a different one in every row
        var v = Math.hypot(median(ch[0]), median(ch[1]), median(ch[2]));
        if (v > score[z] * (t ? 1.08 : 1)) { score[z] = v; tiltAt[z] = tilts[t]; }
      }
    }
    for (var m = first + 1; m < last - 1; m++) {
      if (score[m] < 9 || score[m] < score[m - 1] || score[m] <= score[m + 1]) continue;
      var strongest = true; for (var u = Math.max(first, m - half * 2); u <= Math.min(last - 1, m + half * 2); u++) if (score[u] > score[m]) strongest = false;
      if (!strongest) continue;
      var den = score[m - 1] - 2 * score[m] + score[m + 1], sub = den ? 0.5 * (score[m - 1] - score[m + 1]) / den : 0;
      var tone = function (from) {
        var c3 = [[], [], []];
        for (var q2 = 0; q2 < rows; q2 += 2) { var i2 = at(m + from, length * (0.13 + 0.74 * q2 / (rows - 1))); c3[0].push(data[i2]); c3[1].push(data[i2 + 1]); c3[2].push(data[i2 + 2]); }
        return c3.map(median);
      };
      out.push({ mm: (m + 0.5 + Math.max(-0.5, Math.min(0.5, sub))) / s, value: score[m], tilt: tiltAt[m], before: tone(-half * 3), after: tone(half * 3) });
    }
    return out.sort(function (a, b) { return b.value - a.value; }).slice(0, 8);
  }
  function tones(a, b) { return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); }

  /* The same line on two opposite sides: same colours outside and inside, both clear, rather far out than deep in the art. */
  function pairLines(a, b) {
    var best = null;
    a.forEach(function (p) {
      b.forEach(function (q) {
        var off = Math.max(p.mm, q.mm) / (p.mm + q.mm); if (off > 0.86) return;
        var same = Math.exp(-(tones(p.before, q.before) + tones(p.after, q.after)) / 70);
        var value = Math.sqrt(p.value * q.value) * same * Math.exp(-(p.mm + q.mm) / 26) * (1 - Math.max(0, off - 0.6));
        if (!best || value > best.value) best = { a: p, b: q, value: value, same: same };
      });
    });
    return best;
  }

  /* Distances from the card edge to the printed frame in mm: {left, right, top, bottom, sureX, sureY}. `turn`: the print
     is turned against the card, in mm over the long side; only if all four sides say the same, a bent card does not. */
  function findFrame(card) {
    var pick = function (first, second) {
      var a = borderEnd(card, first), b = borderEnd(card, second), ends = a && b && tones(a.color, b.color) < 60 ? Math.min(a.share, b.share) : 0;
      if (ends > 0.6) return { a: a, b: b, sure: true };
      var p = pairLines(frameLines(card, first), frameLines(card, second));
      if (p && p.value > 11 && p.same > 0.55) return { a: p.a, b: p.b, sure: true };
      if (ends > 0.45) return { a: a, b: b, sure: true };
      return p ? { a: p.a, b: p.b, sure: false } : null;
    };
    var x = pick("left", "right"), y = pick("top", "bottom");
    var turns = x && y && x.sure && y.sure ? [x.a.tilt, -x.b.tilt, -y.a.tilt * H / W, y.b.tilt * H / W] : [0], same = turns.every(function (t) { return t > 0.1; }) || turns.every(function (t) { return t < -0.1; });
    return { left: x ? x.a.mm : 3, right: x ? x.b.mm : 3, top: y ? y.a.mm : 3, bottom: y ? y.b.mm : 3, sureX: !!x && x.sure, sureY: !!y && y.sure, turn: same ? Math.abs(median(turns)) : 0 };
  }
  /* Larger share of two opposite borders in percent: 54.2 for "54/46"; `error` for a reading error of 0.07 mm. */
  function centering(a, b) {
    var sum = a + b;
    if (!(sum > 0)) return null;
    return { value: Math.max(a, b) / sum * 100, error: Math.min(9, 0.07 / sum * 100) };
  }

  /* ---------- 4. white spots on corners and edges ---------- */

  /* Light spots directly at the edge compared with the border next to them. Lengths in mm.
     {corners: [tl, tr, br, bl], edges: [top, right, bottom, left], spots: [{x, y, mm}], pale: border too light to judge,
      glow: background too light}. An edge that is light over most of its length is a reflection or the cut edge seen
      from the side, not wear: null. */
  function wear(card) {
    var s = card.scale, w = card.width, d = card.data, step = 0.2, spots = [], pale = 0, glow = 0, total = 0;
    var lum = function (x, y) {
      var i = (Math.max(0, Math.min(card.height - 1, Math.round((y + MARGIN) * s))) * w + Math.max(0, Math.min(w - 1, Math.round((x + MARGIN) * s)))) * 4;
      return [d[i], d[i + 1], d[i + 2]];
    };
    var bright = function (c) { return 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]; };
    var mean = function (list) { var o = [0, 0, 0]; list.forEach(function (c) { o[0] += c[0] / list.length; o[1] += c[1] / list.length; o[2] += c[2] / list.length; }); return o; };
    var sides = [
      { name: "top", len: W, at: function (a, k) { return [a, k]; } }, { name: "right", len: H, at: function (a, k) { return [W - k, a]; } },
      { name: "bottom", len: W, at: function (a, k) { return [W - a, H - k]; } }, { name: "left", len: H, at: function (a, k) { return [k, H - a]; } }];
    var radius = 3.2, edges = [0, 0, 0, 0], corners = [0, 0, 0, 0];
    var judge = function (rim, inside, out) {
      total++;
      var b0 = bright(inside), b1 = bright(rim);
      if (b0 > 175) { pale++; return false; }
      if (bright(out) > 165) glow++;
      var grey = Math.max.apply(null, rim) - Math.min.apply(null, rim), was = Math.max.apply(null, inside) - Math.min.apply(null, inside);
      return b1 - b0 > 34 && b1 > 95 && grey < Math.max(was * 0.85, 40) && b1 > bright(out) + 12;
    };
    sides.forEach(function (side, n) {
      var run = 0, flush = function (a) { if (run >= 1) { var p = side.at(a - (run + 1) * step / 2, 0.3); spots.push({ x: p[0], y: p[1], mm: run * step, side: n }); edges[n] += run * step; } run = 0; };
      for (var a = radius + 0.3; a < side.len - radius - 0.3; a += step) {
        var rim = mean([0.18, 0.26, 0.34].map(function (k) { var p = side.at(a, k); return lum(p[0], p[1]); }));
        var inside = mean([0.95, 1.15, 1.35].map(function (k) { var p = side.at(a, k); return lum(p[0], p[1]); }));
        var o = side.at(a, -0.7);
        if (judge(rim, inside, lum(o[0], o[1]))) run++; else flush(a);
      }
      flush(side.len - radius - 0.3);
      if (edges[n] > side.len * 0.4) { edges[n] = null; spots = spots.filter(function (p) { return p.side !== n; }); }
    });
    // rounded corners: walk along the quarter circle
    var centers = [[radius, radius, 180], [W - radius, radius, 270], [W - radius, H - radius, 0], [radius, H - radius, 90]];
    centers.forEach(function (c, n) {
      var count = 0, steps = Math.round(radius * Math.PI / 2 / step);
      for (var i = 0; i <= steps; i++) {
        var a = (c[2] + 90 * i / steps) * Math.PI / 180, cos = Math.cos(a), sin = Math.sin(a);
        // the real edge of the rounded corner: coming from outside, the first clear change of colour
        var ground = mean([1.5, 1.7, 1.9].map(function (k) { return lum(c[0] + cos * (radius + k), c[1] + sin * (radius + k)); })), far = [], most = 0, edge = radius;
        for (var r = radius + 1.4; r >= radius - 1.2; r -= 0.06) { var g = tones(lum(c[0] + cos * r, c[1] + sin * r), ground); far.push([r, g]); if (g > most) most = g; }
        for (var q = 0; q < far.length; q++) if (far[q][1] > most / 2) { edge = far[q][0]; break; }
        var pick = function (depth) { return lum(c[0] + cos * (edge - depth), c[1] + sin * (edge - depth)); };
        if (judge(mean([0.2, 0.28, 0.36].map(pick)), mean([1.0, 1.2, 1.4].map(pick)), lum(c[0] + cos * (edge + 0.7), c[1] + sin * (edge + 0.7)))) {
          count++; if (count === 1 || i % 3 === 0) spots.push({ x: c[0] + cos * (edge - 0.3), y: c[1] + sin * (edge - 0.3), mm: step });
        }
      }
      corners[n] = count * step;
    });
    return { corners: corners, edges: edges, spots: spots, pale: pale / total > 0.35, glow: glow / total > 0.35 };
  }
  /* 0 flawless, 1 tiny, 2 visible, 3 clear or in several places; null if the photo does not allow it. */
  function wearLevels(w) {
    if (w.pale || w.glow) return { corners: null, edges: null };
    var c = Math.max.apply(null, w.corners), known = w.edges.filter(function (x) { return x !== null; }), e = known.reduce(function (a, b) { return a + b; }, 0);
    if (known.length < 3) return { corners: null, edges: null };
    var many = w.corners.filter(function (x) { return x >= 0.9; }).length;
    return { corners: c < 0.3 ? 0 : c < 0.9 ? 1 : c >= 3.5 || many >= 3 ? 3 : 2, edges: e < 0.5 ? 0 : e < 1.5 ? 1 : e < 9 ? 2 : 3 };
  }

  /* ---------- 5. is the photo good enough? ---------- */

  var BENT = 0.13;  // mm that the middle of a side bulges, from about 1 mm bend on
  function photoNotes(found, card) {
    var out = [], d = card.data, n = d.length / 4, white = 0;
    for (var i = 0; i < d.length; i += 4) if (d[i] > 250 && d[i + 1] > 250 && d[i + 2] > 250) white++;
    if (found.perMm < 13) out.push("Die Karte ist im Foto zu klein. Geh näher ran, bis sie das Bild fast ausfüllt.");
    if (found.edgeWidth !== null && found.edgeWidth > 0.34) out.push("Das Foto ist unscharf. Handy ruhig halten und auf die Karte tippen, bis sie scharf ist.");
    if (found.bow > BENT) out.push("Die Karte wölbt sich, dadurch ist die Zentrierung etwas ungenauer.");
    if (white / n > 0.05) out.push("Helle Stellen oder Spiegelungen. Lampe zur Seite, kein Blitz, ohne Hülle.");
    return out;
  }

  /* Fine structures (scratches, print lines) with strong contrast, colours removed. */
  function contrastView(card) {
    var w = card.width, h = card.height, n = w * h, g = new Float32Array(n), d = card.data, r = Math.max(3, Math.round(card.scale * 0.45));
    for (var i = 0; i < n; i++) g[i] = 0.3 * d[4 * i] + 0.59 * d[4 * i + 1] + 0.11 * d[4 * i + 2];
    var blur = function (src) {
      var tmp = new Float32Array(n), out = new Float32Array(n), x, y, sum, k;
      for (y = 0; y < h; y++) { sum = 0; for (k = -r; k <= r; k++) sum += src[y * w + Math.min(w - 1, Math.max(0, k))]; for (x = 0; x < w; x++) { tmp[y * w + x] = sum / (2 * r + 1); sum += src[y * w + Math.min(w - 1, x + r + 1)] - src[y * w + Math.max(0, x - r)]; } }
      for (x = 0; x < w; x++) { sum = 0; for (k = -r; k <= r; k++) sum += tmp[Math.min(h - 1, Math.max(0, k)) * w + x]; for (y = 0; y < h; y++) { out[y * w + x] = sum / (2 * r + 1); sum += tmp[Math.min(h - 1, y + r + 1) * w + x] - tmp[Math.max(0, y - r) * w + x]; } }
      return out;
    };
    var low = blur(g), diff = new Float32Array(n); for (i = 0; i < n; i++) diff[i] = Math.abs(g[i] - low[i]);
    var amount = blur(diff), out = new Uint8ClampedArray(n * 4);
    for (i = 0; i < n; i++) { var v = 128 + (g[i] - low[i]) * 42 / (amount[i] + 5); out[4 * i] = out[4 * i + 1] = out[4 * i + 2] = v; out[4 * i + 3] = 255; }
    return { width: w, height: h, data: out, scale: card.scale };
  }

  return { W: W, H: H, MARGIN: MARGIN, findCard: findCard, snap: snap, mapping: mapping, crop: crop, borderView: borderView, edgeView: edgeView, straighten: straighten, findFrame: findFrame, centering: centering,
           wear: wear, wearLevels: wearLevels, photoNotes: photoNotes, contrastView: contrastView, frameLines: frameLines, borderEnd: borderEnd, BENT: BENT };
})();
if (typeof module !== "undefined") module.exports = CardScan;
