/* Encrypts the push address of this phone for the key pair of the app. The logs of a public repository show repository
   variables in clear; this way only the runs on GitHub can read the address, with the private key from the secret.
   Counterpart: `unseal` in opsniper/notify.py (ECDH P-256, HKDF-SHA256, AES-256-GCM). */
var PushSeal = (function () {
  "use strict";
  var P256 = { name: "ECDH", namedCurve: "P-256" }, INFO = "op-sniper push";

  function b64(buf) { return btoa(String.fromCharCode.apply(null, new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
  function bytes(text) {
    var raw = atob((text + "=".repeat((4 - text.length % 4) % 4)).replace(/-/g, "+").replace(/_/g, "/")), out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }
  function utf8(text) { return new TextEncoder().encode(text); }

  /* Short mark of a push address: finds the own entry again without showing the address. */
  function id(endpoint) {
    return crypto.subtle.digest("SHA-256", utf8(endpoint)).then(function (hash) { return b64(hash).slice(0, 16); });
  }

  /* entry: {endpoint, keys, device, added}; publicKey: public push key of the app (65 bytes, base64url). */
  function seal(entry, publicKey) {
    var salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12)), own = null;
    return Promise.all([crypto.subtle.generateKey(P256, false, ["deriveBits"]), crypto.subtle.importKey("raw", bytes(publicKey), P256, false, [])]).then(function (r) {
      own = r[0];
      return crypto.subtle.deriveBits({ name: "ECDH", public: r[1] }, own.privateKey, 256);
    }).then(function (shared) {
      return crypto.subtle.importKey("raw", shared, { name: "HKDF" }, false, ["deriveKey"]);
    }).then(function (base) {
      return crypto.subtle.deriveKey({ name: "HKDF", hash: "SHA-256", salt: salt, info: utf8(INFO) }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt"]);
    }).then(function (key) {
      return Promise.all([crypto.subtle.exportKey("raw", own.publicKey), crypto.subtle.encrypt({ name: "AES-GCM", iv: iv }, key, utf8(JSON.stringify(entry))), id(entry.endpoint)]);
    }).then(function (r) {
      return { id: r[2], device: entry.device, added: entry.added, sealed: [r[0], salt, iv, r[1]].map(b64).join(".") };
    });
  }

  return { b64: b64, bytes: bytes, id: id, seal: seal };
})();
if (typeof module !== "undefined") module.exports = PushSeal;
