"""Hybrid streaming learner for binary esports prediction markets.

The model is deliberately separated from execution. It consumes synchronized
binary CLOB books, stores causal multi-horizon snapshots, learns only from
confirmed live resolutions, and never submits orders.

Experts:
- River Adaptive Random Forest with per-tree drift adaptation
- River Hoeffding Adaptive Tree
- River Gaussian Naive Bayes
- LightGBM gradient-boosted trees, retrained asynchronously on a chronological
  rolling history
- Market probability as a live benchmark/expert

The meta-ensemble adapts expert weights from prequential log loss. A beta
calibrator learns probability calibration separately. Each resolved market has
unit training weight regardless of how long it remained open.
"""
from collections import deque
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import math
import os
import pickle
import random
import threading
import time

import lightgbm as lgb
import numpy as np
import river
from river import drift, forest, naive_bayes, tree

SCHEMA_VERSION = 3
MODEL_NAME = "hybrid_foundation_streaming_v3"
EXPERTS = ("market", "arf", "hat", "gnb", "lgbm", "tabpfn")
BUCKET_LIMIT = 4
AGE_BUCKETS = (10., 30., 60., 120., 300., 600., 1800., math.inf)
MAX_PENDING_MARKETS = 500
MAX_HISTORY_MARKETS = 2000
MIN_LGBM_MARKETS = 200
LGBM_RETRAIN_EVERY = 50
HISTORY_COMPACT_BYTES = 64 * 1024 * 1024


def _clip(value, low, high):
    return max(low, min(high, float(value)))


def _logit(value):
    p = _clip(value, .0001, .9999)
    return math.log(p / (1. - p))


def _sigmoid(value):
    z = _clip(value, -35., 35.)
    return 1. / (1. + math.exp(-z))


def _logloss(probability, label):
    p = _clip(probability, .0001, .9999)
    return -(label * math.log(p) + (1. - label) * math.log(1. - p))


def _finite_features(features):
    return all(math.isfinite(float(value)) for value in features.values())


def _depth(levels, count):
    return sum(quantity for _, quantity in levels[:count])


def _side_features(book):
    bids = sorted(book.bids.items(), reverse=True)
    asks = sorted(book.asks.items())
    if not bids or not asks:
        return None
    bid, bid_qty = bids[0]
    ask, ask_qty = asks[0]
    if not 0 < bid < ask < 1:
        return None
    mid = (bid + ask) / 2.
    spread = ask - bid
    micro = ((ask * bid_qty + bid * ask_qty) / (bid_qty + ask_qty)
             if bid_qty + ask_qty else mid)

    result = {
        "mid": mid, "logit": _logit(mid), "bid": bid, "ask": ask,
        "bid_qty": bid_qty, "ask_qty": ask_qty, "spread": spread,
        "micro_edge": micro - mid,
        "bid_count": float(len(bids)), "ask_count": float(len(asks)),
    }
    for n in (1, 3, 5, 10):
        bd, ad = _depth(bids, n), _depth(asks, n)
        total = bd + ad
        result[f"depth_bid_{n}"] = bd
        result[f"depth_ask_{n}"] = ad
        result[f"depth_total_{n}"] = total
        result[f"depth_imb_{n}"] = (bd - ad) / total if total else 0.
        result[f"depth_log_{n}"] = math.log1p(total)

    def slope(levels, best):
        total = sum(q for _, q in levels[:5])
        if total <= 0:
            return 0.
        return sum(abs(p - best) * q for p, q in levels[:5]) / total / max(spread, .0001)

    result["bid_slope"] = _clip(slope(bids, bid), 0., 20.)
    result["ask_slope"] = _clip(slope(asks, ask), 0., 20.)
    result["queue_imb"] = (bid_qty - ask_qty) / (bid_qty + ask_qty) if bid_qty + ask_qty else 0.
    return result


def _ofi(previous, current, side):
    if previous is None:
        return 0.
    old_bid, new_bid = previous[f"{side}_bid"], current[f"{side}_bid"]
    old_bq, new_bq = previous[f"{side}_bid_qty"], current[f"{side}_bid_qty"]
    old_ask, new_ask = previous[f"{side}_ask"], current[f"{side}_ask"]
    old_aq, new_aq = previous[f"{side}_ask_qty"], current[f"{side}_ask_qty"]
    if new_bid > old_bid:
        bid_flow = new_bq
    elif new_bid == old_bid:
        bid_flow = new_bq - old_bq
    else:
        bid_flow = -old_bq
    if new_ask < old_ask:
        ask_flow = new_aq
    elif new_ask == old_ask:
        ask_flow = new_aq - old_aq
    else:
        ask_flow = -old_aq
    scale = max(1., current[f"{side}_depth_total_5"])
    return _clip((bid_flow - ask_flow) / scale, -10., 10.)


FEATURES = tuple(
    ["market_mid", "market_logit", "complement_error", "pair_logit_sum",
     "pair_mid_product", "pair_depth_ratio", "pair_spread_sum",
     "pair_imbalance_diff", "pair_micro_edge_diff", "pair_ofi_diff",
     "pair_return_diff_5", "pair_return_diff_15", "pair_volatility_ratio",
     "pair_sync_gap", "observation_age_log", "observation_age_bucket"]
    + [f"{side}_{name}" for side in ("a", "b") for name in (
        "mid", "logit", "spread", "spread_relative", "micro_edge",
        "depth_imb_1", "depth_imb_3", "depth_imb_5", "depth_imb_10",
        "depth_log_1", "depth_log_3", "depth_log_5", "depth_log_10",
        "bid_slope", "ask_slope", "queue_imb", "bid_count", "ask_count",
        "ofi", "ofi_5", "ofi_15", "bid_depth", "ask_depth",
        "ret_1", "ret_5", "ret_15", "ret_30", "ret_60", "ret_120",
        "logit_ret_1", "logit_ret_5", "logit_ret_15", "logit_ret_30",
        "logit_ret_60", "logit_ret_120", "vol_5", "vol_15", "vol_30",
        "vol_60", "trend_efficiency", "directional_ratio", "acceleration_5",
        "drawdown_60", "range_position_60", "rsi_14"
    )]
    + [f"game_{game}" for game in ("cs2", "lol", "dota2", "valorant",
                                    "football", "basketball", "tennis", "hockey")]
    + ["kind_map", "kind_match"]
)


class BetaCalibrator:
    """Online beta calibration; identity transform until enough resolved markets."""

    def __init__(self):
        self.w1 = 1.
        self.w2 = 1.
        self.bias = 0.
        self.samples = 0.

    def predict(self, probability):
        p = _clip(probability, .0001, .9999)
        z = self.bias + self.w1 * math.log(p) - self.w2 * math.log1p(-p)
        return _sigmoid(z) if self.samples >= 50 else p

    def learn_one(self, probability, label, weight=1.):
        p = _clip(probability, .0001, .9999)
        x1, x2 = math.log(p), -math.log1p(-p)
        prediction = _sigmoid(self.bias + self.w1 * x1 + self.w2 * x2)
        error = (prediction - float(label)) * weight
        rate = .01
        self.bias = _clip(self.bias - rate * error, -2., 2.)
        self.w1 = _clip(self.w1 - rate * (error * x1 + .02 * (self.w1 - 1.)), .25, 2.5)
        self.w2 = _clip(self.w2 - rate * (error * x2 + .02 * (self.w2 - 1.)), .25, 2.5)
        self.samples += weight

    def state(self):
        return {"w1": self.w1, "w2": self.w2, "bias": self.bias, "samples": self.samples}

    def load(self, state):
        for key in ("w1", "w2", "bias", "samples"):
            value = float(state[key])
            if not math.isfinite(value):
                raise ValueError("Invalid beta calibration state")
            setattr(self, key, value)


class OnlineLearner:
    """Multi-expert, multi-snapshot online learner with background LightGBM."""

    def __init__(self, path=None, *, enabled=True, min_samples=100,
                 observation_seconds=2., max_pending=MAX_PENDING_MARKETS,
                 history_markets=MAX_HISTORY_MARKETS, min_lgbm_markets=MIN_LGBM_MARKETS,
                 retrain_every=LGBM_RETRAIN_EVERY):
        if type(min_samples) is not int or min_samples < 1:
            raise ValueError("min_samples must be a positive integer")
        if not math.isfinite(observation_seconds) or observation_seconds < 0:
            raise ValueError("observation_seconds must be non-negative")
        self.path = Path(path) if path is not None else None
        self.enabled = bool(enabled)
        self.min_samples = min_samples
        self.observation_seconds = float(observation_seconds)
        self.max_pending = int(max_pending)
        self.history_markets = int(history_markets)
        self.min_lgbm_markets = int(min_lgbm_markets)
        self.retrain_every = int(retrain_every)

        self.state_path = self.path
        self.river_path = self.path.with_name("learning_river_v3.pkl") if self.path else None
        self.lgbm_path = self.path.with_name("learning_lgbm_v3.txt") if self.path else None
        self.history_path = self.path.with_name("learning_history_v3.jsonl") if self.path else None
        self.tabpfn_path = self.path.with_name("learning_tabpfn_v3.pkl") if self.path else None

        self.arf = forest.ARFClassifier(
            n_models=12, max_features="sqrt", max_depth=12, max_size=32,
            leaf_prediction="nba", seed=42,
        )
        self.hat = tree.HoeffdingAdaptiveTreeClassifier(
            grace_period=100, max_depth=12, max_size=32,
            leaf_prediction="nba", seed=43,
        )
        self.gnb = naive_bayes.GaussianNB()
        self.loss_detector = drift.ADWIN(delta=.002)

        self.pending = {}
        self.history = deque(maxlen=self.history_markets)
        self.seen_markets = []
        self._seen = set()
        self.samples = 0
        self.training_snapshots = 0
        self.correct = 0
        self.model_brier_sum = 0.
        self.market_brier_sum = 0.
        self.model_logloss_sum = 0.
        self.market_logloss_sum = 0.
        self.expert_loss_ewma = {name: None for name in EXPERTS}
        self.expert_weights = {
            "market": .50, "arf": .20, "hat": .15, "gnb": .10,
            "lgbm": .05, "tabpfn": 0.,
        }
        self.calibrator = BetaCalibrator()
        self.lgbm = None
        self.lgbm_metrics = None
        self.lgbm_error = None
        self.tabpfn_enabled = os.environ.get("QUANT_ENABLE_TABPFN", "0") == "1"
        self.tabpfn_model = None
        self.tabpfn_status = "waiting_for_training" if self.tabpfn_enabled else "disabled"
        self.tabpfn_metrics = None
        self.tabpfn_error = None
        self.tabpfn_inference_interval = 5.
        self.last_trained_markets = 0
        self.drift_events = 0
        self.drift_cooldown = 0
        self.unobserved_resolutions = 0
        self.duplicate_resolutions = 0
        self.dropped_pending = 0
        self.last_update = None
        self.load_error = None
        self._model_lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._history_lock = threading.RLock()
        self._train_lock = threading.Lock()
        self._training = False
        self._training_thread = None
        self._last_save = 0.
        self._markets_since_river_save = 0

        self._load_state()
        self._load_history()
        self._load_river()
        self._load_lgbm()
        self._load_tabpfn()

    @property
    def ready(self):
        return self.samples >= self.min_samples and self.lgbm is not None

    @property
    def status(self):
        if not self.enabled:
            return "disabled"
        if self.ready:
            return "hybrid_ready"
        if self.samples:
            return "adaptive_streaming"
        return "warming_up"

    def _load_state(self):
        if not self.state_path or not self.state_path.is_file():
            return
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            if state.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Unsupported hybrid learner schema")
            for name in ("samples", "training_snapshots", "correct",
                         "unobserved_resolutions", "duplicate_resolutions", "dropped_pending",
                         "drift_events", "last_trained_markets"):
                value = state.get(name, 0)
                if type(value) is not int or value < 0:
                    raise ValueError("Invalid learner counter: " + name)
                setattr(self, name, value)
            for name in ("model_brier_sum", "market_brier_sum",
                         "model_logloss_sum", "market_logloss_sum"):
                value = float(state.get(name, 0.))
                if not math.isfinite(value) or value < 0:
                    raise ValueError("Invalid learner metric: " + name)
                setattr(self, name, value)
            losses = state.get("expert_loss_ewma", {})
            for name in EXPERTS:
                value = losses.get(name)
                self.expert_loss_ewma[name] = None if value is None else float(value)
            weights = state.get("expert_weights", {})
            for name in EXPERTS:
                value = float(weights.get(name, self.expert_weights[name]))
                if not math.isfinite(value) or value < 0:
                    raise ValueError("Invalid expert weight")
                self.expert_weights[name] = value
            total = sum(self.expert_weights.values())
            if total > 0:
                self.expert_weights = {k: v / total for k, v in self.expert_weights.items()}
            self.calibrator.load(state.get("calibrator", self.calibrator.state()))
            seen = state.get("seen_markets", [])
            if not isinstance(seen, list) or any(not isinstance(x, str) for x in seen):
                raise ValueError("Invalid seen market list")
            self.seen_markets = seen[-10000:]
            self._seen = set(self.seen_markets)
            pending = state.get("pending_markets", [])
            if not isinstance(pending, list):
                raise ValueError("Invalid pending markets")
            for record in pending[-self.max_pending:]:
                self._validate_pending(record)
                self.pending[record["market"]] = record
            self.last_update = state.get("last_update")
            self.drift_cooldown = max(0, int(state.get("drift_cooldown", 0)))
            self.lgbm_metrics = state.get("lgbm_metrics")
            self.tabpfn_metrics = state.get("tabpfn_metrics")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.load_error = str(exc)
            self.pending = {}
            self.seen_markets = []
            self._seen = set()

    def _load_history(self):
        if not self.history_path or not self.history_path.is_file():
            return
        try:
            with self.history_path.open("r", encoding="utf-8") as handle:
                for line in deque(handle, maxlen=self.history_markets):
                    record = json.loads(line)
                    self._validate_history_record(record)
                    self.history.append(record)
            for record in self.history:
                if record["market"] not in self._seen:
                    self._seen.add(record["market"])
                    self.seen_markets.append(record["market"])
            self.seen_markets = self.seen_markets[-10000:]
            if not self.samples:
                self.samples = len(self.history)
                self.training_snapshots = sum(len(x["snapshots"]) for x in self.history)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.load_error = self.load_error or ("history: " + str(exc))
            self.history.clear()

    def _load_river(self):
        if not self.river_path or not self.river_path.is_file():
            return
        try:
            with self.river_path.open("rb") as handle:
                payload = pickle.load(handle)
            if payload.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("River model schema mismatch")
            self.arf = payload["arf"]
            self.hat = payload["hat"]
            self.gnb = payload["gnb"]
            self.loss_detector = payload["loss_detector"]
        except (OSError, ValueError, TypeError, KeyError, pickle.PickleError, EOFError) as exc:
            self.load_error = self.load_error or ("River model: " + str(exc))

    def _load_lgbm(self):
        if not self.lgbm_path or not self.lgbm_path.is_file():
            return
        try:
            self.lgbm = lgb.Booster(model_file=str(self.lgbm_path))
        except (OSError, ValueError, lgb.basic.LightGBMError) as exc:
            self.load_error = self.load_error or ("LightGBM model: " + str(exc))
            self.lgbm = None

    def _load_tabpfn(self):
        if not self.tabpfn_enabled:
            self.tabpfn_status = "disabled"
            return
        try:
            import tabpfn  # noqa: F401
        except ImportError:
            self.tabpfn_status = "dependency_missing"
            self.tabpfn_error = "Install requirements-foundation.txt and a compatible PyTorch build"
            return
        if not self.tabpfn_path or not self.tabpfn_path.is_file():
            self.tabpfn_status = "waiting_for_training"
            return
        try:
            with self.tabpfn_path.open("rb") as handle:
                payload = pickle.load(handle)
            if payload.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("TabPFN model schema mismatch")
            self.tabpfn_model = payload["model"]
            self.tabpfn_metrics = payload.get("metrics")
            self.tabpfn_status = "loaded"
        except Exception as exc:
            self.tabpfn_error = f"{type(exc).__name__}: {exc}"
            self.tabpfn_status = "load_error"

    @staticmethod
    def _validate_snapshot(snapshot):
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("features"), dict):
            raise ValueError("Malformed learning snapshot")
        if set(snapshot["features"]) != set(FEATURES) or not _finite_features(snapshot["features"]):
            raise ValueError("Learning feature schema mismatch")
        for key in ("t", "market_probability", "prediction", "raw_prediction", "disagreement"):
            value = float(snapshot[key])
            if not math.isfinite(value):
                raise ValueError("Invalid learning snapshot: " + key)
        if not 0 < float(snapshot["market_probability"]) < 1:
            raise ValueError("Invalid market probability")
        if not 0 < float(snapshot["prediction"]) < 1:
            raise ValueError("Invalid model probability")
        predictions = snapshot.get("expert_predictions")
        if not isinstance(predictions, dict) or set(predictions) != set(EXPERTS):
            raise ValueError("Invalid expert predictions")
        if not all(0 < float(v) < 1 for v in predictions.values()):
            raise ValueError("Invalid expert probability")

    @classmethod
    def _validate_pending(cls, record):
        if not isinstance(record, dict) or not isinstance(record.get("market"), str):
            raise ValueError("Malformed pending market")
        if not isinstance(record.get("snapshots"), list):
            raise ValueError("Malformed pending snapshots")
        if len(record["snapshots"]) > len(AGE_BUCKETS) * BUCKET_LIMIT:
            raise ValueError("Too many pending snapshots")
        for snapshot in record["snapshots"]:
            cls._validate_snapshot(snapshot)
        for key in ("asset_a", "asset_b", "first_seen"):
            if key not in record:
                raise ValueError("Missing pending market field: " + key)

    @classmethod
    def _validate_history_record(cls, record):
        if not isinstance(record, dict) or not isinstance(record.get("market"), str):
            raise ValueError("Malformed training history record")
        if record.get("label") not in (0, 1):
            raise ValueError("Invalid training label")
        if not isinstance(record.get("snapshots"), list) or not record["snapshots"]:
            raise ValueError("Empty training history record")
        for snapshot in record["snapshots"]:
            cls._validate_snapshot(snapshot)

    def _save_state(self, force=False):
        if not self.state_path:
            return
        with self._state_lock:
            self._save_state_locked(force)

    def _save_state_locked(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_save < 10.:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "schema_version": SCHEMA_VERSION,
            "model": MODEL_NAME,
            "river_version": getattr(river, "__version__", "unknown"),
            "lightgbm_version": lgb.__version__,
            "samples": self.samples,
            "training_snapshots": self.training_snapshots,
            "correct": self.correct,
            "model_brier_sum": self.model_brier_sum,
            "market_brier_sum": self.market_brier_sum,
            "model_logloss_sum": self.model_logloss_sum,
            "market_logloss_sum": self.market_logloss_sum,
            "expert_loss_ewma": self.expert_loss_ewma,
            "expert_weights": self.expert_weights,
            "calibrator": self.calibrator.state(),
            "unobserved_resolutions": self.unobserved_resolutions,
            "duplicate_resolutions": self.duplicate_resolutions,
            "dropped_pending": self.dropped_pending,
            "drift_events": self.drift_events,
            "drift_cooldown": self.drift_cooldown,
            "last_trained_markets": self.last_trained_markets,
            "lgbm_metrics": self.lgbm_metrics,
            "tabpfn_metrics": self.tabpfn_metrics,
            "last_update": self.last_update,
            "seen_markets": self.seen_markets[-10000:],
            "pending_markets": list(self.pending.values())[-self.max_pending:],
        }
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.state_path)
        self._last_save = now

    def _save_river(self, force=False):
        if not self.river_path:
            return
        if not force and self._markets_since_river_save < 5:
            return
        self.river_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.river_path.with_suffix(self.river_path.suffix + ".tmp")
        payload = {
            "schema_version": SCHEMA_VERSION,
            "arf": self.arf, "hat": self.hat, "gnb": self.gnb,
            "loss_detector": self.loss_detector,
        }
        with tmp.open("wb") as handle:
            pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.river_path)
        self._markets_since_river_save = 0

    def _append_history(self, record):
        with self._history_lock:
            self.history.append(record)
            if not self.history_path:
                return
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            with self.history_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            try:
                if self.history_path.stat().st_size > HISTORY_COMPACT_BYTES:
                    tmp = self.history_path.with_suffix(".tmp")
                    with tmp.open("w", encoding="utf-8") as handle:
                        for item in self.history:
                            handle.write(json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(tmp, self.history_path)
            except OSError:
                pass

    @staticmethod
    def _age_bucket(age):
        for index, edge in enumerate(AGE_BUCKETS):
            if age < edge:
                return index
        return len(AGE_BUCKETS) - 1

    @staticmethod
    def _sample_interval(age):
        if age < 30.:
            return 1.
        if age < 120.:
            return 2.
        if age < 600.:
            return 5.
        if age < 1800.:
            return 15.
        return 30.

    @staticmethod
    def _make_row(asset_a, asset_b, book_a, book_b, t, previous):
        a, b = _side_features(book_a), _side_features(book_b)
        if a is None or b is None:
            return None
        row = {"t": float(t)}
        row.update({f"a_{k}": v for k, v in a.items()})
        row.update({f"b_{k}": v for k, v in b.items()})
        row["ofi_a"] = _ofi(previous, row, "a")
        row["ofi_b"] = _ofi(previous, row, "b")
        return row

    @staticmethod
    def _features(rows, t, market_age, game, kind):
        current = rows[-1]

        def at_or_before(seconds):
            target = t - seconds
            for row in reversed(rows):
                if row["t"] <= target:
                    return row
            return rows[0]

        result = {}
        mid_a, mid_b = current["a_mid"], current["b_mid"]
        logit_a, logit_b = current["a_logit"], current["b_logit"]
        depth_a = current["a_depth_total_5"]
        depth_b = current["b_depth_total_5"]
        result.update({
            "market_mid": mid_a,
            "market_logit": logit_a,
            "complement_error": abs(mid_a + mid_b - 1.),
            "pair_logit_sum": logit_a + logit_b,
            "pair_mid_product": mid_a * mid_b,
            "pair_depth_ratio": math.log((depth_a + 1.) / (depth_b + 1.)),
            "pair_spread_sum": current["a_spread"] + current["b_spread"],
            "pair_imbalance_diff": current["a_depth_imb_5"] - current["b_depth_imb_5"],
            "pair_micro_edge_diff": current["a_micro_edge"] - current["b_micro_edge"],
            "pair_ofi_diff": current["ofi_a"] - current["ofi_b"],
            "pair_sync_gap": abs(current["a_t"] - current["b_t"]) if "a_t" in current else 0.,
            "observation_age_log": math.log1p(max(0., market_age)),
            "observation_age_bucket": float(self_bucket := OnlineLearner._age_bucket(market_age)),
        })

        for side in ("a", "b"):
            mid = current[f"{side}_mid"]
            logit = current[f"{side}_logit"]
            for name in ("mid", "logit", "spread", "micro_edge", "depth_imb_1",
                         "depth_imb_3", "depth_imb_5", "depth_imb_10",
                         "depth_log_1", "depth_log_3", "depth_log_5", "depth_log_10",
                         "bid_slope", "ask_slope", "queue_imb", "bid_count", "ask_count"):
                result[f"{side}_{name}"] = current[f"{side}_{name}"]
            result[f"{side}_spread_relative"] = current[f"{side}_spread"] / max(mid, .0001)
            result[f"{side}_ofi"] = current[f"ofi_{side}"]
            result[f"{side}_bid_depth"] = current[f"{side}_depth_bid_5"]
            result[f"{side}_ask_depth"] = current[f"{side}_depth_ask_5"]

            for horizon in (1, 5, 15, 30, 60, 120):
                old = at_or_before(float(horizon))
                old_mid, old_logit = old[f"{side}_mid"], old[f"{side}_logit"]
                result[f"{side}_ret_{horizon}"] = _clip((mid - old_mid) * 100., -50., 50.)
                result[f"{side}_logit_ret_{horizon}"] = _clip(logit - old_logit, -8., 8.)
                changes = []
                for left, right in zip(rows, rows[1:]):
                    if right["t"] < t - horizon:
                        continue
                    dt = max(.001, right["t"] - left["t"])
                    delta = right[f"{side}_logit"] - left[f"{side}_logit"]
                    changes.append(delta / math.sqrt(dt))
                result[f"{side}_vol_{horizon}"] = _clip(
                    math.sqrt(sum(x * x for x in changes)), 0., 20.
                )

            window = [row for row in rows if row["t"] >= t - 60.]
            prices = [row[f"{side}_mid"] for row in window]
            deltas = [prices[i] - prices[i - 1] for i in range(1, len(prices))]
            variation = sum(abs(x) for x in deltas)
            result[f"{side}_trend_efficiency"] = (
                abs(prices[-1] - prices[0]) / variation if variation else 0.
            )
            positive = sum(max(0., x) for x in deltas)
            negative = sum(max(0., -x) for x in deltas)
            result[f"{side}_directional_ratio"] = (
                (positive - negative) / (positive + negative) if positive + negative else 0.
            )
            result[f"{side}_acceleration_5"] = _clip(
                result[f"{side}_ret_5"] - result[f"{side}_ret_15"] / 3., -20., 20.
            )
            high, low = max(prices), min(prices)
            result[f"{side}_drawdown_60"] = _clip((high - mid) * 100., 0., 100.)
            result[f"{side}_range_position_60"] = (
                (mid - low) / (high - low) if high > low else .5
            )
            gains = sum(max(0., x) for x in deltas[-14:])
            losses = sum(max(0., -x) for x in deltas[-14:])
            result[f"{side}_rsi_14"] = (
                gains / (gains + losses) if gains + losses else .5
            )
            for horizon in (5, 15):
                result[f"{side}_ofi_{horizon}"] = sum(
                    row[f"ofi_{side}"] for row in rows if row["t"] >= t - horizon
                )

        result["pair_return_diff_5"] = result["a_ret_5"] - result["b_ret_5"]
        result["pair_return_diff_15"] = result["a_ret_15"] - result["b_ret_15"]
        result["pair_volatility_ratio"] = (
            result["a_vol_15"] / max(.001, result["b_vol_15"])
        )
        game_key = str(game).lower().replace(" ", "").replace("-", "")
        for game_name in ("cs2", "lol", "dota2", "valorant", "football",
                          "basketball", "tennis", "hockey"):
            result[f"game_{game_name}"] = 1. if game_key == game_name else 0.
        result["kind_map"] = 1. if kind == "map" else 0.
        result["kind_match"] = 1. if kind == "match" else 0.

        # Keep a fixed, finite numeric schema even for sparse/quiet books.
        return {
            name: _clip(result.get(name, 0.), -100., 100.)
            for name in FEATURES
        }

    def _model_probability(self, model, features):
        try:
            distribution = model.predict_proba_one(features) or {}
            value = distribution.get(True, distribution.get(1, .5))
            return _clip(value, .0001, .9999)
        except (ValueError, ArithmeticError, OverflowError):
            return .5

    def _predict_experts(self, features, market_probability, t=None, record=None):
        with self._model_lock:
            predictions = {
                "market": _clip(market_probability, .0001, .9999),
                "arf": self._model_probability(self.arf, features),
                "hat": self._model_probability(self.hat, features),
                "gnb": self._model_probability(self.gnb, features),
                "lgbm": .5, "tabpfn": .5,
            }
            model = self.lgbm
            foundation = self.tabpfn_model
        vector = np.asarray([[features[name] for name in FEATURES]], dtype=np.float64)
        if model is not None:
            try:
                predictions["lgbm"] = _clip(float(model.predict(vector)[0]), .0001, .9999)
            except (ValueError, TypeError, lgb.basic.LightGBMError):
                predictions["lgbm"] = .5
        if foundation is not None and record is not None:
            cache = record.get("tabpfn_cache")
            if cache and t is not None and t - float(cache["t"]) < self.tabpfn_inference_interval:
                predictions["tabpfn"] = _clip(cache["p"], .0001, .9999)
            else:
                try:
                    probabilities = np.asarray(foundation.predict_proba(vector), dtype=np.float64)
                    classes = list(foundation.classes_)
                    positive_index = classes.index(1)
                    value = _clip(float(probabilities[0, positive_index]), .0001, .9999)
                    predictions["tabpfn"] = value
                    if t is not None:
                        record["tabpfn_cache"] = {"t": float(t), "p": value}
                    self.tabpfn_status = "ready"
                except Exception as exc:
                    self.tabpfn_error = f"{type(exc).__name__}: {exc}"
                    self.tabpfn_status = "inference_error"
        return predictions

    def _combine(self, predictions):
        weights = dict(self.expert_weights)
        if self.lgbm is None:
            weights["lgbm"] = 0.
        if self.tabpfn_model is None:
            weights["tabpfn"] = 0.
        total = sum(weights.values())
        if total <= 0:
            return predictions["market"], 0.
        weights = {k: v / total for k, v in weights.items()}
        probability = sum(predictions[k] * weights[k] for k in EXPERTS)
        active = [predictions[k] for k in EXPERTS if weights[k] > .01]
        disagreement = math.sqrt(
            sum((p - probability) ** 2 for p in active) / max(1, len(active))
        )
        return _clip(probability, .0001, .9999), disagreement

    def _snapshot(self, market, t, age, features, market_probability, record):
        predictions = self._predict_experts(features, market_probability, t, record)
        raw, disagreement = self._combine(predictions)
        calibrated = self.calibrator.predict(raw)
        return {
            "t": float(t),
            "market_probability": float(market_probability),
            "expert_predictions": predictions,
            "raw_prediction": raw,
            "prediction": calibrated,
            "disagreement": disagreement,
            "features": features,
        }

    def observe(self, market, assets, markets, books, t, stale):
        """Observe paired CLOB books and retain stratified, frozen pre-result forecasts."""
        if not self.enabled or market in self._seen or len(assets) != 2:
            return None
        asset_a, asset_b = assets
        book_a, book_b = books.get(asset_a), books.get(asset_b)
        if (not book_a or not book_b or not book_a.fresh(t, stale) or
                not book_b.fresh(t, stale) or abs(book_a.t - book_b.t) > stale):
            return None
        if book_a.mid() is None or book_b.mid() is None:
            return None

        record = self.pending.get(market)
        if record is None:
            record = {
                "market": str(market), "asset_a": asset_a, "asset_b": asset_b,
                "market_a_meta": asdict(markets[asset_a]),
                "market_b_meta": asdict(markets[asset_b]),
                "event": markets[asset_a].event, "game": markets[asset_a].game,
                "kind": markets[asset_a].kind, "first_seen": float(t),
                "last_sample_at": None, "bucket_counts": {},
                "snapshots": [], "recent_rows": [],
            }
            self.pending[market] = record
        if record["asset_a"] != asset_a or record["asset_b"] != asset_b:
            return None

        rows = record["recent_rows"]
        if rows and t - rows[-1]["t"] > stale:
            rows.clear()
            record["first_seen"] = float(t)
            record["last_sample_at"] = None
        previous = rows[-1] if rows else None
        row = self._make_row(asset_a, asset_b, book_a, book_b, t, previous)
        if row is None:
            return None
        row["a_t"], row["b_t"] = float(book_a.t), float(book_b.t)
        if rows and t < rows[-1]["t"]:
            return None
        if rows and math.floor(t * 10.) == math.floor(rows[-1]["t"] * 10.):
            # Aggregate book-flow deltas into 100 ms event-time buckets.
            row["ofi_a"] += rows[-1]["ofi_a"]
            row["ofi_b"] += rows[-1]["ofi_b"]
            rows[-1] = row
        else:
            rows.append(row)
        while rows and rows[0]["t"] < t - 120.:
            rows.pop(0)
        while len(rows) > 1201:
            rows.pop(0)

        age = max(0., t - record["first_seen"])
        if age < self.observation_seconds or len(rows) < 2:
            return None
        last = record["last_sample_at"]
        if last is not None and t - last < self._sample_interval(age):
            return None

        features = self._features(rows, t, age, record["game"], record["kind"])
        if not _finite_features(features):
            return None
        snapshot = self._snapshot(market, t, age, features, book_a.mid(), record)
        bucket = self._age_bucket(age)
        key = str(bucket)
        count = int(record["bucket_counts"].get(key, 0)) + 1
        record["bucket_counts"][key] = count
        bucket_samples = [s for s in record["snapshots"] if s["age_bucket"] == bucket]
        candidate = {**snapshot, "age_bucket": bucket}
        if len(bucket_samples) < BUCKET_LIMIT:
            record["snapshots"].append(candidate)
        else:
            seed = int(hashlib.blake2b(
                f"{market}:{bucket}:{count}".encode("utf-8"), digest_size=8
            ).hexdigest(), 16)
            slot = random.Random(seed).randrange(count)
            if slot < BUCKET_LIMIT:
                index = next(
                    i for i, saved in enumerate(record["snapshots"])
                    if saved["age_bucket"] == bucket
                )
                matching = [i for i, saved in enumerate(record["snapshots"])
                            if saved["age_bucket"] == bucket]
                record["snapshots"][matching[slot]] = candidate
        record["last_sample_at"] = float(t)
        if len(self.pending) > self.max_pending:
            candidates = [k for k in self.pending if k != market]
            if candidates:
                oldest = min(candidates, key=lambda k: self.pending[k]["first_seen"])
                self.pending.pop(oldest, None)
                self.dropped_pending += 1
        self._save_state()
        return {
            "market": market, "event": record["event"], "game": record["game"],
            "kind": record["kind"], "asset_a": asset_a, "observed_at": float(t),
            "market_probability": round(book_a.mid(), 6),
            "model_probability": round(snapshot["prediction"], 6),
            "ensemble_disagreement": round(snapshot["disagreement"], 6),
            "snapshot_count": len(record["snapshots"]),
            "ready": self.ready, "training_markets": self.samples,
            "model_status": self.status,
        }

    def restored_markets(self):
        """Metadata needed to keep unresolved sampled markets subscribed after restart."""
        restored = {}
        for record in self.pending.values():
            if not record["snapshots"]:
                continue
            for key in ("market_a_meta", "market_b_meta"):
                meta = record.get(key)
                if isinstance(meta, dict) and isinstance(meta.get("asset"), str):
                    row = dict(meta)
                    row["live"] = False
                    row["live_scope"] = "learning_pending"
                    restored[row["asset"]] = row
        return [restored[key] for key in sorted(restored)]

    def forget_market(self, market):
        """Drop only markets without a captured forecast; retain unresolved labels."""
        record = self.pending.get(market)
        if record is not None and not record["snapshots"]:
            self.pending.pop(market, None)

    def gap(self):
        """Do not calculate returns across a disconnected feed interval."""
        for record in self.pending.values():
            record["recent_rows"] = []
            record["last_sample_at"] = None
        self._save_state()

    def _update_expert_weights(self, expert_losses):
        alpha = .20 if self.drift_cooldown > 0 else .06
        for name, loss in expert_losses.items():
            previous = self.expert_loss_ewma[name]
            self.expert_loss_ewma[name] = loss if previous is None else (
                (1. - alpha) * previous + alpha * loss
            )
        priors = {
            "market": .50, "arf": .20, "hat": .15, "gnb": .10,
            "lgbm": .20 if self.lgbm is not None else 0.,
            "tabpfn": .20 if self.tabpfn_model is not None else 0.,
        }
        if self.samples < 20:
            return
        available = [name for name in EXPERTS if priors[name] > 0]
        best = min(
            self.expert_loss_ewma[name] if self.expert_loss_ewma[name] is not None else .693
            for name in available
        )
        scores = {
            name: math.log(priors[name]) - 2.5 * (
                (self.expert_loss_ewma[name] if self.expert_loss_ewma[name] is not None else .693) - best
            )
            for name in available
        }
        maximum = max(scores.values())
        weights = {name: math.exp(scores[name] - maximum) for name in available}
        total = sum(weights.values())
        self.expert_weights = {name: weights.get(name, 0.) / total for name in EXPERTS}
        if self.expert_weights["market"] < .20:
            self.expert_weights["market"] = .20
            norm = sum(self.expert_weights.values())
            self.expert_weights = {k: v / norm for k, v in self.expert_weights.items()}

    def _train_river(self, snapshots, label):
        weight = 1. / max(1, len(snapshots))
        with self._model_lock:
            for snapshot in snapshots:
                features = snapshot["features"]
                target = bool(label)
                self.arf.learn_one(features, target, w=weight)
                self.hat.learn_one(features, target, w=weight)
            # GaussianNB in River has no sample-weight argument. Train it on
            # one market-level aggregate so a long market still has unit weight.
            mean_features = {
                name: sum(s["features"][name] for s in snapshots) / len(snapshots)
                for name in FEATURES
            }
            self.gnb.learn_one(mean_features, bool(label))

    def resolve(self, market, winner, assets, t):
        if not self.enabled:
            return {"status": "disabled"}
        if market in self._seen:
            self.duplicate_resolutions += 1
            self._save_state(force=True)
            return {"status": "duplicate", "market": market, "training_markets": self.samples}
        record = self.pending.pop(market, None)
        if record is None or not record["snapshots"]:
            self.unobserved_resolutions += 1
            self._save_state(force=True)
            return {"status": "no_pre_result_samples", "market": market,
                    "training_markets": self.samples}
        if winner not in (record["asset_a"], record["asset_b"]) or winner not in assets:
            self.pending[market] = record
            return {"status": "ambiguous", "market": market, "training_markets": self.samples}

        snapshots = sorted(record["snapshots"], key=lambda item: item["t"])
        label = 1 if winner == record["asset_a"] else 0
        weight = 1. / len(snapshots)
        model_brier = market_brier = model_loss = market_loss = 0.
        expert_losses = {name: 0. for name in EXPERTS}
        predictions = []
        for snapshot in snapshots:
            prediction = _clip(snapshot["prediction"], .0001, .9999)
            baseline = _clip(snapshot["market_probability"], .0001, .9999)
            predictions.append(prediction)
            model_brier += (prediction - label) ** 2 * weight
            market_brier += (baseline - label) ** 2 * weight
            model_loss += _logloss(prediction, label) * weight
            market_loss += _logloss(baseline, label) * weight
            for name, probability in snapshot["expert_predictions"].items():
                expert_losses[name] += _logloss(probability, label) * weight
            self.calibrator.learn_one(snapshot["raw_prediction"], label, weight)

        market_prediction = sum(predictions) / len(predictions)
        self.correct += int((market_prediction >= .5) == bool(label))
        self.model_brier_sum += model_brier
        self.market_brier_sum += market_brier
        self.model_logloss_sum += model_loss
        self.market_logloss_sum += market_loss
        self._update_expert_weights(expert_losses)
        self._train_river(snapshots, label)

        self.samples += 1
        self.training_snapshots += len(snapshots)
        self.seen_markets.append(str(market))
        self._seen.add(str(market))
        if len(self.seen_markets) > 10000:
            self.seen_markets = self.seen_markets[-10000:]
            self._seen = set(self.seen_markets)
        self.last_update = float(t)
        self._markets_since_river_save += 1
        self.loss_detector.update(model_loss)
        if self.loss_detector.drift_detected:
            self.drift_events += 1
            self.drift_cooldown = 20
        elif self.drift_cooldown > 0:
            self.drift_cooldown -= 1

        history_record = {
            "market": str(market), "event": record["event"], "game": record["game"],
            "kind": record["kind"], "resolved_at": float(t), "label": label,
            "snapshots": [{
                "features": snapshot["features"],
                "market_probability": snapshot["market_probability"],
                "prediction": snapshot["prediction"],
                "raw_prediction": snapshot["raw_prediction"],
                "disagreement": snapshot["disagreement"],
                "expert_predictions": snapshot["expert_predictions"],
                "t": snapshot["t"],
            } for snapshot in snapshots],
        }
        self._validate_history_record(history_record)
        self._append_history(history_record)
        self._save_river()
        self._save_state(force=True)
        self._maybe_schedule_lgbm()

        return {
            "status": "trained", "market": market, "winner": winner, "label": label,
            "prediction_before_update": round(market_prediction, 6),
            "market_probability_mean": round(sum(s["market_probability"] for s in snapshots) / len(snapshots), 6),
            "model_brier": round(model_brier, 6), "market_brier": round(market_brier, 6),
            "model_log_loss": round(model_loss, 6), "market_log_loss": round(market_loss, 6),
            "expert_weights": {k: round(v, 4) for k, v in self.expert_weights.items()},
            "snapshots_used": len(snapshots), "training_markets": self.samples,
            "training_snapshots": self.training_snapshots, "ready": self.ready,
            "model_status": self.status,
        }

    @staticmethod
    def _flatten_market_rows(records):
        matrix, labels = [], []
        for record in records:
            snapshots = sorted(record["snapshots"], key=lambda item: item["t"])
            # Equal two-view representation per market: early and late state.
            # TabPFN releases currently do not support sample weighting.
            for snapshot in (snapshots[0], snapshots[-1]):
                matrix.append([float(snapshot["features"][name]) for name in FEATURES])
                labels.append(int(record["label"]))
        return np.asarray(matrix, dtype=np.float64), np.asarray(labels, dtype=np.int32)

    def _train_tabpfn(self, records, train_records, valid_records, sample_count_at_start):
        if not self.tabpfn_enabled:
            return
        try:
            from tabpfn import TabPFNClassifier
            from tabpfn.constants import ModelVersion
            x_train, y_train = self._flatten_market_rows(train_records)
            x_valid, y_valid = self._flatten_market_rows(valid_records)
            if len(x_train) < 40 or len(x_valid) < 10 or len(set(y_train.tolist())) < 2:
                self.tabpfn_status = "insufficient_history"
                return
            probe = TabPFNClassifier.create_default_for_version(ModelVersion.V3)
            probe.fit(x_train, y_train)
            classes = list(probe.classes_)
            positive_index = classes.index(1)
            predicted = np.asarray(probe.predict_proba(x_valid), dtype=np.float64)[:, positive_index]
            model_brier = float(np.mean((predicted - y_valid) ** 2))
            market_prices = []
            market_labels = []
            for record in valid_records:
                snapshots = sorted(record["snapshots"], key=lambda item: item["t"])
                for snapshot in (snapshots[0], snapshots[-1]):
                    market_prices.append(snapshot["market_probability"])
                    market_labels.append(record["label"])
            market_brier = float(np.mean(
                (np.asarray(market_prices) - np.asarray(market_labels)) ** 2
            ))
            x_all, y_all = self._flatten_market_rows(records)
            final_model = TabPFNClassifier.create_default_for_version(ModelVersion.V3)
            final_model.fit(x_all, y_all)
            if self.tabpfn_path:
                tmp = self.tabpfn_path.with_suffix(self.tabpfn_path.suffix + ".tmp")
                with tmp.open("wb") as handle:
                    pickle.dump({"schema_version": SCHEMA_VERSION, "model": final_model},
                                handle, protocol=pickle.HIGHEST_PROTOCOL)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, self.tabpfn_path)
            with self._model_lock:
                self.tabpfn_model = final_model
            self.tabpfn_metrics = {
                "validation_markets": len(valid_records),
                "training_markets": len(train_records),
                "total_markets": len(records),
                "validation_brier": model_brier,
                "market_brier": market_brier,
                "brier_improvement_vs_market": market_brier - model_brier,
                "beats_market_brier": model_brier < market_brier,
                "model_version": "TabPFN-3",
            }
            self.tabpfn_error = None
            self.tabpfn_status = "ready"
            self._save_state(force=True)
        except Exception as exc:
            self.tabpfn_error = f"{type(exc).__name__}: {exc}"
            self.tabpfn_status = "error"

    def _flatten(self, records):
        matrix, labels, weights, markets = [], [], [], []
        for record in records:
            snapshots = record["snapshots"]
            if not snapshots:
                continue
            per_snapshot = 1. / len(snapshots)
            for snapshot in snapshots:
                matrix.append([float(snapshot["features"][name]) for name in FEATURES])
                labels.append(int(record["label"]))
                weights.append(per_snapshot)
                markets.append(record["market"])
        return (
            np.asarray(matrix, dtype=np.float64),
            np.asarray(labels, dtype=np.int32),
            np.asarray(weights, dtype=np.float64),
            markets,
        )

    def _maybe_schedule_lgbm(self):
        if self.samples < self.min_lgbm_markets:
            return
        if self.samples - self.last_trained_markets < self.retrain_every:
            return
        if not self._train_lock.acquire(blocking=False):
            return
        self._training = True
        self._training_thread = threading.Thread(
            target=self._train_lgbm_worker, name="quant-lightgbm-trainer", daemon=True
        )
        self._training_thread.start()

    def _train_lgbm_worker(self):
        try:
            sample_count_at_start = self.samples
            with self._history_lock:
                records = list(self.history)
            if len(records) < self.min_lgbm_markets:
                return
            # Keep all markets from the same event in one chronological fold.
            event_groups = {}
            for record in records:
                event_groups.setdefault(record["event"], []).append(record)
            ordered_events = sorted(
                event_groups,
                key=lambda event: max(x["resolved_at"] for x in event_groups[event]),
            )
            if len(ordered_events) < 2:
                return
            split = max(1, min(len(ordered_events) - 1, int(len(ordered_events) * .8)))
            train_events, valid_events = set(ordered_events[:split]), set(ordered_events[split:])
            train_records = [x for x in records if x["event"] in train_events]
            valid_records = [x for x in records if x["event"] in valid_events]
            x_train, y_train, w_train, _ = self._flatten(train_records)
            x_valid, y_valid, w_valid, _ = self._flatten(valid_records)
            if (len(x_train) < 100 or len(x_valid) < 20 or
                    len(set(y_train.tolist())) < 2 or len(set(y_valid.tolist())) < 2):
                return

            params = {
                "objective": "binary", "metric": "binary_logloss",
                "learning_rate": .025, "num_leaves": 15, "max_depth": 7,
                "min_data_in_leaf": 30, "feature_fraction": .85,
                "bagging_fraction": .85, "bagging_freq": 1,
                "lambda_l1": .25, "lambda_l2": 2.0, "max_bin": 127,
                "verbosity": -1, "num_threads": 2, "seed": 42,
                "feature_fraction_seed": 42, "bagging_seed": 42,
                "data_random_seed": 42, "deterministic": True,
                "force_col_wise": True,
            }
            training = lgb.Dataset(
                x_train, label=y_train, weight=w_train, feature_name=list(FEATURES)
            )
            validation = lgb.Dataset(
                x_valid, label=y_valid, weight=w_valid,
                reference=training, feature_name=list(FEATURES)
            )
            probe = lgb.train(
                params, training, num_boost_round=400,
                valid_sets=[validation], valid_names=["chronological_holdout"],
                callbacks=[lgb.early_stopping(35, verbose=False), lgb.log_evaluation(0)],
            )
            rounds = probe.best_iteration or probe.current_iteration()
            predicted = probe.predict(x_valid, num_iteration=rounds)
            model_brier = float(np.average((predicted - y_valid) ** 2, weights=w_valid))
            market_prices = []
            market_labels = []
            market_weights = []
            for record in valid_records:
                n = len(record["snapshots"])
                for snapshot in record["snapshots"]:
                    market_prices.append(snapshot["market_probability"])
                    market_labels.append(record["label"])
                    market_weights.append(1. / n)
            market_prices = np.asarray(market_prices, dtype=np.float64)
            market_labels = np.asarray(market_labels, dtype=np.float64)
            market_weights = np.asarray(market_weights, dtype=np.float64)
            market_brier = float(np.average((market_prices - market_labels) ** 2, weights=market_weights))
            model_log = float(np.average(
                [_logloss(p, int(y)) for p, y in zip(predicted, y_valid)],
                weights=w_valid,
            ))
            market_log = float(np.average(
                [_logloss(p, int(y)) for p, y in zip(market_prices, market_labels)],
                weights=market_weights,
            ))

            x_all, y_all, w_all, _ = self._flatten(records)
            full_data = lgb.Dataset(
                x_all, label=y_all, weight=w_all, feature_name=list(FEATURES)
            )
            final_model = lgb.train(params, full_data, num_boost_round=rounds)
            if self.lgbm_path:
                tmp = self.lgbm_path.with_suffix(self.lgbm_path.suffix + ".tmp")
                final_model.save_model(str(tmp))
                os.replace(tmp, self.lgbm_path)
            with self._model_lock:
                self.lgbm = final_model
            self.lgbm_metrics = {
                "validation_markets": len(valid_records),
                "training_markets": len(train_records),
                "total_markets": len(records),
                "boosting_rounds": rounds,
                "validation_brier": model_brier,
                "market_brier": market_brier,
                "brier_improvement_vs_market": market_brier - model_brier,
                "validation_log_loss": model_log,
                "market_log_loss": market_log,
                "beats_market_brier": model_brier < market_brier,
            }
            self.lgbm_error = None
            self.last_trained_markets = sample_count_at_start
            self._save_state(force=True)
            self._train_tabpfn(records, train_records, valid_records, sample_count_at_start)
        except Exception as exc:
            self.lgbm_error = f"{type(exc).__name__}: {exc}"
        finally:
            self._training = False
            self._train_lock.release()

    def report(self):
        n = self.samples
        model_brier = self.model_brier_sum / n if n else None
        market_brier = self.market_brier_sum / n if n else None
        try:
            drifts = self.arf.n_drifts_detected()
            warnings = self.arf.n_warnings_detected()
        except (AttributeError, TypeError):
            drifts = warnings = None
        return {
            "enabled": self.enabled,
            "mode": "shadow_only" if self.enabled else "disabled_for_demo_or_replay",
            "status": self.status,
            "model": MODEL_NAME,
            "schema_version": SCHEMA_VERSION,
            "libraries": {"river": getattr(river, "__version__", "unknown"),
                          "lightgbm": lgb.__version__},
            "feature_count": len(FEATURES),
            "feature_names": list(FEATURES),
            "training_markets": n,
            "training_snapshots": self.training_snapshots,
            "min_samples": self.min_samples,
            "ready": self.ready,
            "pending_markets": len(self.pending),
            "pending_snapshots": sum(len(x["snapshots"]) for x in self.pending.values()),
            "unobserved_resolutions": self.unobserved_resolutions,
            "duplicate_resolutions": self.duplicate_resolutions,
            "dropped_pending": self.dropped_pending,
            "accuracy": round(self.correct / n, 6) if n else None,
            "model_brier": round(model_brier, 6) if n else None,
            "market_brier": round(market_brier, 6) if n else None,
            "brier_improvement_vs_market": round(market_brier - model_brier, 6) if n else None,
            "model_log_loss": round(self.model_logloss_sum / n, 6) if n else None,
            "market_log_loss": round(self.market_logloss_sum / n, 6) if n else None,
            "expert_weights": {k: round(v, 6) for k, v in self.expert_weights.items()},
            "expert_log_loss_ewma": {
                k: None if v is None else round(v, 6)
                for k, v in self.expert_loss_ewma.items()
            },
            "calibration": {
                **self.calibrator.state(),
                "active": self.calibrator.samples >= 50,
            },
            "drift": {
                "events": self.drift_events,
                "cooldown_markets": self.drift_cooldown,
                "arf_warnings": warnings,
                "arf_drifts": drifts,
            },
            "lightgbm": {
                "trained": self.lgbm is not None,
                "training": self._training,
                "last_trained_markets": self.last_trained_markets,
                "validation": self.lgbm_metrics,
                "error": self.lgbm_error,
            },
            "tabpfn": {
                "enabled": self.tabpfn_enabled,
                "status": self.tabpfn_status,
                "model_version": "TabPFN-3",
                "validation": self.tabpfn_metrics,
                "error": self.tabpfn_error,
                "inference_interval_seconds": self.tabpfn_inference_interval,
            },
            "last_update": self.last_update,
            "load_error": self.load_error,
            "decision_policy": "shadow_only_no_orders",
            "label_source": "confirmed_live_market_resolution",
            "snapshot_policy": {
                "cadence_seconds": "1/2/5/15/30 adaptive by market age",
                "age_reference": "seconds_since_first_synchronized_observation",
                "age_strata": list(AGE_BUCKETS[:-1]) + ["1800+"],
                "max_snapshots_per_market": len(AGE_BUCKETS) * BUCKET_LIMIT,
                "market_weight": 1.0,
            },
            "market_data_scope": "paired CLOB order books only; no in-game telemetry",
        }
