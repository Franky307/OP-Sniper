import json
import shutil
import subprocess
import unittest
from pathlib import Path

from opsniper import offertext

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "tests" / "offer_cases.json").read_text(encoding="utf-8"))


class OfferTextTests(unittest.TestCase):
    def test_cases(self):
        for case in CASES:
            with self.subTest(case["text"]):
                v = offertext.classify(case["text"], case.get("kind", "card"), case.get("source", "cardmarket"),
                                       case.get("name", ""))
                got = {"language": v.language, "issues": v.issues, "hints": v.hints, "good": v.good, "raw": v.raw,
                       "graded": v.graded.name if v.graded else None}
                for key, value in got.items():
                    if key in case:
                        self.assertEqual(value, case[key], (key, got))

    def test_the_app_gives_the_same_answers(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node fehlt")
        done = subprocess.run([node, str(ROOT / "tests" / "offertext_check.js")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_problems_in_german(self):
        v = offertext.classify("japanisch, ohne Promo", "sealed")
        self.assertEqual(v.problems, ["Japanisch", "Inhalt fehlt laut Text"])
        self.assertFalse(v.usable)
        self.assertTrue(offertext.classify("NM, englisch").usable)

    def test_description_without_terms_and_conditions(self):
        raw = ("<div><p>Verkaufe hier ein Display OP-13, englisch.</p><p>Die Promo fehlt leider.</p></div>"
               "<style>.x{color:red}</style><p>Sollte die Ware beschädigt ankommen, bitte melden.</p>"
               "<h3>Widerrufsbelehrung</h3><p>Sie haben das Recht, bei geöffneten Waren ...</p>")
        text = offertext.description_text(raw)
        self.assertNotIn("Widerruf", text)
        self.assertNotIn("Sollte", text)
        v = offertext.classify(text, "sealed", "description")
        self.assertEqual((v.language, v.issues), ("en", ["missing"]))
        clean = offertext.description_text("<p>One Piece Display, sealed, English</p><p>If the item is damaged, contact us.</p>")
        self.assertEqual(offertext.classify(clean, "sealed", "description").issues, [])


if __name__ == "__main__":
    unittest.main()
