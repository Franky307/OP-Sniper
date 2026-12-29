// Encrypts the push address given as JSON on stdin with app/pushseal.js; tests/test_push.py decrypts it in Python.
if (!globalThis.crypto) globalThis.crypto = require("crypto").webcrypto;
const PushSeal = require("../app/pushseal.js");
const { entry, key } = JSON.parse(require("fs").readFileSync(0, "utf8"));
PushSeal.seal(entry, key).then((sealed) => console.log(JSON.stringify(sealed)));
