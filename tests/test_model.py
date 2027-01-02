import shutil
import tempfile
import unittest
from pathlib import Path

from opsniper import db, engine, features
from opsniper import model as model_lib
from opsniper.config import Settings

from synthetic import build_market


@unittest.skipUnless(model_lib.sklearn_available(), "scikit-learn not installed")
class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(":memory:")
        cls.last_day = build_market(cls.conn)
        cls.settings = Settings()
        cls.settings.model.test_days = 90
        series = features.load_series(cls.conn, min_price=cls.settings.scan_min_market_usd)
        cls.rows = features.training_rows(series, cls.settings.tier1_keywords, cls.settings.scan_min_market_usd)
        cls.bundle, cls.metrics = model_lib.train(cls.rows, cls.settings.model)
        cls.tmp = Path(tempfile.mkdtemp())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
        cls.conn.close()

    def test_rows_have_all_features_and_labels(self):
        self.assertGreater(len(self.rows), 2000)
        sample = self.rows[100]
        for name in features.FEATURES:
            self.assertIn(name, sample)
        self.assertTrue(any(r["_label"] is None for r in self.rows))  # the most recent month has no outcome yet

    def test_walk_forward_has_embargo(self):
        m = self.metrics
        self.assertLess(m["train_until"], m["test_from"])
        self.assertTrue(all(r["_day"] < m["train_until"] for r in self.rows
                            if r["_label"] is not None and r["_day"] < m["train_until"]))

    def test_model_learns_the_pattern(self):
        # Dips recover in the synthetic market, so the model must beat chance clearly.
        self.assertGreater(self.metrics["auc"], 0.65)
        self.assertGreater(self.metrics["top10_hit_rate"], self.metrics["base_rate"])
        self.assertTrue(model_lib.passes_quality(self.metrics, self.settings.model))

    def test_first_model_is_promoted_and_round_trips(self):
        promote, reason = model_lib.compare(self.bundle, None, self.rows, self.settings.model)
        self.assertTrue(promote, reason)
        path = self.tmp / "model.pkl"
        model_lib.save(self.bundle, path)
        self.assertTrue(path.with_suffix(".json").exists())
        loaded = model_lib.load(path)
        self.assertIsNotNone(loaded)
        self.assertEqual(len(model_lib.predict(loaded, self.rows[:5])), 5)

    def test_probabilities_match_what_happened(self):
        curve = self.bundle["calibration"]
        self.assertEqual(curve["y"], sorted(curve["y"]))
        test = [r for r in self.rows if r["_label"] is not None and r["_day"] >= self.metrics["test_from"]]
        raw = self.bundle["walk_forward_model"].predict_proba(model_lib._matrix(test))[:, 1]
        said = [model_lib.corrected(curve, float(p)) for p in raw]
        self.assertAlmostEqual(sum(said) / len(said), self.metrics["base_rate"], delta=0.01)
        self.assertEqual(model_lib.corrected({"x": [0.2, 0.6], "y": [0.1, 0.3]}, 0.4), 0.2)
        self.assertEqual([model_lib.corrected({"x": [0.2, 0.6], "y": [0.1, 0.3]}, p) for p in (0.0, 0.9)], [0.1, 0.3])

    def test_unreadable_model_never_stops_the_daily_run(self):
        path = self.tmp / "broken.pkl"
        path.write_bytes(b"\x80\x04cunknown.module\nThing\n.")
        self.assertIsNone(model_lib.load(path))

    def test_weak_challenger_is_rejected(self):
        weak = {"meta": {"metrics": dict(self.metrics, auc=0.51)}}
        promote, _ = model_lib.compare(weak, self.bundle, self.rows, self.settings.model)
        self.assertFalse(promote)

    def test_newer_data_replaces_an_equally_good_model(self):
        days = sorted({r["_day"] for r in self.rows if r["_label"] is not None})
        known = [r for r in self.rows if r["_day"] <= days[-len(days) // 8]]
        champion, _ = model_lib.train(known, self.settings.model)
        promote, reason = model_lib.compare(self.bundle, champion, self.rows, self.settings.model)
        self.assertTrue(promote, reason)
        self.assertIn("neuen Fällen", reason)  # a real race on new data, not only the quality check

    def test_not_enough_data(self):
        with self.assertRaises(model_lib.NotEnoughData):
            model_lib.train(self.rows[:50], self.settings.model)

    def test_analysis_uses_model(self):
        analysis = engine.analyse(self.conn, self.settings, [], self.last_day, 0.9, bundle=self.bundle)
        self.assertIsNotNone(analysis.model_meta)
        evaluated = analysis.scanner + analysis.biggest_drops
        self.assertTrue(evaluated, "expected some scanner hits in the synthetic market")
        self.assertTrue(all(ev.model_prob is not None for ev in evaluated))


if __name__ == "__main__":
    unittest.main()
