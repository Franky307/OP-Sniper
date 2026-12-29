"""Grading-Check of the app: the picture analysis and the grading rules are JavaScript, their checks run with Node."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class GraderTests(unittest.TestCase):
    def run_node(self, name):
        node = shutil.which("node")
        if not node:
            self.skipTest("node fehlt")
        done = subprocess.run([node, str(ROOT / "tests" / name)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_grading_rules(self):
        self.run_node("grading_check.js")

    def test_card_in_a_photo(self):
        self.run_node("cardscan_check.js")

    def test_the_app_loads_and_caches_the_scripts(self):
        page = (ROOT / "app" / "index.html").read_text(encoding="utf-8")
        worker = (ROOT / "app" / "sw.js").read_text(encoding="utf-8")
        for name in ("offertext.js", "cardscan.js", "grading.js", "grader.js"):
            self.assertIn(f'<script src="{name}?v=', page)
            self.assertIn(f'"{name}"', worker)


if __name__ == "__main__":
    unittest.main()
