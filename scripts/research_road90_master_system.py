"""Fit, freeze, run and assess a matched-outcome MASTER research model.

The caller supplies verified market-level phase membership and receipt-proven
engine outputs. This module neither acquires market data nor promotes a model.
Calibration uses only fit markets, weighting uses later calibration markets,
and evaluation accepts only a third, strictly later set of markets.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass
from functools import cached_property
from pathlib import Path
from statistics import fmean
from tempfile import NamedTemporaryFile
from types import MappingProxyType

import research_road90_engine_interface as engine

SCHEMA = "road90-research-master/1"
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")
SHA256 = re.compile(r"[0-9a-f]{64}")
EPS = 1e-6
MAX_ARTIFACT_BYTES = 1024 * 1024


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _probability(value):
    return _number(value) and 0 <= value <= 1


def _token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def _hex(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _sha(payload):
    return hashlib.sha256(payload).hexdigest()


def _market_digest(ticker):
    return _sha(ticker.encode("utf-8"))


@dataclass(frozen=True, order=True)
class DecisionKey:
    market_ticker: str
    side: str
    outcome: str
    horizon_s: int
    decision_t: float

    def validate(self):
        if (not _token(self.market_ticker) or self.side not in ("yes", "no")
                or not _token(self.outcome) or type(self.horizon_s) is not int or self.horizon_s <= 0
                or not _number(self.decision_t) or self.decision_t < 0):
            raise ValueError("invalid decision key")


@dataclass(frozen=True)
class Producer:
    name: str
    engine_id: str
    engine_version: str
    model_digest: str

    def validate(self):
        if (not _token(self.name) or self.engine_id not in engine.ENGINE_IDS - {"MASTER"}
                or not isinstance(self.engine_version, str) or not self.engine_version.strip()
                or len(self.engine_version) > 255 or not _hex(self.model_digest)):
            raise ValueError("invalid producer binding")

    @property
    def identity(self):
        return (self.engine_id, self.engine_version, self.model_digest)


@dataclass(frozen=True)
class Signal:
    """Binds an engine's versioned output to one precisely defined outcome."""
    outcome: str
    output: engine.EngineOutput


@dataclass(frozen=True)
class Frame:
    key: DecisionKey
    emitted_at: float
    signals: tuple[Signal, ...]
    regime: str | None = None
    regime_received_at: float | None = None


@dataclass(frozen=True)
class Label:
    frame: Frame
    outcome: int | None
    known_at: float | None
    baseline: float | None = None
    baseline_received_at: float | None = None


@dataclass(frozen=True)
class Policy:
    min_fit_markets: int = 12
    min_calibration_markets: int = 8
    min_class_markets: int = 3
    min_families: int = 2
    max_input_age_s: float = 5.0
    max_emit_delay_s: float = 2.0
    max_disagreement: float = 0.35
    min_brier_gain: float = 0.002
    regime_min_markets: int = 12
    domain_padding: float = 0.05
    min_margin: float = 0.03
    market_embargo_s: float = 900.0

    def validate(self):
        if any(type(x) is not int or x <= 0 for x in (
                self.min_fit_markets, self.min_calibration_markets, self.min_class_markets,
                self.min_families, self.regime_min_markets)) or self.min_families < 2:
            raise ValueError("invalid minimum support")
        if (any(not _number(x) or x <= 0 for x in (self.max_input_age_s, self.max_emit_delay_s))
                or not _number(self.market_embargo_s) or self.market_embargo_s < 900
                or not all(_probability(x) for x in (self.max_disagreement, self.min_brier_gain,
                                                     self.domain_padding, self.min_margin))
                or self.min_margin >= 0.5):
            raise ValueError("invalid prediction guard")


@dataclass(frozen=True)
class EngineFit:
    producer: Producer
    slope: float
    intercept: float
    low: float
    high: float
    reliability: float
    fit_markets: int
    calibration_markets: int
    calibration_brier: float
    calibration_reference_brier: float
    regime_weights: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class Model:
    outcome: str
    horizon_s: int
    available_after: float
    policy: Policy
    producers: tuple[Producer, ...]
    engines: tuple[EngineFit, ...]
    fitted_market_sha256: tuple[str, ...]
    fit_sha256: str
    calibration_sha256: str
    schema: str = SCHEMA

    @cached_property
    def _digest(self):
        return _sha(_bytes(asdict(self)))

    @cached_property
    def _fitted_markets(self):
        return frozenset(self.fitted_market_sha256)

    @cached_property
    def _producer_lookup(self):
        return MappingProxyType(_producer_map(self.producers))

    def digest(self):
        return self._digest


@dataclass(frozen=True)
class Forecast:
    key: DecisionKey
    emitted_at: float
    model_digest: str
    probability: float | None
    abstain_reason: str | None
    probabilities: dict[str, float]
    attribution: dict[str, float]
    ablation_probabilities: dict[str, float]
    uncertainty_range: tuple[float, float] | None
    input_sha256: dict[str, str]
    research_only: bool = True


def _producer_map(producers):
    lookup = {}
    names = set()
    for producer in producers:
        producer.validate()
        if producer.identity in lookup or producer.name in names:
            raise ValueError("duplicate producer binding")
        lookup[producer.identity] = producer
        names.add(producer.name)
    return lookup


def _signals(frame, producers, policy):
    frame.key.validate()
    t = frame.key.decision_t
    if not _number(frame.emitted_at) or frame.emitted_at < t:
        raise ValueError("invalid MASTER emission time")
    if frame.regime is not None:
        if not _token(frame.regime) or not _number(frame.regime_received_at) or frame.regime_received_at > t:
            raise ValueError("unproven regime receipt")
    elif frame.regime_received_at is not None:
        raise ValueError("receipt without a regime")
    valid = {}
    identities = set()
    for entry in frame.signals:
        out = entry.output
        out.validate()
        if (entry.outcome, out.market_ticker, out.side, out.horizon_s, out.decision_t) != (
                frame.key.outcome, frame.key.market_ticker, frame.key.side, frame.key.horizon_s, t):
            raise ValueError("unmatched engine target or decision")
        if not _number(out.emitted_at) or out.emitted_at > frame.emitted_at:
            raise ValueError("engine output emitted after MASTER")
        if any(not _number(rt) or rt > t for rt in out.input_receipts.values()):
            raise ValueError("unproven engine receipt")
        identity = (out.engine_id, out.engine_version, out.model_digest)
        if identity in identities:
            raise ValueError("duplicate engine output")
        identities.add(identity)
        producer = producers.get(identity)
        if (producer and not out.abstain and out.input_receipts
                and t - min(out.input_receipts.values()) <= policy.max_input_age_s):
            valid[producer.name] = out
    return valid


def _phase(rows, match, producers, policy):
    if not rows:
        raise ValueError("empty market phase")
    result = []
    keys = set()
    for row in sorted(rows, key=lambda r: r.frame.key):
        key = row.frame.key
        available = _signals(row.frame, producers, policy)
        if (key.outcome, key.horizon_s) != match or key in keys:
            raise ValueError("unmatched or duplicate labeled decision")
        keys.add(key)
        maturity = max(key.decision_t + key.horizon_s, row.frame.emitted_at)
        if row.outcome is not None:
            if type(row.outcome) is not int or row.outcome not in (0, 1):
                raise ValueError("outcome must be a verified binary label or unresolved")
            if not _number(row.known_at) or row.known_at < maturity:
                raise ValueError("outcome observed before decision horizon")
        elif row.known_at is not None:
            raise ValueError("unresolved outcome carries a resolution timestamp")
        if row.baseline is not None:
            if (not _probability(row.baseline) or not _number(row.baseline_received_at)
                    or not key.decision_t - policy.max_input_age_s <= row.baseline_received_at <= key.decision_t):
                raise ValueError("unproven baseline quote receipt")
        elif row.baseline_received_at is not None:
            raise ValueError("receipt without a baseline")
        if row.frame.emitted_at - key.decision_t > policy.max_emit_delay_s:
            available = {}
        result.append((row, available))
    return result


def _phase_ready(rows, policy):
    return max(max(r.frame.key.decision_t + max(policy.market_embargo_s, r.frame.key.horizon_s), r.known_at or 0.0) for r, _ in rows)


def _phase_digest(rows):
    records = []
    for r, _ in rows:
        records.append([asdict(r.frame.key), r.frame.emitted_at, r.outcome, r.known_at,
                        r.baseline, r.baseline_received_at, r.frame.regime, r.frame.regime_received_at,
                        sorted(signal.output.digest() for signal in r.frame.signals)])
    return _sha(_bytes(records))


def _market_set(rows):
    return {r.frame.key.market_ticker for r, _ in rows}


def _sufficient(items, min_markets, min_classes):
    by_class = {outcome: {r.frame.key.market_ticker for r, _ in items if r.outcome == outcome}
                for outcome in (0, 1)}
    return len(by_class[0] | by_class[1]) >= min_markets and min(map(len, by_class.values())) >= min_classes


def _logit(p):
    p = min(1 - EPS, max(EPS, p))
    return math.log(p / (1 - p))


def _calibrate(raw, slope, intercept):
    z = max(-30.0, min(30.0, slope * _logit(raw) + intercept))
    return 1 / (1 + math.exp(-z))


def _market_mean(points):
    values = {}
    for market, v in points:
        values.setdefault(market, []).append(v)
    return fmean(fmean(v) for v in values.values())


def _briers(items, slope, intercept, prior):
    def losses(is_reference):
        for row, raw in items:
            p = (row.baseline if row.baseline is not None else prior) if is_reference else _calibrate(raw, slope, intercept)
            yield row.frame.key.market_ticker, (p - row.outcome) ** 2
    return _market_mean(losses(False)), _market_mean(losses(True))


def fit(fit_rows, calibration_rows, producers, *, outcome, horizon_s, policy=Policy()):
    """Fit one registered target/horizon. The chronological calibration phase sets weights only."""
    from sklearn.linear_model import LogisticRegression

    policy.validate()
    producers = tuple(sorted(producers, key=lambda p: p.name))
    lookup = _producer_map(producers)
    match = (outcome, horizon_s)
    rows_fit = _phase(fit_rows, match, lookup, policy)
    rows_cal = _phase(calibration_rows, match, lookup, policy)
    fit_markets, cal_markets = _market_set(rows_fit), _market_set(rows_cal)
    if fit_markets & cal_markets or _phase_ready(rows_fit, policy) >= min(
            r.frame.key.decision_t for r, _ in rows_cal):
        raise ValueError("fit and calibration markets overlap or breach embargo")

    def observations(rows, name):
        return [(r, available[name].probability) for r, available in rows if r.outcome is not None and name in available]

    engines = []
    for producer in producers:
        first = observations(rows_fit, producer.name)
        later = observations(rows_cal, producer.name)
        if not (_sufficient(first, policy.min_fit_markets, policy.min_class_markets)
                and _sufficient(later, policy.min_calibration_markets, policy.min_class_markets)):
            continue
        counts = Counter(r.frame.key.market_ticker for r, _ in first)
        prior = _market_mean((r.frame.key.market_ticker, r.outcome) for r, _ in first)
        calibrator = LogisticRegression(C=1.0, random_state=0).fit(
            [[_logit(p)] for _, p in first], [r.outcome for r, _ in first],
            sample_weight=[1 / counts[r.frame.key.market_ticker] for r, _ in first],
        )
        slope = float(calibrator.coef_[0, 0])
        if slope <= 0:
            continue
        intercept = float(calibrator.intercept_[0])
        measured, reference = _briers(later, slope, intercept, prior)
        gain = reference - measured
        if gain < policy.min_brier_gain or gain <= 0:
            continue
        per_regime = []
        regimes = sorted({r.frame.regime for r, _ in later if r.frame.regime is not None})
        for regime in regimes:
            group = [(r, p) for r, p in later if r.frame.regime == regime]
            if _sufficient(group, policy.regime_min_markets, policy.min_class_markets):
                brier, control = _briers(group, slope, intercept, prior)
                per_regime.append((regime, max(0.0, (control - brier) / (control + 0.05))))
        # A published interval describes the calibration support of each producer.
        low, high = min(p for _, p in first), max(p for _, p in first)
        engines.append(EngineFit(producer, slope, intercept, low, high, gain / (reference + 0.05),
                                 len(counts), len({r.frame.key.market_ticker for r, _ in later}),
                                 measured, reference, tuple(per_regime)))
    return Model(outcome, horizon_s, _phase_ready(rows_cal, policy), policy, producers, tuple(engines),
                 tuple(sorted(_market_digest(ticker) for ticker in fit_markets | cal_markets)),
                 _phase_digest(rows_fit), _phase_digest(rows_cal))


def _weighted(probabilities, weights, families):
    # Models from the same family share that family's mass instead of multiplying votes.
    family_mass = {}
    family_sum = Counter()
    for name, w in weights.items():
        family = families[name]
        family_mass[family] = max(family_mass.get(family, 0.0), w)
        family_sum[family] += w
    effective = {name: family_mass[families[name]] * w / family_sum[families[name]]
                 for name, w in weights.items()}
    scale = sum(effective.values())
    return sum(effective[k] * probabilities[k] for k in weights) / scale


def predict(model, frame):
    if (frame.key.outcome, frame.key.horizon_s) != (model.outcome, model.horizon_s):
        raise ValueError("forecast target differs from frozen model")
    available = _signals(frame, model._producer_lookup, model.policy)
    probabilities, weights, families = {}, {}, {}
    input_digests = {}
    influence = {}
    ablations = {}
    uncertainty = None

    def result(p, reason):
        return Forecast(frame.key, frame.emitted_at, model.digest(), p, reason, probabilities, influence, ablations,
                        uncertainty, input_digests)

    if (frame.key.decision_t <= model.available_after
            or _market_digest(frame.key.market_ticker) in model._fitted_markets):
        return result(None, "fit_market_or_pre_freeze")
    t = frame.key.decision_t
    if frame.emitted_at - t > model.policy.max_emit_delay_s:
        return result(None, "late_emission")
    if frame.regime is not None and t - frame.regime_received_at > model.policy.max_input_age_s:
        return result(None, "stale_regime")
    rejected_domain = False
    for trained in model.engines:
        name = trained.producer.name
        out = available.get(name)
        if out is None:
            continue
        raw = out.probability
        if not trained.low - model.policy.domain_padding <= raw <= trained.high + model.policy.domain_padding:
            rejected_domain = True
            continue
        weight = dict(trained.regime_weights).get(frame.regime, trained.reliability)
        if weight <= 0:
            continue
        weights[name] = weight
        probabilities[name] = _calibrate(raw, trained.slope, trained.intercept)
        input_digests[name] = out.digest()
        families[name] = trained.producer.engine_id
    if len(set(families.values())) < model.policy.min_families:
        return result(None, "out_of_domain" if rejected_domain else "insufficient_eligible_engine_families")
    p = _weighted(probabilities, weights, families)
    uncertainty = (min(probabilities.values()), max(probabilities.values()))
    if uncertainty[1] - uncertainty[0] > model.policy.max_disagreement:
        return result(None, "engine_disagreement")
    for name in probabilities:
        without = {key: w for key, w in weights.items() if key != name}
        if without:
            ablation = _weighted(probabilities, without, families)
            ablations[name] = ablation
            influence[name] = p - ablation
    if p == 0.5 or abs(p - 0.5) < model.policy.min_margin:
        return result(None, "indeterminate_probability")
    return result(p, None)


def _matched_comparison(values):
    import numpy as np

    markets = {}
    for market, when, master_loss, constituent_loss in values:
        markets.setdefault(market, []).append((when, master_loss, constituent_loss))
    if not markets:
        return {"decisions": 0, "markets": 0, "hour_blocks": 0, "master_brier": None,
                "constituent_brier": None, "master_minus_constituent": None, "block_ci95": None}
    by_market = [(min(x[0] for x in cases), fmean(x[1] for x in cases), fmean(x[2] for x in cases))
                 for cases in markets.values()]
    blocks = {}
    for when, master_loss, constituent in by_market:
        blocks.setdefault(int(when // 3600), []).append(master_loss - constituent)
    estimates = np.asarray([fmean(blocks[k]) for k in sorted(blocks)])
    interval = None
    if len(estimates) >= 8:
        rng = np.random.default_rng(90229)
        samples = [float(rng.choice(estimates, len(estimates), replace=True).mean()) for _ in range(800)]
        interval = np.quantile(samples, [.025, .975]).tolist()
    return {"decisions": len(values), "markets": len(markets), "hour_blocks": len(blocks),
            "master_brier": fmean(x[1] for x in by_market), "constituent_brier": fmean(x[2] for x in by_market),
            "master_minus_constituent": fmean(x[1] - x[2] for x in by_market),
            "equal_hour_block_difference": float(estimates.mean()), "block_ci95": interval}


def evaluate(model, assessment_rows):
    """Evaluate full and paired coverage without including abstentions as successful calls."""
    rows = _phase(assessment_rows, (model.outcome, model.horizon_s), model._producer_lookup, model.policy)
    if any(r.frame.key.decision_t <= model.available_after
           or _market_digest(r.frame.key.market_ticker) in model._fitted_markets for r, _ in rows):
        raise ValueError("assessment markets overlap the fitted artifact")
    known = []
    regimes = {}
    paired = []
    reasons = Counter()
    losses_by_engine = {}
    matched_constituents = {}
    available_by_engine = Counter()
    unresolved = 0
    qualified = 0
    for row, available in rows:
        available_by_engine.update(available.keys())
        forecast = predict(model, row.frame)
        p = forecast.probability
        if p is None:
            reasons[forecast.abstain_reason] += 1
        else:
            qualified += 1
        if row.outcome is None:
            unresolved += 1
            continue
        if p is None:
            continue
        market = row.frame.key.market_ticker
        loss = (p - row.outcome) ** 2
        known.append((market, p, row.outcome))
        regimes.setdefault(row.frame.regime or "unclassified", []).append((market, p, row.outcome))
        if row.baseline is not None:
            paired.append((market, loss, (row.baseline - row.outcome) ** 2))
        for name, output in available.items():
            target = matched_constituents.setdefault(name, {"raw": [], "calibrated": []})
            clock = row.frame.key.decision_t
            target["raw"].append((market, clock, loss, (output.probability - row.outcome) ** 2))
            if name in forecast.probabilities:
                constituent = forecast.probabilities[name]
                target["calibrated"].append((market, clock, loss, (constituent - row.outcome) ** 2))
        for name, without in forecast.ablation_probabilities.items():
            losses_by_engine.setdefault(name, []).append((market, (without - row.outcome) ** 2 - loss))

    def summarize(group):
        n = len(group)
        market_counts = Counter(market for market, _, _ in group)
        bins = []
        for index in range(10):
            cohort = [(market, p, y) for market, p, y in group if min(9, int(p * 10)) == index]
            if not cohort:
                continue
            weights = [1 / market_counts[market] for market, _, _ in cohort]
            weight = sum(weights)
            bins.append({
                "lower": index / 10,
                "decisions": len(cohort),
                "market_weight": weight,
                "probability": sum(w * p for w, (_, p, _) in zip(weights, cohort)) / weight,
                "observed": sum(w * y for w, (_, _, y) in zip(weights, cohort)) / weight,
            })
        calibration_error = (sum(item["market_weight"] * abs(item["probability"] - item["observed"])
                                 for item in bins) / len(market_counts)) if bins else None
        return {
            "brier": None if not n else _market_mean((market, (p - y) ** 2) for market, p, y in group),
            "log_loss": None if not n else _market_mean(
                (market, -math.log(max(EPS, p if y else 1 - p))) for market, p, y in group),
            "correct": sum((p >= 0.5) == bool(y) for _, p, y in group),
            "markets": len({market for market, _, _ in group}),
            "scored": n,
            "calibration_error": calibration_error,
            "calibration_bins": bins,
        }

    return {
        "research_only": True, "decisions": len(rows), "markets": len(_market_set(rows)),
        "coverage": qualified / len(rows), "qualified": qualified, "unresolved": unresolved,
        "score": summarize(known), "abstentions": dict(reasons),
        "scores_by_regime": {regime: summarize(group) for regime, group in sorted(regimes.items())},
        "paired": {
            "decisions": len(paired), "markets": len({market for market, _, _ in paired}),
            "master_brier": _market_mean((market, master) for market, master, _ in paired) if paired else None,
            "reference_brier": _market_mean((market, baseline) for market, _, baseline in paired) if paired else None,
        },
        "constituent_comparisons": {
            name: {"available_decisions": count,
                   "matched_raw": _matched_comparison(matched_constituents.get(name, {}).get("raw", [])),
                   "matched_calibrated": _matched_comparison(matched_constituents.get(name, {}).get("calibrated", []))}
            for name, count in sorted(available_by_engine.items())
        },
        "engine_ablation": {
            name: {"decisions": len(values), "markets": len({market for market, _ in values}),
                   "brier_gain_when_included": _market_mean(values)}
            for name, values in sorted(losses_by_engine.items())
        },
    }


def save(model, destination):
    """Write a canonical file once. Use its full SHA-256 to load it."""
    path = Path(destination)
    payload = _bytes(asdict(model))
    if len(payload) > MAX_ARTIFACT_BYTES:
        raise ValueError("MASTER artifact exceeds size limit")
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return _sha(payload)


def load(source, expected_sha256):
    """Load canonical JSON only. Verify artifact scope and parameter bounds."""
    with Path(source).open("rb") as stream:
        payload = stream.read(MAX_ARTIFACT_BYTES + 1)
    if not _hex(expected_sha256) or len(payload) > MAX_ARTIFACT_BYTES or _sha(payload) != expected_sha256:
        raise ValueError("invalid MASTER artifact size or digest")
    obj = json.loads(payload)
    try:
        obj["policy"] = Policy(**obj["policy"])
        obj["producers"] = tuple(Producer(**entry) for entry in obj["producers"])
        obj["fitted_market_sha256"] = tuple(obj["fitted_market_sha256"])
        entries = []
        for entry in obj["engines"]:
            entry["producer"] = Producer(**entry["producer"])
            entry["regime_weights"] = tuple(tuple(item) for item in entry["regime_weights"])
            entries.append(EngineFit(**entry))
        obj["engines"] = tuple(entries)
        model = Model(**obj)
        model.policy.validate()
        pool = _producer_map(model.producers)
        if (model.schema != SCHEMA or not _token(model.outcome) or type(model.horizon_s) is not int
                or model.horizon_s <= 0 or not _number(model.available_after) or model.available_after < 0
                or len(model.engines) != len({item.producer.name for item in model.engines})
                or not all(_hex(digest) for digest in (model.fit_sha256, model.calibration_sha256,
                                                       *model.fitted_market_sha256))):
            raise ValueError("invalid MASTER artifact manifest")
        for item in model.engines:
            if (pool.get(item.producer.identity) != item.producer
                    or not _number(item.slope) or item.slope <= 0 or not _number(item.intercept)
                    or not all(_probability(v) for v in (item.low, item.high, item.reliability,
                                                          item.calibration_brier, item.calibration_reference_brier))
                    or item.low > item.high or item.reliability <= 0
                    or type(item.fit_markets) is not int or item.fit_markets < model.policy.min_fit_markets
                    or type(item.calibration_markets) is not int
                    or item.calibration_markets < model.policy.min_calibration_markets
                    or len(dict(item.regime_weights)) != len(item.regime_weights)
                    or any(not _token(name) or not _probability(weight) for name, weight in item.regime_weights)):
                raise ValueError("invalid MASTER engine parameters")
        if _bytes(asdict(model)) != payload:
            raise ValueError("non-canonical MASTER artifact")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("malformed MASTER artifact") from exc
    return model
