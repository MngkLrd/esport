import json
import math
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from esports_quant.core import Book, Config, Engine, Market
from esports_quant.learning import FEATURES, OnlineLearner


def make_book(mid, t, depth=100., skew=0.):
    bids = {
        round(mid - .01, 4): depth * (1. + skew),
        round(mid - .02, 4): depth * .8,
        round(mid - .03, 4): depth * .6,
        round(mid - .04, 4): depth * .4,
        round(mid - .05, 4): depth * .2,
    }
    asks = {
        round(mid + .01, 4): depth * (1. - skew),
        round(mid + .02, 4): depth * .8,
        round(mid + .03, 4): depth * .6,
        round(mid + .04, 4): depth * .4,
        round(mid + .05, 4): depth * .2,
    }
    return Book(bids, asks, float(t), float(t), True)


def market_pair():
    return {
        "a": Market("a", "event", "condition", "CS2", "map", "Map winner", "A"),
        "b": Market("b", "event", "condition", "CS2", "map", "Map winner", "B"),
    }


def observe_series(learner, markets, end=45):
    books = {}
    output = None
    for t in range(end + 1):
        p = .58 + .04 * math.sin(t / 7.)
        books["a"] = make_book(p, t, depth=100 + t, skew=.25 * math.sin(t / 3.))
        books["b"] = make_book(1. - p, t, depth=120 - min(t, 80), skew=-.2 * math.cos(t / 4.))
        result = learner.observe("condition", ["a", "b"], markets, books, float(t), 5.)
        if result is not None:
            output = result
    return output


def synthetic_snapshot(label, index):
    features = {name: 0. for name in FEATURES}
    features["market_mid"] = .72 if label else .28
    features["market_logit"] = math.log(features["market_mid"] / (1. - features["market_mid"]))
    features["a_ret_5"] = 1. if label else -1.
    features["pair_return_diff_5"] = 2. if label else -2.
    features["game_cs2"] = 1.
    market = features["market_mid"]
    p = .75 if label else .25
    return {
        "t": float(index), "market_probability": market,
        "expert_predictions": {"market": market, "arf": p, "hat": p, "gnb": p, "lgbm": .5, "tabpfn": .5},
        "raw_prediction": p, "prediction": p, "disagreement": .1,
        "features": features, "age_bucket": index % 8,
    }


class FakeTabPFNModel:
    classes_ = [0, 1]

    def fit(self, matrix, labels):
        self.fit_rows = len(matrix)
        self.fit_classes = sorted(set(int(x) for x in labels))
        return self

    def predict_proba(self, matrix):
        return [[.45, .55] for _ in matrix]


class FakeTabPFNClassifier:
    versions = []

    @classmethod
    def create_default_for_version(cls, version):
        cls.versions.append(version)
        return FakeTabPFNModel()


class FakeTabPFNVersion:
    V3 = "v3"


class HybridLearnerTests(unittest.TestCase):
    def test_feature_schema_is_large_finite_and_multiscale(self):
        learner = OnlineLearner(enabled=True, observation_seconds=0)
        output = observe_series(learner, market_pair(), 45)
        self.assertIsNotNone(output)
        self.assertGreaterEqual(len(FEATURES), 90)
        record = learner.pending["condition"]
        self.assertGreater(len(record["snapshots"]), 4)
        self.assertLessEqual(len(record["snapshots"]), 32)
        features = record["snapshots"][-1]["features"]
        self.assertEqual(set(features), set(FEATURES))
        self.assertTrue(all(math.isfinite(v) for v in features.values()))
        self.assertIn("a_vol_60", features)
        self.assertIn("a_ofi_15", features)
        self.assertIn("pair_depth_ratio", features)
        self.assertIn("a_micro_edge", features)

    def test_recent_rows_are_bounded_by_100ms_buckets(self):
        learner = OnlineLearner(enabled=True, observation_seconds=0)
        markets = market_pair()
        books = {"a": make_book(.60, 0), "b": make_book(.40, 0)}
        for index in range(1001):
            t = index / 100.
            books["a"] = make_book(.60 + .00001 * index, t, depth=100 + index % 20)
            books["b"] = make_book(.40 - .00001 * index, t, depth=120 + index % 20)
            learner.observe("condition", ["a", "b"], markets, books, t, 5.)
        rows = learner.pending["condition"]["recent_rows"]
        self.assertLessEqual(len(rows), 121)
        self.assertGreater(len(rows), 90)

    def test_order_flow_imbalance_responds_to_queue_changes(self):
        learner = OnlineLearner(enabled=True, observation_seconds=0)
        markets = market_pair()
        books = {"a": make_book(.60, 0), "b": make_book(.40, 0)}
        learner.observe("condition", ["a", "b"], markets, books, 0., 5.)
        books["a"] = make_book(.60, 1, depth=200, skew=.8)
        books["b"] = make_book(.40, 1, depth=100, skew=0.)
        result = learner.observe("condition", ["a", "b"], markets, books, 1., 5.)
        self.assertIsNotNone(result)
        features = learner.pending["condition"]["snapshots"][-1]["features"]
        self.assertNotEqual(features["a_ofi"], 0.)

    def test_market_uses_multiple_frozen_predictions_then_trains_once(self):
        learner = OnlineLearner(enabled=True, observation_seconds=0)
        output = observe_series(learner, market_pair(), 45)
        self.assertIsNotNone(output)
        record = learner.pending["condition"]
        before = [x["prediction"] for x in record["snapshots"]]
        self.assertGreater(len(before), 1)
        result = learner.resolve("condition", "a", ["a", "b"], 46.)
        self.assertEqual(result["status"], "trained")
        self.assertEqual(result["training_markets"], 1)
        self.assertEqual(result["snapshots_used"], len(before))
        self.assertEqual(learner.training_snapshots, len(before))
        self.assertNotIn("condition", learner.pending)
        self.assertEqual(learner.resolve("condition", "a", ["a", "b"], 47.)["status"], "duplicate")

    def test_ambiguous_result_does_not_train_or_discard_snapshots(self):
        learner = OnlineLearner(enabled=True, observation_seconds=0)
        observe_series(learner, market_pair(), 20)
        result = learner.resolve("condition", "unknown", ["a", "b"], 21.)
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(learner.samples, 0)
        self.assertIn("condition", learner.pending)

    def test_demo_or_replay_cannot_collect_or_train(self):
        learner = OnlineLearner(enabled=False, observation_seconds=0)
        markets = market_pair()
        books = {"a": make_book(.6, 0), "b": make_book(.4, 0)}
        self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, 0., 5.))
        self.assertEqual(learner.resolve("condition", "a", ["a", "b"], 1.)["status"], "disabled")
        self.assertEqual(learner.samples, 0)

    def test_pending_snapshots_and_metadata_survive_restart(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "learning_model_v3.json"
            first = OnlineLearner(path, enabled=True, observation_seconds=0)
            observe_series(first, market_pair(), 20)
            first._save_state(force=True)
            second = OnlineLearner(path, enabled=True, observation_seconds=0)
            self.assertIn("condition", second.pending)
            self.assertGreater(len(second.pending["condition"]["snapshots"]), 0)
            restored = second.restored_markets()
            self.assertEqual({x["asset"] for x in restored}, {"a", "b"})
            self.assertTrue(all(x["live"] is False for x in restored))

    def test_confirmed_market_history_recovers_deduplication(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "learning_model_v3.json"
            learner = OnlineLearner(path, enabled=True, observation_seconds=0)
            observe_series(learner, market_pair(), 20)
            learner.resolve("condition", "a", ["a", "b"], 21.)
            learner._save_state(force=True)
            restored = OnlineLearner(path, enabled=True, observation_seconds=0)
            self.assertIn("condition", restored._seen)
            self.assertEqual(restored.resolve("condition", "a", ["a", "b"], 22.)["status"], "duplicate")

    def test_engine_trains_only_on_confirmed_market_resolution(self):
        markets = list(market_pair().values())
        learner = OnlineLearner(enabled=True, observation_seconds=0)
        engine = Engine(markets, Config(stale=5), learner=learner)
        for t in range(22):
            p = .58 + .03 * math.sin(t / 4.)
            engine.update("a", make_book(p, t), float(t))
            engine.update("b", make_book(1. - p, t), float(t))
        self.assertEqual(learner.samples, 0)
        self.assertIn("condition", learner.pending)
        engine.resolve("condition", "a", 23.)
        self.assertEqual(learner.samples, 1)
        report = engine.report()["learning"]
        self.assertEqual(report["model"], "hybrid_foundation_streaming_v3")
        self.assertFalse(report["tabpfn"]["enabled"])
        self.assertEqual(report["tabpfn"]["status"], "disabled")
        self.assertGreater(report["feature_count"], 90)

    def test_non_live_restored_market_is_not_entry_eligible(self):
        markets = [
            Market("a", "event", "condition", "CS2", "map", "Map winner", "A", live=False, live_scope="learning_pending"),
            Market("b", "event", "condition", "CS2", "map", "Map winner", "B", live=False, live_scope="learning_pending"),
        ]
        engine = Engine(markets, Config(), learner=OnlineLearner(enabled=True))
        self.assertEqual(engine.subscribed, {"a", "b"})
        self.assertEqual(engine.entry_assets, set())

    def test_lightgbm_trains_on_chronological_event_holdout_in_background(self):
        with tempfile.TemporaryDirectory() as root:
            learner = OnlineLearner(
                Path(root) / "learning_model_v3.json", enabled=True,
                min_lgbm_markets=60, retrain_every=10,
            )
            for index in range(60):
                label = index % 2
                snapshots = [synthetic_snapshot(label, index * 3 + j) for j in range(3)]
                learner.history.append({
                    "market": f"market-{index}", "event": f"event-{index}",
                    "game": "CS2", "kind": "map", "resolved_at": float(index),
                    "label": label, "snapshots": snapshots,
                })
            learner.samples = 60
            learner._maybe_schedule_lgbm()
            self.assertIsNotNone(learner._training_thread)
            learner._training_thread.join(60)
            self.assertFalse(learner._training)
            self.assertIsNotNone(learner.lgbm, learner.lgbm_error)
            self.assertIsNotNone(learner.lgbm_metrics)
            self.assertEqual(learner.lgbm_metrics["validation_markets"], 12)
            self.assertTrue((Path(root) / "learning_lgbm_v3.txt").is_file())
            self.assertTrue(0 <= learner.lgbm.predict(
                [[0.0 for _ in FEATURES]]
            )[0] <= 1)

    def test_tabpfn3_optional_training_and_model_persistence(self):
        with tempfile.TemporaryDirectory() as root:
            tabpfn_module = types.ModuleType("tabpfn")
            tabpfn_module.TabPFNClassifier = FakeTabPFNClassifier
            constants_module = types.ModuleType("tabpfn.constants")
            constants_module.ModelVersion = FakeTabPFNVersion
            FakeTabPFNClassifier.versions = []
            with patch.dict(os.environ, {"QUANT_ENABLE_TABPFN": "1"}), patch.dict(
                sys.modules, {"tabpfn": tabpfn_module, "tabpfn.constants": constants_module}
            ):
                path = Path(root) / "learning_model_v3.json"
                learner = OnlineLearner(path, enabled=True)
                records = []
                for index in range(25):
                    label = index % 2
                    records.append({
                        "market": f"m-{index}", "event": f"event-{index}",
                        "game": "CS2", "kind": "map", "resolved_at": float(index),
                        "label": label,
                        "snapshots": [synthetic_snapshot(label, index * 2),
                                      synthetic_snapshot(label, index * 2 + 1)],
                    })
                learner._train_tabpfn(records, records[:20], records[20:], 25)
                self.assertEqual(learner.tabpfn_status, "ready")
                self.assertIsNotNone(learner.tabpfn_model)
                self.assertTrue((Path(root) / "learning_tabpfn_v3.pkl").is_file())
                self.assertEqual(FakeTabPFNClassifier.versions, ["v3", "v3"])
                restored = OnlineLearner(path, enabled=True)
                self.assertEqual(restored.tabpfn_status, "loaded")
                self.assertIsNotNone(restored.tabpfn_model)

    def test_report_exposes_adaptive_ensemble_and_drift(self):
        report = OnlineLearner(enabled=True).report()
        self.assertEqual(report["model"], "hybrid_foundation_streaming_v3")
        self.assertIn("lightgbm", report)
        self.assertIn("drift", report)
        self.assertFalse(report["tabpfn"]["enabled"])
        self.assertEqual(report["tabpfn"]["status"], "disabled")
        self.assertEqual(report["decision_policy"], "shadow_only_no_orders")

    def test_tabpfn_inference_is_throttled_per_market(self):
        class FakeTabPFN:
            classes_ = [0, 1]
            def __init__(self):
                self.calls = 0
            def predict_proba(self, matrix):
                self.calls += 1
                return [[.2, .8]]

        learner = OnlineLearner(enabled=True)
        fake = FakeTabPFN()
        learner.tabpfn_model = fake
        record = {}
        features = {name: 0. for name in FEATURES}
        first = learner._predict_experts(features, .6, 10., record)
        second = learner._predict_experts(features, .6, 12., record)
        third = learner._predict_experts(features, .6, 16., record)
        self.assertEqual(first["tabpfn"], .8)
        self.assertEqual(second["tabpfn"], .8)
        self.assertEqual(third["tabpfn"], .8)
        self.assertEqual(fake.calls, 2)

    def test_river_models_persist_and_reload(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "learning_model_v3.json"
            learner = OnlineLearner(path, enabled=True)
            for index in range(5):
                market = f"river-market-{index}"
                label = index % 2
                learner.pending[market] = {
                    "market": market, "asset_a": "a", "asset_b": "b",
                    "event": f"event-{index}", "game": "CS2", "kind": "map",
                    "market_a_meta": {"asset": "a"}, "market_b_meta": {"asset": "b"},
                    "first_seen": float(index), "last_sample_at": float(index),
                    "bucket_counts": {}, "recent_rows": [],
                    "snapshots": [synthetic_snapshot(label, index)],
                }
                result = learner.resolve(market, "a" if label else "b", ["a", "b"], index + 1.)
                self.assertEqual(result["status"], "trained")
            river_path = Path(root) / "learning_river_v3.pkl"
            self.assertTrue(river_path.is_file())
            restored = OnlineLearner(path, enabled=True)
            self.assertEqual(restored.samples, 5)
            self.assertEqual(len(restored._seen), 5)
            self.assertIsNotNone(restored.arf)
            self.assertIsNotNone(restored.hat)

    def test_tabpfn_market_training_rows_are_balanced_early_and_late(self):
        records = []
        for index in range(5):
            label = index % 2
            records.append({
                "market": f"m-{index}", "event": f"e-{index}", "game": "CS2",
                "kind": "map", "resolved_at": float(index), "label": label,
                "snapshots": [synthetic_snapshot(label, index * 2),
                              synthetic_snapshot(label, index * 2 + 1)],
            })
        matrix, labels = OnlineLearner._flatten_market_rows(records)
        self.assertEqual(matrix.shape, (10, len(FEATURES)))
        self.assertEqual(labels.tolist(), [0, 0, 1, 1, 0, 0, 1, 1, 0, 0])


if __name__ == "__main__":
    unittest.main()
