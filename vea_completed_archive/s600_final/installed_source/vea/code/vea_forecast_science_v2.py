"""VEA V2 descriptive metrics and the original Stage08 shrinkage rule.

Inputs are kW arrays [origin, site, horizon]; ``origins`` is the first
target hour, NOT the last observed hour. The common quality mask is
[origin, site] and is never modified after looking at model predictions.

There is no training, p-value, confidence interval, or file mutation here.
All public result dictionaries use JSON-safe None for undefined quantities.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from typing import Any, Mapping, Sequence

import numpy as np

SCIENCE_VERSION = "2.0.0"
METRIC_FIELDS = ("mae", "rmse", "smape", "bias")
PRIMARY_OUTPUTS = (
    "global", "scratch", "full_ft_raw", "full_ft_fixed",
    "full_ft_hierarchical", "l2sp_raw", "l2sp_fixed", "l2sp_hierarchical",
)


class ScienceContractError(ValueError):
    """A common-key, finite-value, or fixed-scope contract was violated."""


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, (float, np.floating)):
        return _finite(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def relative_gain(global_mae: float | None, method_mae: float | None) -> float | None:
    """Percentage-point gain; exact zero denominator remains undefined."""
    baseline, candidate = _finite(global_mae), _finite(method_mae)
    if baseline is None or candidate is None or baseline <= 0.0:
        return None
    return 100.0 * (baseline - candidate) / baseline


def prediction_metrics(y: np.ndarray, pred: np.ndarray) -> dict[str, Any]:
    """Metric values for an already selected, complete set of common keys."""
    truth, forecast = np.asarray(y, dtype=np.float64), np.asarray(pred, dtype=np.float64)
    if truth.shape != forecast.shape:
        raise ScienceContractError("Prediction and target shapes differ")
    if truth.size == 0:
        return {"n": 0, **{name: None for name in METRIC_FIELDS}}
    if not np.isfinite(truth).all() or not np.isfinite(forecast).all():
        raise ScienceContractError("Nonfinite values on a common evaluation key")
    difference = forecast - truth
    absolute = np.abs(difference)
    denominator = np.abs(truth) + np.abs(forecast)
    terms = np.zeros_like(absolute, dtype=np.float64)
    np.divide(200.0 * absolute, denominator, out=terms, where=denominator > 0.0)
    result = {
        "n": int(truth.size), "mae": float(np.mean(absolute)),
        "rmse": float(np.sqrt(np.mean(difference * difference))),
        "smape": float(np.mean(terms)), "bias": float(np.mean(difference)),
    }
    if not all(math.isfinite(result[name]) for name in METRIC_FIELDS):
        raise ScienceContractError("Metric arithmetic produced a nonfinite result")
    return result


def _arrays(y: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    truth = np.asarray(y, dtype=np.float64)
    raw_mask = np.asarray(valid)
    if truth.ndim != 3 or truth.shape[2] < 1:
        raise ScienceContractError("Expected y shape [origin, site, horizon]")
    if raw_mask.shape != truth.shape[:2]:
        raise ScienceContractError("Common window mask shape differs from target shape")
    if not np.isin(raw_mask, [False, True]).all():
        raise ScienceContractError("Common mask must contain only boolean / 0 / 1 values")
    mask = raw_mask.astype(bool, copy=False)
    if not np.isfinite(truth[mask]).all():
        raise ScienceContractError("Nonfinite target values on common quality keys")
    return truth, mask


def _pred(pred: np.ndarray, truth: np.ndarray, mask: np.ndarray, name: str) -> np.ndarray:
    forecast = np.asarray(pred, dtype=np.float64)
    if forecast.shape != truth.shape:
        raise ScienceContractError(f"{name}: shape does not match common targets")
    count = int(np.count_nonzero(~np.isfinite(forecast[mask])))
    if count:
        raise ScienceContractError(f"{name}: {count} nonfinite common-key predictions; no rows were dropped")
    return forecast


def _seeds(expected_seeds: Sequence[int]) -> list[int]:
    seeds = [int(seed) for seed in expected_seeds]
    if not seeds or len(seeds) != len(set(seeds)):
        raise ScienceContractError("Explicit expected_seeds must be nonempty and unique")
    return seeds


def select_fixed_lambda(grid_rows: Sequence[Mapping[str, Any]], tolerance_multiplier: float = 1.001) -> dict[str, float]:
    """Smallest lambda with pooled seed-mean MAE <= best * 1.001.

    A zero best MAE admits exactly-zero candidates; no hidden epsilon.
    ``grid_rows`` must already contain one seed-mean score per lambda.
    """
    if not math.isfinite(tolerance_multiplier) or tolerance_multiplier < 1.0:
        raise ScienceContractError("Invalid lambda tolerance multiplier")
    if not grid_rows:
        raise ScienceContractError("Empty lambda grid")
    rows = [(float(row["lambda"]), float(row["mean_mae"])) for row in grid_rows]
    if len({value for value, _ in rows}) != len(rows):
        raise ScienceContractError("Duplicate lambda candidates")
    if any(not (math.isfinite(lam) and 0 <= lam <= 1 and math.isfinite(score) and score >= 0) for lam, score in rows):
        raise ScienceContractError("Lambda candidates and scores must be finite and in range")
    best = min(score for _, score in rows)
    cutoff = best * float(tolerance_multiplier)
    chosen = min((lam, score) for lam, score in rows if score <= cutoff)
    return {"lambda_fixed": chosen[0], "selection_mae": chosen[1], "best_observed_mae": best,
            "tie_tolerance_multiplier": float(tolerance_multiplier)}


def hierarchical_lambda(
    lambda_fixed: float, seed_gain_pct: Sequence[float | None], n_training_sites: int,
    prior_sites: float = 75.0, stability_floor_gain_pct: float = 0.1,
    round_step: float = 0.05,
) -> dict[str, Any]:
    """Original Stage08 finite-gain, ddof=1, round-then-clip rule.

    Gains are those of the FIXED-SHRUNK forecasts, not raw local forecasts.
    The empty-finite-gain branch preserves original zero reliabilities.
    """
    if not math.isfinite(float(lambda_fixed)) or not 0 <= float(lambda_fixed) <= 1:
        raise ScienceContractError("lambda_fixed must be finite in [0,1]")
    if isinstance(n_training_sites, bool) or int(n_training_sites) != n_training_sites or n_training_sites < 0:
        raise ScienceContractError("n_training_sites must be a nonnegative integer")
    if prior_sites <= 0 or stability_floor_gain_pct <= 0 or round_step <= 0:
        raise ScienceContractError("Reliability constants must be positive")
    supplied = [_finite(value) for value in seed_gain_pct]
    gains = np.asarray([value for value in supplied if value is not None], dtype=np.float64)
    common = {
        "n_training_sites": int(n_training_sites), "prior_sites": float(prior_sites),
        "finite_gain_seed_count": int(gains.size), "supplied_seed_count": len(supplied),
        "undefined_gain_seed_count": len(supplied) - int(gains.size),
        "stability_floor_gain_percentage_point": float(stability_floor_gain_pct),
        "round_step": float(round_step), "rounding": "Python round(raw / step) * step, then clip [0,1]",
    }
    if gains.size == 0:
        return {**common, "lambda_hierarchical": 0.0, "lambda_hierarchical_unrounded": 0.0,
                "seed_improvement_frequency": 0.0, "size_reliability": 0.0,
                "stability_reliability": 0.0, "mean_gain_pct": None, "sd_gain_pct": None,
                "reason": "NO_FINITE_FIXED_SHRUNK_GAIN_SEEDS_ORIGINAL_ZERO_BRANCH"}
    frequency = float(np.mean(gains > 0.0))
    size = float(n_training_sites / (n_training_sites + float(prior_sites)))
    mean_gain = float(np.mean(gains))
    sd_gain = float(np.std(gains, ddof=1)) if gains.size > 1 else 0.0
    stability = float(1.0 / (1.0 + sd_gain / (abs(mean_gain) + float(stability_floor_gain_pct))))
    raw = float(lambda_fixed) * frequency * size * stability
    rounded = float(min(1.0, max(0.0, round(raw / float(round_step)) * float(round_step))))
    return {**common, "lambda_hierarchical": rounded, "lambda_hierarchical_unrounded": raw,
            "seed_improvement_frequency": frequency, "size_reliability": size,
            "stability_reliability": stability, "mean_gain_pct": mean_gain, "sd_gain_pct": sd_gain,
            "reason": "ONE_FINITE_SEED_SD_ZERO" if gains.size == 1 else "FINITE_SEED_DDOF1"}


def blend_predictions(global_pred: np.ndarray, local_pred: np.ndarray, lambda_value: float) -> np.ndarray:
    glob, local = np.asarray(global_pred), np.asarray(local_pred)
    if glob.shape != local.shape:
        raise ScienceContractError("Global/local shapes differ for prediction shrinkage")
    lam = float(lambda_value)
    if not math.isfinite(lam) or not 0.0 <= lam <= 1.0:
        raise ScienceContractError("Shrinkage lambda must be finite in [0,1]")
    # NaNs are deliberately not converted to Global. An explicit Global fallback
    # is supplied by the caller as actual Global values and labeled separately.
    return glob + lam * (local - glob)


def calibrate_cluster(
    y: np.ndarray, global_by_seed: Mapping[int, np.ndarray], local_by_seed: Mapping[int, np.ndarray],
    valid: np.ndarray, n_training_sites: int, *, expected_seeds: Sequence[int],
    model: str = "", method: str = "", cluster: str | int = "", technical: bool = False,
) -> dict[str, Any]:
    """Calibrate one method/model/cluster from its own complete DEV predictions.

    The shared fixed lambda minimizes the equal-seed mean of each seed's
    pooled common-target MAE, matching Stage08. Reporting macro metrics are
    a separate site -> seed -> equal-site aggregation.
    """
    truth, mask = _arrays(y, valid)
    seeds = _seeds(expected_seeds)
    if not np.any(mask):
        raise ScienceContractError("No common DEV keys for lambda calibration")
    if len(seeds) < 2 and not technical:
        raise ScienceContractError("One-seed calibration must be explicitly technical=True")
    globals_ = {int(key): value for key, value in global_by_seed.items()}
    locals_ = {int(key): value for key, value in local_by_seed.items()}
    if len(globals_) != len(global_by_seed) or len(locals_) != len(local_by_seed):
        raise ScienceContractError("Duplicate normalized seed key")
    if set(globals_) != set(seeds) or set(locals_) != set(seeds):
        raise ScienceContractError("Calibration requires exactly the declared complete seed set")
    y_common = truth[mask]
    forecasts = {}
    for seed in seeds:
        glob = _pred(globals_[seed], truth, mask, f"Global seed {seed}")
        local = _pred(locals_[seed], truth, mask, f"Local seed {seed}")
        forecasts[seed] = (glob[mask], local[mask])
    grid = [i / 20.0 for i in range(21)]
    seed_grid = []
    grid_mean = []
    for lam in grid:
        scores = []
        for seed in seeds:
            glob, local = forecasts[seed]
            score = float(np.mean(np.abs(glob + lam * (local - glob) - y_common)))
            if not math.isfinite(score):
                raise ScienceContractError("Nonfinite calibration score")
            scores.append(score)
            seed_grid.append({"seed": seed, "lambda": lam, "mae": score, "n_targets": int(y_common.size)})
        grid_mean.append({"lambda": lam, "mean_mae": float(np.mean(scores)), "seed_count": len(seeds)})
    selected = select_fixed_lambda(grid_mean)
    fixed = selected["lambda_fixed"]
    seed_metrics = []
    gains = []
    for seed in seeds:
        glob, local = forecasts[seed]
        global_mae = float(np.mean(np.abs(glob - y_common)))
        raw_mae = float(np.mean(np.abs(local - y_common)))
        fixed_mae = float(np.mean(np.abs(glob + fixed * (local - glob) - y_common)))
        gain = relative_gain(global_mae, fixed_mae)
        gains.append(gain)
        seed_metrics.append({"seed": seed, "global_mae": global_mae, "raw_local_mae": raw_mae,
                             "fixed_mae": fixed_mae, "fixed_shrunk_gain_pct": gain,
                             "gain_reason": "DEFINED" if gain is not None else "GLOBAL_MAE_ZERO",
                             "raw_local_gain_pct": relative_gain(global_mae, raw_mae)})
    hierarchy = hierarchical_lambda(fixed, gains, n_training_sites)
    return json_safe({
        "schema": "JEET_VEA_SHRINKAGE_CALIBRATION_V2", "science_version": SCIENCE_VERSION,
        "model": str(model), "method": str(method), "cluster": str(cluster), "split": "DEV",
        "expected_seeds": seeds, "technical_only": bool(technical),
        "seed_stability_validation": not technical and len(seeds) >= 3,
        "selection_unit": "equal-seed average of pooled common-target kW MAE within this cluster",
        "hierarchy_gain_source": "fixed_shrunk_forecast_at_the_shared_lambda_fixed",
        "n_prediction_sites": int(truth.shape[1]), "n_common_windows": int(mask.sum()),
        "n_common_targets_per_seed": int(y_common.size),
        **selected, **hierarchy, "grid_metrics": grid_mean,
        "seed_grid_metrics": seed_grid, "seed_metrics": seed_metrics,
    })


def _axis(origins: Sequence[Any], n_origins: int, horizon: int) -> tuple[np.ndarray, np.ndarray]:
    try:
        values = np.asarray(origins, dtype="datetime64[ns]")
    except (ValueError, TypeError) as exc:
        raise ScienceContractError("origins must be nominal first-target-hour timestamps") from exc
    if values.shape != (n_origins,) or np.isnat(values).any():
        raise ScienceContractError("Invalid origin axis")
    hours = values.astype("datetime64[h]")
    if not np.array_equal(values, hours.astype("datetime64[ns]")):
        raise ScienceContractError("Origins must be exactly on hour boundaries")
    if len(set(hours.astype(np.int64).tolist())) != len(hours):
        raise ScienceContractError("Duplicate origin keys")
    if hours.size > 1 and np.any(np.diff(hours.astype(np.int64)) <= 0):
        raise ScienceContractError("Origins must be in strictly increasing order")
    targets = hours[:, None] + np.arange(horizon).astype("timedelta64[h]")[None, :]
    return hours, targets


def metrics_by_site(
    y: np.ndarray, pred: np.ndarray, valid: np.ndarray, site_ids: Sequence[str], origins: Sequence[Any],
    *, seed: int, model: str, method: str, clusters: Sequence[str | int], weights: Sequence[float],
    split: str, prediction_status: str = "TRAINED", include_months: bool = True,
) -> list[dict[str, Any]]:
    """Preserve every site's support, failures, fallback label and monthly view.

    Nonfinite predictions on ANY common key set that row's metrics to None.
    Predictions outside the quality mask are ignored by design, while the
    original mask and its digest remain unchanged across all methods/seeds.
    """
    truth, mask = _arrays(y, valid)
    forecast = np.asarray(pred, dtype=np.float64)
    if forecast.shape != truth.shape:
        raise ScienceContractError("Prediction tensor differs from target shape")
    ids = [str(value) for value in site_ids]
    labels = [str(value) for value in clusters]
    design_weights = np.asarray(weights, dtype=np.float64)
    if len(ids) != truth.shape[1] or len(set(ids)) != len(ids) or len(labels) != len(ids):
        raise ScienceContractError("Site/cluster axis invalid or duplicate")
    if design_weights.shape != (len(ids),) or not np.isfinite(design_weights).all() or np.any(design_weights <= 0):
        raise ScienceContractError("Design weights must be finite positive, one per site")
    hour_axis, target_axis = _axis(origins, truth.shape[0], truth.shape[2])
    months = target_axis.astype("datetime64[M]").astype(str)
    periods = ["ALL"] + (sorted(set(months.ravel().tolist())) if include_months else [])
    rows = []
    for site, uid in enumerate(ids):
        for period in periods:
            target_period = np.ones_like(target_axis, dtype=bool) if period == "ALL" else months == period
            expected_windows = np.any(target_period, axis=1)
            active = target_period & mask[:, site, None]
            valid_windows = int(np.count_nonzero(expected_windows & mask[:, site]))
            expected = int(expected_windows.sum())
            n_targets = int(active.sum())
            bad = int(np.count_nonzero(~np.isfinite(forecast[:, site, :][active])))
            if not n_targets:
                status = "NO_COMMON_KEYS"
                numbers = {name: None for name in METRIC_FIELDS}
            elif bad:
                status = "FAILED_NONFINITE_PREDICTION"
                numbers = {name: None for name in METRIC_FIELDS}
            else:
                status = "COMPLETE"
                numbers = prediction_metrics(truth[:, site, :][active], forecast[:, site, :][active])
                numbers.pop("n")
            # The complete declared origin axis + horizon + active target bits
            # uniquely defines the intended ID/origin/target keys. Binary hashing
            # avoids creating millions of Python timestamp strings during8-model
            # reporting. It is independent of predictions and their finite mask.
            key_hash = hashlib.sha256(b"JEET_VEA_COMMON_KEY_BINARY_V2\0")
            uid_bytes = uid.encode("utf-8")
            key_hash.update(len(uid_bytes).to_bytes(4, "little")); key_hash.update(uid_bytes)
            key_hash.update(np.asarray(hour_axis.astype(np.int64), dtype="<i8").tobytes())
            key_hash.update(int(truth.shape[2]).to_bytes(4, "little"))
            key_hash.update(np.asarray(active, dtype=np.uint8, order="C").tobytes())
            digest = key_hash.hexdigest()
            rows.append({"model": str(model), "method": str(method), "seed": int(seed),
                         "site_id": uid, "cluster": labels[site], "design_weight": float(design_weights[site]),
                         "split": str(split), "month": period, "unit": "kW", "smape_unit": "%",
                         "status": status, "prediction_status": str(prediction_status),
                         "is_global_fallback": "FALLBACK" in str(prediction_status).upper(),
                         "n_expected_windows": expected, "n_common_windows": valid_windows,
                         "n_quality_excluded_windows": expected - valid_windows,
                         "n_common_targets": n_targets, "n_nonfinite_prediction_targets": bad,
                         "common_key_sha256": digest, **numbers})
    return rows


def _aggregate(rows: Sequence[Mapping[str, Any]], *, model: str, method: str, split: str,
               month: str, cluster: str, seed_scope: str, expected_sites: int) -> dict[str, Any]:
    eligible = [row for row in rows if row.get("status") != "NO_COMMON_KEYS"]
    complete = [row for row in eligible if row.get("status") == "COMPLETE"]
    all_complete = len(complete) == len(eligible) and len(rows) == expected_sites
    gains = [_finite(row.get("gain_pct")) for row in complete]
    finite_gains = np.asarray([gain for gain in gains if gain is not None], dtype=np.float64)
    baselines_complete = all(_finite(row.get("global_mae")) is not None for row in complete)
    gain_ready = all_complete and baselines_complete
    weights = np.asarray([float(row["design_weight"]) for row in complete])
    result = {
        "model": model, "method": method, "split": split, "month": month,
        "cluster": cluster, "seed_scope": seed_scope,
        "status": "COMPLETE" if all_complete and eligible else ("NO_COMMON_KEYS" if not eligible else "NOT_COMPLETE"),
        "n_sites_expected": expected_sites, "n_sites_quality_eligible": len(eligible),
        "n_sites_complete": len(complete), "n_sites_failed_or_missing": len(eligible) - len(complete),
        "n_sites_without_common_keys": expected_sites - len(eligible),
        "coverage_fraction": len(complete) / len(eligible) if eligible else None,
        "n_fallback_sites": sum(bool(row.get("is_global_fallback")) for row in rows),
        "finite_gain_sites": len(finite_gains), "undefined_gain_sites": len(complete) - len(finite_gains),
        "zero_global_mae_sites": sum(row.get("global_mae") == 0.0 for row in complete),
        "missing_global_metric_sites": sum(_finite(row.get("global_mae")) is None for row in complete),
        "gain_comparison_status": "COMPLETE" if gain_ready and eligible else "NOT_COMPLETE",
        "unit": "kW", "gain_unit": "%", "design_weighting": "supplementary_only",
    }
    for name in METRIC_FIELDS:
        values = [float(row[name]) for row in complete]
        result[name] = float(np.mean(values)) if all_complete and values else None
        result["design_weighted_" + name] = float(np.average(values, weights=weights)) if all_complete and values else None
    result["design_weight_sum_on_complete_sites"] = float(weights.sum())
    result["absolute_mae_improvement_kw"] = (
        float(np.mean([row["absolute_mae_improvement_kw"] for row in complete]))
        if all_complete and complete and all(row.get("absolute_mae_improvement_kw") is not None for row in complete) else None)
    for key, function in (
        ("mean_gain_pct", np.mean), ("median_gain_pct", np.median),
        ("worst_site_gain_pct", np.min),
    ):
        result[key] = float(function(finite_gains)) if gain_ready and finite_gains.size else None
    for key, condition in (
        ("improvement_rate", finite_gains > 0), ("negative_transfer_rate", finite_gains < 0),
        ("severe_negative_transfer_rate", finite_gains <= -5.0),
    ):
        result[key] = float(np.mean(condition)) if gain_ready and finite_gains.size else None
    result["gain_rate_denominator"] = "finite site gains after exact same-site seed averaging"
    result["inferential_statistics_computed"] = False
    return result


def summarize_site_seed_rows(
    rows: Sequence[Mapping[str, Any]], *, expected_seeds: Sequence[int],
    expected_site_ids: Sequence[str], expected_methods: Sequence[str],
    expected_models: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Exact-seed site means, then equal-site summaries, with missing cells kept.

    Expected scopes are mandatory, so absent methods or seeds cannot be
    silently averaged away. All supplied records must originate from the
    same fixed sample and common quality-key contract.
    """
    seeds = _seeds(expected_seeds)
    ids = [str(value) for value in expected_site_ids]
    methods = [str(value) for value in expected_methods]
    if not ids or len(set(ids)) != len(ids) or not methods or len(set(methods)) != len(methods):
        raise ScienceContractError("Explicit unique expected sites and methods are required")
    if "global" not in methods:
        raise ScienceContractError("Expected methods must include Global for relative gain")
    if not rows:
        raise ScienceContractError("No metric rows; export job failures without claiming a metric summary")
    models = list(expected_models) if expected_models is not None else sorted({str(row["model"]) for row in rows})
    if not models or len(set(models)) != len(models):
        raise ScienceContractError("Expected model scope must be nonempty and unique")
    contexts = sorted({(str(row["split"]), str(row["month"])) for row in rows})
    indexed = {}
    meta = {}
    common = {}
    for original in rows:
        row = dict(original)
        model, method, uid = str(row["model"]), str(row["method"]), str(row["site_id"])
        seed = int(row["seed"])
        split, month = str(row["split"]), str(row["month"])
        if uid not in ids or model not in models or method not in methods or seed not in seeds:
            raise ScienceContractError("Metric row outside frozen expected scope")
        key = (model, method, split, month, uid, seed)
        if key in indexed:
            raise ScienceContractError("Duplicate site/seed/method/context metric row")
        indexed[key] = row
        description = (str(row["cluster"]), float(row["design_weight"]))
        if uid in meta and description != meta[uid]:
            raise ScienceContractError("Site cluster or design weight changed between methods")
        meta[uid] = description
        quality_key = (split, month, uid)
        support = (str(row["common_key_sha256"]), int(row["n_common_targets"]), int(row["n_common_windows"]))
        if quality_key in common and common[quality_key] != support:
            raise ScienceContractError("Common quality keys changed between models, methods, or seeds")
        common[quality_key] = support
    if set(meta) != set(ids):
        raise ScienceContractError("At least one expected site has no support record; supply failed rows for all sites")
    means = []
    per_seed_rows = []
    for model in models:
        for method in methods:
            for split, month in contexts:
                for uid in ids:
                    cluster, weight = meta[uid]
                    observed = [indexed.get((model, method, split, month, uid, seed)) for seed in seeds]
                    present = [row for row in observed if row is not None]
                    support = common.get((split, month, uid))
                    if support is None:
                        raise ScienceContractError("Missing common support for expected site/month")
                    if support[1] == 0:
                        status = "NO_COMMON_KEYS"
                    elif len(present) != len(seeds):
                        status = "INCOMPLETE_SEEDS"
                    elif any(row["status"] != "COMPLETE" for row in present):
                        status = "FAILED_PREDICTION_OR_METRIC"
                    elif any(_finite(row.get(name)) is None for row in present for name in METRIC_FIELDS):
                        status = "FAILED_NONFINITE_METRIC"
                    else:
                        status = "COMPLETE"
                    mean = {"model": model, "method": method, "site_id": uid, "cluster": cluster,
                            "design_weight": weight, "split": split, "month": month, "status": status,
                            "expected_seed_count": len(seeds), "observed_seed_count": len(present),
                            "expected_seeds": seeds, "observed_seeds": [int(row["seed"]) for row in present],
                            "n_common_targets_per_seed": support[1], "common_key_sha256": support[0],
                            "is_global_fallback": any(bool(row.get("is_global_fallback")) for row in present),
                            "fallback_seed_count": sum(bool(row.get("is_global_fallback")) for row in present)}
                    for name in METRIC_FIELDS:
                        mean[name] = float(np.mean([row[name] for row in present])) if status == "COMPLETE" else None
                    means.append(mean)
                    for seed, row in zip(seeds, observed):
                        if row is None:
                            row = {**mean, "seed": seed, "status": "NO_COMMON_KEYS" if not support[1] else "MISSING_CELL",
                                   **{name: None for name in METRIC_FIELDS}}
                        else:
                            row = dict(row)
                        per_seed_rows.append(row)
    global_means = {(row["model"], row["split"], row["month"], row["site_id"]): row
                    for row in means if row["method"] == "global"}
    global_seed = {(row["model"], row["split"], row["month"], row["site_id"], int(row["seed"])): row
                   for row in per_seed_rows if row["method"] == "global"}
    for sequence, lookup, seeded in ((means, global_means, False), (per_seed_rows, global_seed, True)):
        for row in sequence:
            key = (row["model"], row["split"], row["month"], row["site_id"])
            if seeded:
                key = (*key, int(row["seed"]))
            baseline = lookup[key]
            global_mae, candidate_mae = _finite(baseline.get("mae")), _finite(row.get("mae"))
            row["global_mae"] = global_mae
            row["gain_pct"] = relative_gain(global_mae, candidate_mae)
            row["absolute_mae_improvement_kw"] = global_mae - candidate_mae if global_mae is not None and candidate_mae is not None else None
            row["gain_reason"] = ("DEFINED" if row["gain_pct"] is not None else
                                  ("GLOBAL_MAE_ZERO" if global_mae == 0 else "MISSING_OR_FAILED_METRIC"))
    summaries, seed_summaries = [], []
    for sequence, output, seeded in ((means, summaries, False), (per_seed_rows, seed_summaries, True)):
        grouped = defaultdict(list)
        for row in sequence:
            stem = (row["model"], row["method"], row["split"], row["month"], str(row["seed"]) if seeded else "mean_of_declared_seeds")
            grouped[(*stem, "ALL")].append(row)
            grouped[(*stem, str(row["cluster"]))].append(row)
        for (model, method, split, month, seed_scope, cluster), group in sorted(grouped.items()):
            expected_count = len(ids) if cluster == "ALL" else sum(value[0] == cluster for value in meta.values())
            output.append(_aggregate(group, model=model, method=method, split=split, month=month,
                                     cluster=cluster, seed_scope=seed_scope, expected_sites=expected_count))
    return json_safe({"schema": "JEET_VEA_DESCRIPTIVE_METRICS_V2", "expected_seeds": seeds,
                      "expected_models": models, "expected_methods": methods,
                      "expected_site_count": len(ids), "aggregation": "site metrics -> exact declared same-site seed mean -> equal-site summary",
                      "gain_aggregation": "relative gain of each site's seed-mean MAE, then equal-site mean",
                      "site_seed_means": means, "summaries": summaries, "seed_summaries": seed_summaries,
                      "inferential_statistics_computed": False})
