"""Online, prequential logistic learner for binary esports markets.

One causal snapshot per market is stored before resolution. Labels are accepted
only from confirmed live market_resolved messages. Demo/replay must stay disabled.
This model is shadow-only: it does not place or size orders.
"""
from collections import defaultdict, deque
from dataclasses import asdict
from pathlib import Path
import json, math, os, time

FEATURES = (
    "momentum_5", "momentum_15", "volatility_15",
    "imbalance_a", "imbalance_b", "depth_imbalance",
    "spread_pressure", "complement_error", "is_map",
)
SCHEMA_VERSION = 1


def _clip(value, low, high):
    return max(low, min(high, float(value)))


def _logit(value):
    p = _clip(value, .01, .99)
    return math.log(p / (1. - p))


def _sigmoid(value):
    z = _clip(value, -30., 30.)
    return 1. / (1. + math.exp(-z))


class OnlineLearner:
    """Small online logistic model with market-price logit as its baseline."""

    def __init__(self, path=None, *, enabled=True, min_samples=50,
                 observation_seconds=15., learning_rate=.025, l2=.01):
        if type(min_samples) is not int or min_samples < 1:
            raise ValueError("min_samples must be a positive integer")
        if not math.isfinite(observation_seconds) or observation_seconds < 5:
            raise ValueError("observation_seconds must be >= 5")
        if not math.isfinite(learning_rate) or not 0 < learning_rate <= .2:
            raise ValueError("learning_rate must be in (0, .2]")
        if not math.isfinite(l2) or not 0 <= l2 <= 1:
            raise ValueError("l2 must be in [0, 1]")
        self.path = Path(path) if path is not None else None
        self.enabled = bool(enabled)
        self.min_samples = min_samples
        self.observation_seconds = float(observation_seconds)
        self.learning_rate = float(learning_rate)
        self.l2 = float(l2)
        self.weights = {name: 0. for name in FEATURES}
        self.bias = 0.
        self.samples = 0
        self.correct = 0
        self.model_brier_sum = 0.
        self.market_brier_sum = 0.
        self.model_logloss_sum = 0.
        self.market_logloss_sum = 0.
        self.unobserved_resolutions = 0
        self.duplicate_resolutions = 0
        self.pending = {}
        self.seen_markets = []
        self._seen = set()
        self.first_seen = {}
        self.history = defaultdict(deque)
        self.last_update = None
        self.load_error = None
        self.dropped_pending = 0
        if self.path and self.path.is_file():
            self._load()

    @property
    def ready(self):
        return self.samples >= self.min_samples

    def _load(self):
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if state.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Unsupported learning model schema")
            weights = state.get("weights")
            if not isinstance(weights, dict) or set(weights) != set(FEATURES):
                raise ValueError("Learning model feature schema mismatch")
            loaded = {k: float(weights[k]) for k in FEATURES}
            bias = float(state.get("bias", 0.))
            if not all(math.isfinite(v) and abs(v) <= 3 for v in loaded.values()):
                raise ValueError("Invalid learning weights")
            if not math.isfinite(bias) or abs(bias) > 3:
                raise ValueError("Invalid learning bias")
            self.weights, self.bias = loaded, bias
            for name in ("samples", "correct", "unobserved_resolutions",
                         "duplicate_resolutions", "dropped_pending"):
                value = state.get(name, 0)
                if type(value) is not int or value < 0:
                    raise ValueError("Invalid learning counter: " + name)
                setattr(self, name, value)
            for name in ("model_brier_sum", "market_brier_sum",
                         "model_logloss_sum", "market_logloss_sum"):
                value = float(state.get(name, 0.))
                if not math.isfinite(value) or value < 0:
                    raise ValueError("Invalid learning metric: " + name)
                setattr(self, name, value)
            seen = state.get("seen_markets", [])
            if not isinstance(seen, list) or any(not isinstance(x, str) for x in seen):
                raise ValueError("Invalid seen market list")
            self.seen_markets = seen[-10000:]
            self._seen = set(self.seen_markets)
            pending = state.get("pending_samples", [])
            if not isinstance(pending, list):
                raise ValueError("Invalid pending sample list")
            for sample in pending[-2000:]:
                self._validate_sample(sample)
                self.pending[sample["market"]] = sample
            self.last_update = state.get("last_update")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.load_error = str(exc)
            self.weights = {name: 0. for name in FEATURES}
            self.bias = 0.
            self.samples = self.correct = 0
            self.model_brier_sum = self.market_brier_sum = 0.
            self.model_logloss_sum = self.market_logloss_sum = 0.
            self.pending = {}
            self.seen_markets = []
            self._seen = set()

    @staticmethod
    def _validate_sample(sample):
        if not isinstance(sample, dict) or not isinstance(sample.get("market"), str):
            raise ValueError("Malformed learning sample")
        if not isinstance(sample.get("features"), dict) or set(sample["features"]) != set(FEATURES):
            raise ValueError("Learning sample feature schema mismatch")
        if not all(math.isfinite(float(v)) for v in sample["features"].values()):
            raise ValueError("Non-finite learning feature")
        for key in ("base_mid", "prediction", "observed_at"):
            if not math.isfinite(float(sample[key])):
                raise ValueError("Non-finite learning sample: " + key)
        if not 0 < float(sample["base_mid"]) < 1 or not 0 < float(sample["prediction"]) < 1:
            raise ValueError("Learning sample probability outside (0,1)")

    def _save(self):
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "schema_version": SCHEMA_VERSION,
            "model": "online_logistic_residual_v1",
            "feature_names": list(FEATURES),
            "weights": self.weights,
            "bias": self.bias,
            "samples": self.samples,
            "correct": self.correct,
            "model_brier_sum": self.model_brier_sum,
            "market_brier_sum": self.market_brier_sum,
            "model_logloss_sum": self.model_logloss_sum,
            "market_logloss_sum": self.market_logloss_sum,
            "unobserved_resolutions": self.unobserved_resolutions,
            "duplicate_resolutions": self.duplicate_resolutions,
            "dropped_pending": self.dropped_pending,
            "seen_markets": self.seen_markets[-10000:],
            "pending_samples": list(self.pending.values())[-2000:],
            "last_update": self.last_update,
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def predict(self, base_mid, features):
        z = _logit(base_mid) + self.bias
        for name in FEATURES:
            z += self.weights[name] * float(features[name])
        return _sigmoid(z)

    def _make_features(self, rows, t, kind):
        current = rows[-1]

        def at_or_before(seconds):
            target = t - seconds
            for row in reversed(rows):
                if row["t"] <= target:
                    return row
            return rows[0]

        old5, old15 = at_or_before(5.), at_or_before(15.)
        window_start = max(rows[0]["t"], t - 15.)
        changes = [b["mid_a"] - a["mid_a"] for a, b in zip(rows, rows[1:])
                   if b["t"] >= window_start]
        window_span = max(1e-9, t - window_start)
        # Realized movement is normalized by elapsed time, not message count.
        volatility = math.sqrt(sum(x * x for x in changes) * 15. / window_span)
        total_depth = current["depth_a"] + current["depth_b"]
        depth_imbalance = ((current["depth_a"] - current["depth_b"]) / total_depth
                           if total_depth > 0 else 0.)
        return {
            "momentum_5": _clip((current["mid_a"] - old5["mid_a"]) * 5. /
                                 max(1e-9, t - old5["t"]) * 20., -2., 2.),
            "momentum_15": _clip((current["mid_a"] - old15["mid_a"]) * 15. /
                                  max(1e-9, t - old15["t"]) * 10., -2., 2.),
            "volatility_15": _clip(volatility * 20., 0., 2.),
            "imbalance_a": _clip(current["imb_a"], -1., 1.),
            "imbalance_b": _clip(current["imb_b"], -1., 1.),
            "depth_imbalance": _clip(depth_imbalance, -1., 1.),
            "spread_pressure": _clip((current["spread_a"] + current["spread_b"]) * 10., 0., 2.),
            "complement_error": _clip(abs(current["mid_a"] + current["mid_b"] - 1.) * 10., 0., 1.),
            "is_map": 1. if kind == "map" else 0.,
        }

    def observe(self, market, assets, markets, books, t, stale):
        """Capture exactly one causal snapshot per binary market, before its result."""
        if not self.enabled or market in self.pending or market in self._seen or len(assets) != 2:
            return None
        asset_a, asset_b = assets
        book_a, book_b = books.get(asset_a), books.get(asset_b)
        if (not book_a or not book_b or not book_a.fresh(t, stale) or
                not book_b.fresh(t, stale) or abs(book_a.t - book_b.t) > stale):
            return None
        mid_a, mid_b = book_a.mid(), book_b.mid()
        if mid_a is None or mid_b is None:
            return None
        spread_a = min(book_a.asks) - max(book_a.bids)
        spread_b = min(book_b.asks) - max(book_b.bids)
        bid_a, ask_a = book_a.depth("sell"), book_a.depth("buy")
        bid_b, ask_b = book_b.depth("sell"), book_b.depth("buy")
        row = {
            "t": float(t), "mid_a": mid_a, "mid_b": mid_b,
            "spread_a": spread_a, "spread_b": spread_b,
            "imb_a": (bid_a - ask_a) / (bid_a + ask_a) if bid_a + ask_a else 0.,
            "imb_b": (bid_b - ask_b) / (bid_b + ask_b) if bid_b + ask_b else 0.,
            "depth_a": bid_a + ask_a, "depth_b": bid_b + ask_b,
        }
        rows = self.history[market]
        if rows and t - rows[-1]["t"] > stale:
            # A long interval without paired observations is not continuous evidence.
            rows.clear()
            self.first_seen[market] = float(t)
        first = self.first_seen.setdefault(market, float(t))
        if rows and t < rows[-1]["t"]:
            return None
        if rows and t == rows[-1]["t"]:
            rows[-1] = row
        else:
            rows.append(row)
        while rows and rows[0]["t"] < t - 30.:
            rows.popleft()
        if t - first < self.observation_seconds or not rows or t - rows[0]["t"] < self.observation_seconds * .8:
            return None
        meta = markets[asset_a]
        features = self._make_features(list(rows), t, meta.kind)
        sample = {
            "market": str(market), "event": meta.event, "game": meta.game,
            "kind": meta.kind, "asset_a": asset_a, "asset_b": asset_b,
            "base_mid": float(mid_a), "features": features,
            "observed_at": float(t),
            "market_a_meta": asdict(markets[asset_a]),
            "market_b_meta": asdict(markets[asset_b]),
            # Freeze prediction now. Later model updates must not rewrite this forecast.
            "prediction": self.predict(mid_a, features),
        }
        self._validate_sample(sample)
        self.pending[market] = sample
        self.first_seen.pop(market, None)
        self.history.pop(market, None)
        while len(self.pending) > 2000:
            oldest = min(self.pending, key=lambda k: self.pending[k]["observed_at"])
            self.pending.pop(oldest, None)
            self.dropped_pending += 1
        self._save()
        return {
            "market": market, "event": meta.event, "game": meta.game, "kind": meta.kind,
            "asset_a": asset_a, "observed_at": float(t),
            "market_probability": round(mid_a, 6),
            "model_probability": round(sample["prediction"], 6),
            "features": dict(features),
            "ready": self.ready, "training_samples": self.samples,
        }

    def restored_markets(self):
        """Metadata needed to keep pending result labels subscribed after restart."""
        restored = {}
        for sample in self.pending.values():
            for key in ("market_a_meta", "market_b_meta"):
                meta = sample.get(key)
                if isinstance(meta, dict) and isinstance(meta.get("asset"), str):
                    row = dict(meta)
                    row["live"] = False
                    row["live_scope"] = "learning_pending"
                    restored[row["asset"]] = row
        return [restored[key] for key in sorted(restored)]

    def forget_market(self, market):
        """Discard only an unlabelled observation path; keep captured samples."""
        self.first_seen.pop(market, None)
        self.history.pop(market, None)

    def gap(self):
        """Do not combine price paths across a disconnected feed interval."""
        self.first_seen.clear()
        self.history.clear()

    def resolve(self, market, winner, assets, t):
        if not self.enabled:
            return {"status": "disabled"}
        if market in self._seen:
            self.duplicate_resolutions += 1
            self._save()
            return {"status": "duplicate", "market": market, "training_samples": self.samples}
        sample = self.pending.pop(market, None)
        if sample is None:
            self.unobserved_resolutions += 1
            self._save()
            return {"status": "no_pre_result_sample", "market": market,
                    "training_samples": self.samples}
        if winner not in (sample["asset_a"], sample["asset_b"]) or winner not in assets:
            self.pending[market] = sample
            return {"status": "ambiguous", "market": market, "training_samples": self.samples}
        label = 1. if winner == sample["asset_a"] else 0.
        prediction = _clip(sample["prediction"], .001, .999)
        baseline = _clip(sample["base_mid"], .001, .999)
        self.model_brier_sum += (prediction - label) ** 2
        self.market_brier_sum += (baseline - label) ** 2
        self.model_logloss_sum += -(label * math.log(prediction) + (1. - label) * math.log(1. - prediction))
        self.market_logloss_sum += -(label * math.log(baseline) + (1. - label) * math.log(1. - baseline))
        self.correct += int((prediction >= .5) == bool(label))
        error = prediction - label
        self.bias = _clip(self.bias - self.learning_rate * error, -3., 3.)
        for name in FEATURES:
            gradient = error * sample["features"][name] + self.l2 * self.weights[name]
            self.weights[name] = _clip(self.weights[name] - self.learning_rate * gradient, -3., 3.)
        self.samples += 1
        self.seen_markets.append(str(market))
        self._seen.add(str(market))
        if len(self.seen_markets) > 10000:
            self.seen_markets = self.seen_markets[-10000:]
            self._seen = set(self.seen_markets)
        self.last_update = float(t)
        self._save()
        return {
            "status": "trained", "market": market, "winner": winner,
            "label": int(label), "prediction_before_update": round(prediction, 6),
            "market_probability": round(baseline, 6),
            "model_brier": round(self.model_brier_sum / self.samples, 6),
            "market_brier": round(self.market_brier_sum / self.samples, 6),
            "training_samples": self.samples, "ready": self.ready,
        }

    def report(self):
        n = self.samples
        model_brier = self.model_brier_sum / n if n else None
        market_brier = self.market_brier_sum / n if n else None
        return {
            "enabled": self.enabled,
            "mode": "shadow_only" if self.enabled else "disabled_for_demo_or_replay",
            "status": "shadow_evaluation" if self.ready else "warming_up" if self.enabled else "disabled",
            "model": "online_logistic_residual_v1",
            "schema_version": SCHEMA_VERSION,
            "feature_names": list(FEATURES),
            "training_samples": n,
            "min_samples": self.min_samples,
            "ready": self.ready,
            "pending_samples": len(self.pending),
            "unobserved_resolutions": self.unobserved_resolutions,
            "duplicate_resolutions": self.duplicate_resolutions,
            "dropped_pending": self.dropped_pending,
            "accuracy": round(self.correct / n, 6) if n else None,
            "model_brier": round(model_brier, 6) if n else None,
            "market_brier": round(market_brier, 6) if n else None,
            "brier_improvement_vs_market": round(market_brier - model_brier, 6) if n else None,
            "model_log_loss": round(self.model_logloss_sum / n, 6) if n else None,
            "market_log_loss": round(self.market_logloss_sum / n, 6) if n else None,
            "weights": {k: round(v, 6) for k, v in self.weights.items()},
            "bias": round(self.bias, 6),
            "last_update": self.last_update,
            "load_error": self.load_error,
            "decision_policy": "shadow_only_no_orders",
            "label_source": "confirmed_live_market_resolution",
            "observation_seconds": self.observation_seconds,
        }
