"""Learning model: probability that a card is worth at least `label_up` more after `horizon_days`.

Training is honest about time:
- Walk-forward: the model is fitted on older data and tested on the most recent months it never saw.
- Embargo: training rows end `horizon_days` before the test window, so no training label peeks into it.
- Champion/challenger: a new model replaces the current one only if it is at least as good on data
  that neither of them was trained on, and it has to pass a minimum quality bar.

Needs scikit-learn (requirements-ml.txt). Without it the app runs on the fixed points alone.
"""
from __future__ import annotations

import json
import math
import pickle
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .features import FEATURES


class NotEnoughData(Exception):
    pass


@dataclass
class ModelSettings:
    enabled: bool = True
    path: str = "models/model.pkl"
    horizon_days: int = 30
    label_up: float = 0.10
    test_days: int = 120
    min_auc: float = 0.55
    high_prob: float = 0.25  # corrected probabilities, see `calibrate`
    low_prob: float = 0.05
    min_train_rows: int = 500
    min_test_rows: int = 100


def sklearn_available() -> bool:
    try:
        import sklearn  # noqa: F401
        return True
    except ImportError:
        return False


def _matrix(rows: list[dict]) -> list[list[float]]:
    return [[float(row[name]) for name in FEATURES] for row in rows]


def _fit_matrix(rows: list[dict]) -> list[list[float]]:
    """Training matrix: a feature without any value (e.g. `meta_share` before tournament data exists) becomes a
    constant 0 column, which the trees ignore; scikit-learn cannot bin a column that is entirely missing."""
    matrix = _matrix(rows)
    for j in range(len(FEATURES)):
        if all(math.isnan(r[j]) for r in matrix):
            for r in matrix:
                r[j] = 0.0
    return matrix


def _auc(labels: list[int], scores: list[float]) -> float | None:
    from sklearn.metrics import roc_auc_score

    if len(set(labels)) < 2:
        return None
    return float(roc_auc_score(labels, scores))


def _new_classifier():
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=40,
        l2_regularization=1.0, random_state=42,
    )


def evaluate_predictions(rows: list[dict], probs: list[float]) -> dict:
    labels = [row["_label"] for row in rows]
    forwards = [row["_forward"] for row in rows]
    order = sorted(range(len(rows)), key=lambda k: -probs[k])
    top = order[: max(1, len(order) // 10)]
    probs = [float(p) for p in probs]
    return {
        "auc": _auc(labels, probs),
        "rows": len(rows),
        "base_rate": sum(labels) / len(labels),
        "top10_hit_rate": sum(labels[k] for k in top) / len(top),
        "top10_avg_return": float(statistics.mean(forwards[k] for k in top)),
        "all_avg_return": float(statistics.mean(forwards)),
        "brier": float(statistics.mean((p - y) ** 2 for p, y in zip(probs, labels))),
    }


def calibrate(probs: list[float], labels: list[int]) -> dict:
    """What a raw probability was really worth in the test period: the model promises about twice as much as happens.
    Monotonic curve as support points, so the order of the cards stays the same. Never 0 or 100 %."""
    from sklearn.isotonic import IsotonicRegression

    curve = IsotonicRegression(y_min=0.01, y_max=0.95, out_of_bounds="clip").fit([float(p) for p in probs], labels)
    return {"x": [float(v) for v in curve.X_thresholds_], "y": [float(v) for v in curve.y_thresholds_]}


def corrected(curve: dict, prob: float) -> float:
    x, y = curve["x"], curve["y"]
    if prob <= x[0]:
        return y[0]
    for i in range(1, len(x)):
        if prob <= x[i]:
            share = (prob - x[i - 1]) / (x[i] - x[i - 1]) if x[i] > x[i - 1] else 1.0
            return y[i - 1] + share * (y[i] - y[i - 1])
    return y[-1]


def train(rows: list[dict], settings: ModelSettings) -> tuple[object, dict]:
    """Fit, test walk-forward, then refit on everything. Returns (bundle, metrics)."""
    labeled = sorted((r for r in rows if r["_label"] is not None), key=lambda r: r["_day"])
    if not labeled:
        raise NotEnoughData("Keine Zeilen mit bekanntem Ergebnis.")
    last_day = date.fromisoformat(labeled[-1]["_day"])
    test_start = (last_day - timedelta(days=settings.test_days)).isoformat()
    train_end = (last_day - timedelta(days=settings.test_days + settings.horizon_days)).isoformat()
    train_rows = [r for r in labeled if r["_day"] < train_end]
    test_rows = [r for r in labeled if r["_day"] >= test_start]
    if len(train_rows) < settings.min_train_rows or len(test_rows) < settings.min_test_rows:
        raise NotEnoughData(
            f"Zu wenig Daten: {len(train_rows)} Trainings- und {len(test_rows)} Testzeilen "
            f"(mindestens {settings.min_train_rows} und {settings.min_test_rows})."
        )
    if len({r["_label"] for r in train_rows}) < 2:
        raise NotEnoughData("Die Trainingsdaten enthalten nur eine Klasse.")

    walk_forward = _new_classifier()
    walk_forward.fit(_fit_matrix(train_rows), [r["_label"] for r in train_rows])
    test_probs = list(walk_forward.predict_proba(_matrix(test_rows))[:, 1])
    metrics = evaluate_predictions(test_rows, test_probs)
    metrics.update({
        "train_rows": len(train_rows),
        "train_until": train_end,
        "test_from": test_start,
        "test_until": labeled[-1]["_day"],
    })

    final = _new_classifier()
    final.fit(_fit_matrix(labeled), [r["_label"] for r in labeled])
    bundle = {
        "model": final,
        "walk_forward_model": walk_forward,
        "features": list(FEATURES),
        "calibration": calibrate(test_probs, [r["_label"] for r in test_rows]),
        "meta": {
            "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "label_cutoff_day": labeled[-1]["_day"],
            "horizon_days": settings.horizon_days,
            "label_up": settings.label_up,
            "metrics": metrics,
        },
    }
    return bundle, metrics


SAME_AUC = 0.01  # differences below this are noise


def passes_quality(metrics: dict, settings: ModelSettings) -> bool:
    auc = metrics.get("auc")
    return auc is not None and auc >= settings.min_auc and metrics["top10_hit_rate"] > metrics["base_rate"]


def compare(challenger: dict, champion: dict | None, rows: list[dict], settings: ModelSettings) -> tuple[bool, str]:
    """Decide whether the challenger replaces the champion."""
    c_metrics = challenger["meta"]["metrics"]
    if not passes_quality(c_metrics, settings):
        return False, (f"Neues Modell zu schwach (AUC {c_metrics.get('auc')}, Mindestwert {settings.min_auc}). "
                       "Das bisherige Regelwerk bleibt aktiv.")
    if champion is None:
        return True, "Erstes Modell übernommen."

    cutoff = champion["meta"]["label_cutoff_day"]
    fresh = [r for r in rows if r["_label"] is not None and r["_day"] > cutoff]
    if len(fresh) >= settings.min_test_rows and len({r["_label"] for r in fresh}) == 2:
        # A fair race: the new recipe may only know what the champion knew on its cutoff day. Its walk-forward model is
        # five months older and would always lose, so nothing newer would ever be learned.
        known = [r for r in rows if r["_label"] is not None and r["_day"] <= cutoff]
        matrix = _matrix(fresh)
        labels = [r["_label"] for r in fresh]
        champion_auc = _auc(labels, list(champion["model"].predict_proba(matrix)[:, 1]))
        rival = _new_classifier().fit(_fit_matrix(known), [r["_label"] for r in known])
        challenger_auc = _auc(labels, list(rival.predict_proba(matrix)[:, 1]))
        if challenger_auc is not None and champion_auc is not None:
            race = f"AUC {challenger_auc:.3f} gegen {champion_auc:.3f} auf {len(fresh)} neuen Fällen"
            if challenger_auc >= champion_auc - SAME_AUC:
                return True, f"Neues Modell übernommen: mindestens gleich gut ({race}) und mit neueren Daten gelernt."
            return False, f"Bisheriges Modell bleibt ({race})."

    old_auc = champion["meta"]["metrics"].get("auc") or 0
    new_auc = c_metrics.get("auc") or 0
    if new_auc >= old_auc - 0.02:
        return True, f"Zu wenig neue Daten für den direkten Vergleich; neues Modell besteht die Prüfung (AUC {new_auc:.3f})."
    return False, f"Bisheriges Modell bleibt (Test-AUC {old_auc:.3f} gegen {new_auc:.3f})."


def save(bundle: dict, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        pickle.dump(bundle, handle)
    summary = {key: value for key, value in bundle["meta"].items()}
    path.with_suffix(".json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")


def load(path: str | Path) -> dict | None:
    path = Path(path)
    if not path.exists() or not sklearn_available():
        return None
    try:
        with open(path, "rb") as handle:
            bundle = pickle.load(handle)
    except Exception as error:  # noqa: BLE001 - e.g. saved with another scikit-learn: the fixed rules work without it
        print(f"KI-Modell nicht lesbar ({type(error).__name__}). Bis zum nächsten Training gelten nur die festen Regeln.")
        return None
    if bundle.get("features") != list(FEATURES) or "calibration" not in bundle:
        return None  # features or format changed since training: retrain first
    return bundle


def predict(bundle: dict, feature_rows: list[dict]) -> list[float]:
    if not feature_rows:
        return []
    probs = bundle["model"].predict_proba(_matrix(feature_rows))[:, 1]
    return [corrected(bundle["calibration"], float(p)) for p in probs]
