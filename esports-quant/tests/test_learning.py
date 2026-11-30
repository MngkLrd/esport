import json
import tempfile
import unittest
from pathlib import Path

from esports_quant.core import Book, Config, Engine, Market
from esports_quant.learning import FEATURES, OnlineLearner


def make_book(mid, t, depth=100):
    return Book({mid - .005: depth}, {mid + .005: depth}, float(t), float(t), True)


def sample(market, features=None, prediction=.5, base_mid=.5):
    return {
        "market": market, "event": "event", "game": "CS2", "kind": "map",
        "asset_a": "a", "asset_b": "b", "base_mid": base_mid,
        "features": features or {name: 0. for name in FEATURES},
        "observed_at": 20., "prediction": prediction,
    }


class OnlineLearnerTests(unittest.TestCase):
    def test_waits_for_causal_paired_observation_window(self):
        learner = OnlineLearner(enabled=True, observation_seconds=10, min_samples=1)
        markets = {
            "a": Market("a", "event", "condition", "CS2", "map", "Map winner", "A"),
            "b": Market("b", "event", "condition", "CS2", "map", "Map winner", "B"),
        }
        books = {}
        for t, mid in ((0, .60), (5, .62)):
            books["a"] = make_book(mid, t)
            books["b"] = make_book(1 - mid, t)
            self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, t, 5))
        books["a"] = make_book(.65, 10)
        books["b"] = make_book(.35, 10)
        observed = learner.observe("condition", ["a", "b"], markets, books, 10, 5)
        self.assertIsNotNone(observed)
        self.assertAlmostEqual(observed["market_probability"], .65)
        self.assertEqual(observed["training_samples"], 0)
        self.assertEqual(len(learner.pending), 1)
        self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, 10, 5))

    def test_long_unobserved_interval_restarts_the_window(self):
        learner = OnlineLearner(enabled=True, observation_seconds=10)
        markets = {
            "a": Market("a", "event", "condition", "CS2", "map", "Map winner", "A"),
            "b": Market("b", "event", "condition", "CS2", "map", "Map winner", "B"),
        }
        books = {"a": make_book(.60, 0), "b": make_book(.40, 0)}
        learner.observe("condition", ["a", "b"], markets, books, 0, 5)
        books = {"a": make_book(.62, 20), "b": make_book(.38, 20)}
        self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, 20, 5))
        books = {"a": make_book(.64, 25), "b": make_book(.36, 25)}
        self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, 25, 5))
        books = {"a": make_book(.66, 30), "b": make_book(.34, 30)}
        self.assertIsNotNone(learner.observe("condition", ["a", "b"], markets, books, 30, 5))

    def test_gap_resets_uncommitted_price_path(self):
        learner = OnlineLearner(enabled=True, observation_seconds=10)
        markets = {
            "a": Market("a", "event", "condition", "CS2", "map", "Map winner", "A"),
            "b": Market("b", "event", "condition", "CS2", "map", "Map winner", "B"),
        }
        books = {"a": make_book(.60, 0), "b": make_book(.40, 0)}
        self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, 0, 5))
        learner.gap()
        books = {"a": make_book(.62, 10), "b": make_book(.38, 10)}
        self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, 10, 5))
        books = {"a": make_book(.63, 15), "b": make_book(.37, 15)}
        self.assertIsNone(learner.observe("condition", ["a", "b"], markets, books, 15, 5))
        books = {"a": make_book(.64, 20), "b": make_book(.36, 20)}
        self.assertIsNotNone(learner.observe("condition", ["a", "b"], markets, books, 20, 5))

    def test_update_learns_residual_from_confirmed_outcome(self):
        learner = OnlineLearner(enabled=True, min_samples=2, learning_rate=.05, l2=0)
        features = {name: 0. for name in FEATURES}
        features["momentum_5"] = 1.
        for i in range(12):
            market = f"market-{i}"
            learner.pending[market] = sample(market, features, learner.predict(.5, features), .5)
            result = learner.resolve(market, "a", ["a", "b"], i + 1)
            self.assertEqual(result["status"], "trained")
        self.assertEqual(learner.samples, 12)
        self.assertGreater(learner.weights["momentum_5"], 0)
        self.assertGreater(learner.predict(.5, features), .5)
        self.assertTrue(learner.ready)

    def test_prequential_prediction_is_frozen_before_later_model_updates(self):
        learner = OnlineLearner(enabled=True, min_samples=1)
        learner.pending["market"] = sample("market", prediction=.5, base_mid=.7)
        learner.bias = 2.
        result = learner.resolve("market", "a", ["a", "b"], 30)
        self.assertEqual(result["prediction_before_update"], .5)
        self.assertAlmostEqual(learner.model_brier_sum, .25)
        self.assertAlmostEqual(learner.market_brier_sum, .09)

    def test_ambiguous_and_unobserved_results_do_not_train(self):
        learner = OnlineLearner(enabled=True)
        self.assertEqual(learner.resolve("missing", "a", ["a", "b"], 1)["status"], "no_pre_result_sample")
        learner.pending["market"] = sample("market")
        self.assertEqual(learner.resolve("market", "other", ["a", "b"], 2)["status"], "ambiguous")
        self.assertEqual(learner.samples, 0)
        self.assertIn("market", learner.pending)

    def test_state_persists_weights_pending_and_deduplication(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "learning_model.json"
            first = OnlineLearner(path, enabled=True, min_samples=1)
            first.pending["market"] = sample("market", prediction=.6, base_mid=.6)
            first.resolve("market", "a", ["a", "b"], 5)
            second = OnlineLearner(path, enabled=True, min_samples=1)
            self.assertEqual(second.samples, 1)
            self.assertIn("market", second._seen)
            result = second.resolve("market", "a", ["a", "b"], 6)
            self.assertEqual(result["status"], "duplicate")
            self.assertEqual(second.samples, 1)
            self.assertTrue(json.loads(path.read_text())["weights"])

    def test_non_live_restored_market_is_not_entry_eligible(self):
        markets = [
            Market("a", "event", "condition", "CS2", "map", "Map winner", "A", live=False, live_scope="learning_pending"),
            Market("b", "event", "condition", "CS2", "map", "Map winner", "B", live=False, live_scope="learning_pending"),
        ]
        engine = Engine(markets, Config(), learner=OnlineLearner(enabled=True))
        self.assertEqual(engine.subscribed, {"a", "b"})
        self.assertEqual(engine.entry_assets, set())

    def test_pending_learning_market_is_pinned_in_catalog(self):
        markets = [
            Market("a", "event", "condition", "CS2", "map", "Map winner", "A"),
            Market("b", "event", "condition", "CS2", "map", "Map winner", "B"),
        ]
        learner = OnlineLearner(enabled=True)
        learner.pending["condition"] = sample("condition")
        engine = Engine(markets, Config(), learner=learner)
        plan = engine.catalog_plan([], 2, 1)
        self.assertEqual({m["asset"] for m in plan["markets"]}, {"a", "b"})
        self.assertEqual(plan["eligible"], [])

    def test_pending_market_metadata_restores_as_non_live(self):
        learner = OnlineLearner(enabled=True, observation_seconds=10)
        markets = {
            "a": Market("a", "event", "condition", "CS2", "map", "Map winner", "A"),
            "b": Market("b", "event", "condition", "CS2", "map", "Map winner", "B"),
        }
        books = {"a": make_book(.60, 0), "b": make_book(.40, 0)}
        learner.observe("condition", ["a", "b"], markets, books, 0, 5)
        books = {"a": make_book(.62, 5), "b": make_book(.38, 5)}
        learner.observe("condition", ["a", "b"], markets, books, 5, 5)
        books = {"a": make_book(.64, 10), "b": make_book(.36, 10)}
        learner.observe("condition", ["a", "b"], markets, books, 10, 5)
        restored = learner.restored_markets()
        self.assertEqual({x["asset"] for x in restored}, {"a", "b"})
        self.assertTrue(all(x["live"] is False and x["live_scope"] == "learning_pending" for x in restored))

    def test_demo_or_replay_mode_cannot_train(self):
        learner = OnlineLearner(enabled=False)
        learner.pending["market"] = sample("market")
        self.assertEqual(learner.resolve("market", "a", ["a", "b"], 1)["status"], "disabled")
        self.assertEqual(learner.samples, 0)

    def test_engine_trains_only_after_confirmed_resolution(self):
        markets = [
            Market("a", "event", "condition", "CS2", "map", "Map winner", "A"),
            Market("b", "event", "condition", "CS2", "map", "Map winner", "B"),
        ]
        learner = OnlineLearner(enabled=True, observation_seconds=10, min_samples=1)
        engine = Engine(markets, Config(stale=5), learner=learner)
        for t, mid in ((0, .60), (5, .62), (10, .65)):
            engine.update("a", make_book(mid, t), t)
            engine.update("b", make_book(1 - mid, t), t)
        self.assertEqual(learner.samples, 0)
        self.assertIn("condition", learner.pending)
        engine.resolve("condition", "a", 11)
        self.assertEqual(learner.samples, 1)
        self.assertEqual(engine.report()["learning"]["training_samples"], 1)
        self.assertEqual(engine.report()["learning"]["mode"], "shadow_only")


if __name__ == "__main__":
    unittest.main()
