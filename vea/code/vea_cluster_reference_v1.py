"""VEA clustering reference derived from the supplied JEET implementation.

Scientific authority: frozen Methods 3.4 and Supplement S3.
Implementation evidence: source members named in SOURCE_PROVENANCE below.
No sklearn-extra or time-warping substitute is used.

Unchanged function bodies: row_z_normalize, pc1_vector,
_kmedoids_plus_plus, kmedoids_alternate. The three fit branches retain the
original explicit sklearn parameters. Canonicalization replaces only the
pandas DataFrame return with a list of dictionaries. ARI selection replaces
its pandas result container with ordinary lists/dicts; the formula and exact
tie rule are unchanged. W168 construction below is a NumPy implementation of
the original SQL/Pandas mean-of-weekday-hour-means formula.

Caller responsibilities: pass TRAIN-only hourly observations to W168; apply
its separately documented eligibility rules; use the project's versioned
runtime. Same code/seed does not promise bitwise equality across environments.
"""
from __future__ import annotations

from itertools import combinations
from typing import Any
import time

import numpy as np
from sklearn.cluster import KMeans, SpectralClustering
from sklearn.decomposition import PCA
from sklearn.metrics import adjusted_rand_score, pairwise_distances

SOURCE_PROVENANCE = {'archive_name': '25-jeet_final_20260903_v2.zip', 'archive_sha256': '187a92e21b4d0b7a0fc7aa6a868a5d160f5eee20bba41a57c3e5aa418821fbfe', 'source_member': 'src/jeet_final/k5_partition_bank.py', 'source_member_sha256': '408a1572ade3a3909f169e8b08e6959ca429f2ce14b5b4d6e0dc9925ce3b2987', 'w168_source_member': 'src/jeet_final/w168_cluster_profiles.py', 'w168_source_member_sha256': '672bae3e76ffcb19388b1d3b0809a95eee41f0cba3633a02889652724df82280', 'config_member': 'config/stage06e_k5_partition_bank.json', 'config_member_sha256': 'c9fb13fb67c9a69d49082b96a32b1e50a326db8c81778ef23ab857556a2c5479', 'verbatim_function_source_sha256': {'row_z_normalize': 'd6f0a5b85e0f962ba4f6dbb4f3d4fcaa50e67f67d360efa8fd27db139f04e543', 'pc1_vector': 'a78f7d3e48da6febc4b25ff492b902b2eeebe8df67dd55962bef810d8e64dab5', '_kmedoids_plus_plus': '139f6be0aa433d5e6021f3f946bcfa71e8cd14e6b9b9756da4972d0fd796b6bd', 'kmedoids_alternate': '1ee3e0d27d9663df08dd4679ecc99fa7db7d76a314c1c12f6b0f7cf91cb26b17'}, 'original_random_seeds': [42, 123, 777, 2024, 2025], 'original_method_settings': {'spectral_nn': {'enabled': True, 'family': 'graph', 'n_neighbors': 20, 'assign_labels': 'kmeans', 'n_init': 20}, 'z_kmeans': {'enabled': True, 'family': 'shape_no_shift', 'n_init': 50, 'max_iter': 1000}, 'kmedoids_correlation': {'enabled': True, 'family': 'robust_distance', 'n_init': 5, 'max_iter': 100}}}

def row_z_normalize(x: np.ndarray) -> np.ndarray:
    mean = x.mean(axis=1, keepdims=True)
    std = x.std(axis=1, keepdims=True)
    return (x - mean) / np.where(std < 1e-12, 1.0, std)


def pc1_vector(x: np.ndarray) -> np.ndarray:
    return PCA(n_components=1, random_state=0).fit(x).components_[0]


def _kmedoids_plus_plus(distance: np.ndarray, k: int, rng: np.random.Generator) -> np.ndarray:
    n = distance.shape[0]
    medoids = [int(rng.integers(0, n))]
    while len(medoids) < k:
        nearest = distance[:, medoids].min(axis=1)
        nearest[medoids] = 0.0
        weights = nearest ** 2
        total = weights.sum()
        if total <= 0:
            candidates = [i for i in range(n) if i not in medoids]
            medoids.append(int(rng.choice(candidates)))
        else:
            medoids.append(int(rng.choice(n, p=weights / total)))
        medoids = list(dict.fromkeys(medoids))
    return np.asarray(medoids, dtype=int)


def kmedoids_alternate(
    x: np.ndarray,
    k: int,
    seed: int,
    n_init: int,
    max_iter: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    distance = pairwise_distances(x, metric="correlation")
    distance = np.nan_to_num(distance, nan=0.0, posinf=2.0, neginf=0.0)
    best = None
    for init in range(n_init):
        rng = np.random.default_rng(seed + init * 7919)
        medoids = _kmedoids_plus_plus(distance, k, rng)
        for iteration in range(max_iter):
            labels = np.argmin(distance[:, medoids], axis=1)
            new_medoids = medoids.copy()
            for cluster in range(k):
                members = np.flatnonzero(labels == cluster)
                if len(members) == 0:
                    nearest = distance[:, medoids].min(axis=1)
                    replacement = int(np.argmax(nearest))
                    new_medoids[cluster] = replacement
                else:
                    intra = distance[np.ix_(members, members)]
                    new_medoids[cluster] = int(members[np.argmin(intra.sum(axis=1))])
            new_medoids = np.asarray(new_medoids, dtype=int)
            if np.array_equal(new_medoids, medoids):
                break
            medoids = new_medoids
        labels = np.argmin(distance[:, medoids], axis=1)
        objective = float(distance[np.arange(len(x)), medoids[labels]].sum())
        candidate = {
            "labels": labels,
            "medoids": medoids,
            "objective": objective,
            "n_iter": iteration + 1,
        }
        if best is None or objective < best["objective"]:
            best = candidate
    assert best is not None
    return np.asarray(best["labels"], dtype=int), {
        "objective_name": "correlation_medoid_distance_sum",
        "objective_value": float(best["objective"]),
        "medoid_indices": np.asarray(best["medoids"], dtype=int).tolist(),
        "n_iter": int(best["n_iter"]),
    }


def canonicalize_labels(
    labels: np.ndarray, x: np.ndarray, vector: np.ndarray
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Original PC1/size/old-label sort; only the return container changed."""
    labels = np.asarray(labels, dtype=int)
    records = []
    for old in np.unique(labels):
        mask = labels == old
        center = x[mask].mean(axis=0)
        records.append({
            "old_label": int(old), "size": int(mask.sum()),
            "score": float(center @ vector),
        })
    records.sort(key=lambda r: (r["score"], -r["size"], r["old_label"]))
    mapping = {row["old_label"]: new for new, row in enumerate(records)}
    out = np.asarray([mapping[int(v)] for v in labels], dtype=int)
    return out, [
        {"old_label": row["old_label"], "cluster_id": mapping[row["old_label"]],
         "size": row["size"], "pc1_centroid_score": row["score"]}
        for row in records
    ]


def fit_partition(method: str, x: np.ndarray, seed: int, k: int = 5) -> dict[str, Any]:
    """Fit one original JEET partition with the fixed supplied settings.

    method is spectral_nn, z_kmeans or kmedoids_correlation; the corresponding
    _k05 identifier is accepted when k=5. No metrics or confidence columns are
    computed here because they do not determine membership.
    """
    if method.endswith("_k05") and k == 5:
        method = method[:-4]
    x = np.asarray(x, dtype=np.float64)
    if x.ndim != 2 or x.shape[1] != 168 or not np.isfinite(x).all():
        raise ValueError("Expected a finite n-by-168 W168 matrix")
    if not 1 < k <= len(x):
        raise ValueError("Require 1 < k <= population size")
    if method == "spectral_nn" and len(x) < 20:
        raise ValueError("Original spectral n_neighbors=20 requires at least 20 rows")
    start = time.perf_counter()
    extras: dict[str, Any] = {}
    if method == "spectral_nn":
        model = SpectralClustering(
            n_clusters=k, affinity="nearest_neighbors", n_neighbors=20,
            assign_labels="kmeans", n_init=20, random_state=seed,
        )
        labels = model.fit_predict(x)
    elif method == "z_kmeans":
        fit_space = row_z_normalize(x)
        model = KMeans(
            n_clusters=k, random_state=seed, n_init=50,
            max_iter=1000, algorithm="lloyd",
        )
        labels = model.fit_predict(fit_space)
        extras = {"objective_name": "z_kmeans_inertia",
                  "objective_value": float(model.inertia_), "n_iter": int(model.n_iter_)}
    elif method == "kmedoids_correlation":
        labels, extras = kmedoids_alternate(x, k=k, seed=seed, n_init=5, max_iter=100)
    else:
        raise ValueError("Unsupported JEET partition: " + method)
    canonical, mapping = canonicalize_labels(labels, x, pc1_vector(x))
    # Original medoid_indices follow the algorithm's old-label ordering.
    # Preserve them and additionally expose the canonical-cluster mapping.
    if "medoid_indices" in extras:
        extras["medoid_index_by_canonical_cluster"] = {
            int(row["cluster_id"]): int(extras["medoid_indices"][row["old_label"]])
            for row in mapping
        }
    return {"labels": canonical, "mapping": mapping,
            "fit_seconds": float(time.perf_counter() - start), "extras": extras}


def seed_pairwise_stability(assignments: dict[int, np.ndarray]) -> dict[str, Any]:
    """Original pairwise ARI selection, with exact smaller-seed tie breaking."""
    if not assignments:
        raise ValueError("At least one seed assignment is required")
    seeds = sorted(assignments)
    lengths = {len(np.asarray(v)) for v in assignments.values()}
    if len(lengths) != 1:
        raise ValueError("Seed assignments must share identical ID order and size")
    rows = [
        {"seed_a": int(a), "seed_b": int(b),
         "ari": float(adjusted_rand_score(assignments[a], assignments[b]))}
        for a, b in combinations(seeds, 2)
    ]
    means = {
        seed: float(np.mean([
            adjusted_rand_score(assignments[seed], assignments[other])
            for other in seeds if other != seed
        ])) if len(seeds) > 1 else 1.0
        for seed in seeds
    }
    representative = max(seeds, key=lambda s: (means[s], -s))
    return {"representative_seed": int(representative), "pairwise": rows,
            "mean_ari_by_seed": {int(s): means[s] for s in seeds},
            "mean_seed_ari": float(np.mean([r["ari"] for r in rows])) if rows else 1.0,
            "minimum_seed_ari": float(min(r["ari"] for r in rows)) if rows else 1.0,
            "representative_mean_ari": float(means[representative])}


def w168_from_hourly(
    train_hourly: np.ndarray, weekday_hour_slots: np.ndarray,
    minimum_observations_per_slot: int = 1,
    reject_negative_slot_means: bool = True,
) -> dict[str, Any]:
    """Construct TRAIN W168 using weekday*24+hour, with Monday=0.

    The caller must slice TRAIN before calling. Observed finite hourly loads
    are averaged within each slot. The denominator is the equal-weight mean
    of the 168 slot means, not the mean of all hours. Missing slots remain NaN;
    zero loads remain observed values. No interpolation or scaling is added.
    This function does not apply site-level negative-value eligibility rules.
    """
    values = np.asarray(train_hourly, dtype=np.float64)
    slots_raw = np.asarray(weekday_hour_slots)
    if values.ndim != 1 or slots_raw.ndim != 1 or len(values) != len(slots_raw):
        raise ValueError("TRAIN hourly values and slots must be matching vectors")
    if not np.issubdtype(slots_raw.dtype, np.integer):
        raise ValueError("weekday-hour slots must be integer indices")
    slots = slots_raw.astype(np.int64, copy=False)
    if np.any(slots < 0) or np.any(slots > 167):
        raise ValueError("weekday-hour slots must lie in 0..167")
    if minimum_observations_per_slot < 1:
        raise ValueError("Minimum observations must be positive")
    finite = np.isfinite(values)
    counts = np.bincount(slots[finite], minlength=168)
    totals = np.bincount(slots[finite], weights=values[finite], minlength=168)
    slot_means = np.full(168, np.nan, dtype=np.float64)
    np.divide(totals, counts, out=slot_means, where=counts > 0)
    denominator = float(np.mean(slot_means))
    slot_ready = np.isfinite(slot_means) & (counts >= minimum_observations_per_slot)
    if reject_negative_slot_means:
        slot_ready &= slot_means >= 0.0
    normalized = np.full(168, np.nan, dtype=np.float64)
    if np.isfinite(denominator) and denominator > 0.0:
        normalized = slot_means / denominator
    ready = bool(slot_ready.all() and np.isfinite(denominator)
                 and denominator > 0.0 and np.isfinite(normalized).all())
    return {"slot_means": slot_means, "slot_counts": counts,
            "w168": normalized, "profile_scale_mean_168_slots": denominator,
            "profile_ready": ready, "observed_profile_slots": int(slot_ready.sum()),
            "minimum_slot_observations": int(counts.min()),
            "nonfinite_hourly_count": int((~finite).sum())}
