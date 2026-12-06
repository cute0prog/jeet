"""Fixed, probability-based nested sampling for the VEA eligible population.

This is a VEA-specific design, not a claim about the original paper's sampler.
The primary partition is passed in already selected/canonicalized.  All strata
receive one place, then capped highest averages N_h/(n_h+1) allocate places up
to the largest requested sample.  Snapshots give monotone nested quotas.

Within each stratum, one seeded uniform permutation of exact string IDs is
used.  For a sample of size s, every site in stratum h has inclusion
probability n_s,h/N_h and design weight N_h/n_s,h.  These design quantities are
returned for ALL eligible rows; membership flags determine which rows enter
a sample.  Future values and forecasting errors are never inputs here.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from numbers import Integral
from typing import Any, Dict, Iterable, Mapping, Sequence

import numpy as np


VERSION = "1.0.0"
ALGORITHM = "minimum_one_capped_highest_averages_v1"


def _integer(value: Any, name: str, minimum: int = 0) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral):
        raise ValueError(f"{name} must be an integer, not {type(value).__name__}")
    result = int(value)
    if result < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return result


def _targets(values: Iterable[int]) -> list[int]:
    result = [_integer(v, "target", 1) for v in values]
    if not result:
        raise ValueError("At least one target sample size is required")
    if len(set(result)) != len(result):
        raise ValueError("Target sample sizes must be distinct")
    return sorted(result)


def allocate_nested_quotas(
    stratum_sizes: Mapping[int, int],
    targets: Sequence[int] = (300, 600),
) -> Dict[int, Dict[int, int]]:
    """Return {sample_size: {primary_label: allocated_count}}.

    Labels are nonnegative integers.  Zero-sized strata are rejected: a
    nominal but empty cluster must be handled explicitly upstream.  Ties in
    exact rational priorities are resolved by the smaller primary label.
    The function raises if the population is smaller than a requested target;
    it never silently substitutes a smaller sample.
    """
    if not isinstance(stratum_sizes, Mapping) or not stratum_sizes:
        raise ValueError("stratum_sizes must be a nonempty mapping")
    sizes: Dict[int, int] = {}
    for label, count in stratum_sizes.items():
        key = _integer(label, "primary label", 0)
        if key in sizes:
            raise ValueError("Duplicate canonical primary label")
        sizes[key] = _integer(count, f"stratum size {key}", 1)
    labels = sorted(sizes)
    requested = _targets(targets)
    population_n = sum(sizes.values())
    if requested[0] < len(labels):
        raise ValueError("A target is smaller than the number of nonempty strata")
    if requested[-1] > population_n:
        raise ValueError(
            f"Population has {population_n} sites, smaller than requested "
            f"sample {requested[-1]}; no sample was silently reduced"
        )

    allocated = {label: 1 for label in labels}
    current_n = len(labels)
    requested_set = set(requested)
    output: Dict[int, Dict[int, int]] = {}
    if current_n in requested_set:
        output[current_n] = dict(allocated)

    while current_n < requested[-1]:
        best = None
        for label in labels:
            if allocated[label] >= sizes[label]:
                continue
            if best is None:
                best = label
                continue
            # N_label/(n_label+1) > N_best/(n_best+1), exactly.
            left = sizes[label] * (allocated[best] + 1)
            right = sizes[best] * (allocated[label] + 1)
            if left > right or (left == right and label < best):
                best = label
        if best is None:  # Defensive; population size was checked above.
            raise RuntimeError("No stratum has remaining capacity")
        allocated[best] += 1
        current_n += 1
        if current_n in requested_set:
            output[current_n] = dict(allocated)

    previous = {label: 0 for label in labels}
    for target in requested:
        counts = output[target]
        if sum(counts.values()) != target:
            raise RuntimeError("Allocated sample size does not match target")
        for label in labels:
            if not (1 <= counts[label] <= sizes[label]):
                raise RuntimeError("Allocated quota is outside stratum bounds")
            if counts[label] < previous[label]:
                raise RuntimeError("Allocated quotas are not nested")
        previous = counts
    return {target: output[target] for target in requested}


def sample_nested(
    site_ids: Sequence[str],
    primary_labels: Sequence[int],
    *,
    targets: Sequence[int] = (300, 600),
    sampling_seed: int = 20261205,
) -> Dict[str, Any]:
    """Create one reproducible nested sample and return every eligible ID.

    Output rows are globally sorted by exact string site_id, regardless of
    input order.  Stratum ranks are one-based and generated independently
    using PCG64(SeedSequence([sampling_seed, primary_label])).  A receiving PC
    should reuse the frozen membership file; recording NumPy version and
    random rank makes generation provenance explicit.
    """
    ids = list(site_ids)
    labels_raw = list(primary_labels)
    if len(ids) != len(labels_raw) or not ids:
        raise ValueError("site_ids and primary_labels must have equal nonzero length")
    for value in ids:
        if not isinstance(value, str) or not value or "\n" in value or "\r" in value:
            raise ValueError("Every site ID must be a nonempty exact single-line string")
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate site IDs are not allowed")
    labels = [_integer(v, "primary label", 0) for v in labels_raw]
    if any(v >= 2**32 for v in labels):
        raise ValueError("Primary labels must fit an unsigned 32-bit integer")
    seed = _integer(sampling_seed, "sampling_seed", 0)
    if seed >= 2**32:
        raise ValueError("sampling_seed must fit an unsigned 32-bit integer")
    requested = _targets(targets)
    sizes = dict(sorted(Counter(labels).items()))
    quotas = allocate_nested_quotas(sizes, requested)

    by_label: Dict[int, list[str]] = {label: [] for label in sizes}
    for site_id, label in zip(ids, labels):
        by_label[label].append(site_id)

    rows: list[Dict[str, Any]] = []
    for label in sorted(by_label):
        ordered_ids = sorted(by_label[label])
        rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([seed, label])))
        permutation = rng.permutation(len(ordered_ids))
        n_population = sizes[label]
        for rank, index in enumerate(permutation.tolist(), start=1):
            row: Dict[str, Any] = {
                "site_id": ordered_ids[index],
                "primary_label": label,
                "stratum_size": n_population,
                "stratum_rank": rank,
            }
            for target in requested:
                count = quotas[target][label]
                row[f"in_S{target}"] = rank <= count
                row[f"n_S{target}"] = count
                row[f"pi_S{target}"] = count / n_population
                row[f"weight_S{target}"] = n_population / count
            rows.append(row)
    rows.sort(key=lambda item: item["site_id"])

    selected_by_target: Dict[str, list[str]] = {}
    sample_id_hashes: Dict[str, str] = {}
    previous_ids: set[str] = set()
    for target in requested:
        selected = [row["site_id"] for row in rows if row[f"in_S{target}"]]
        selected_set = set(selected)
        if len(selected) != target or not previous_ids.issubset(selected_set):
            raise RuntimeError("Sample membership count or nesting invariant failed")
        selected_by_target[str(target)] = selected
        sample_id_hashes[str(target)] = hashlib.sha256(
            json.dumps(selected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        previous_ids = selected_set

    return {
        "rows": rows,
        "quotas": quotas,
        "strata_sizes": sizes,
        "selected_ids": selected_by_target,
        "manifest": {
            "sampler_version": VERSION,
            "allocation_algorithm": ALGORITHM,
            "minimum_per_nonempty_stratum": 1,
            "capacity_constraint": "quota_h <= population_N_h",
            "allocation_priority": "N_h/(current_n_h+1), compared by integer cross-products",
            "allocation_tie_break": "smaller primary_label",
            "targets": requested,
            "sampling_seed": seed,
            "rng": "numpy.Generator(PCG64(SeedSequence([sampling_seed, primary_label])))",
            "numpy_version": np.__version__,
            "id_order": "lexicographic exact-string order within each stratum",
            "row_order": "lexicographic exact-string site_id order across eligible population",
            "within_stratum_sampling": "one uniform random permutation; prefixes for all target sizes",
            "inclusion_probability": "n_target_h / N_h",
            "design_weight": "N_h / n_target_h; apply only to selected rows",
            "population_size": len(ids),
            "stratum_count": len(sizes),
            "sample_id_sha256": sample_id_hashes,
            "sample_hash_encoding": "sorted selected ID list, compact ensure_ascii=False JSON, UTF-8",
            "future_data_used": False,
            "forecast_errors_used": False,
            "claim_scope": "defined TRAIN-eligible VEA population; no national representativeness guarantee",
        },
    }
