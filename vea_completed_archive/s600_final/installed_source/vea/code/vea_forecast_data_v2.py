"""Accepted Population adapter. Read-only, signed raw kW; no resampling or refits."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import numpy as np

POPULATION_RUN = "VEA_POPULATION_20261204T230705Z_05836b73"
POPULATION_SIGNATURE = "46aa3a1c424a9ae1def426079f3737155fa2e0e9e3489e9a3c591a34c39c2ffc"
POPULATION_MANIFEST_SHA256 = "61cbab1459b55bfad816b4bfd813c100a5f18ab1eeb5412cf38ec6bbeffe3f38"
SAMPLE_COUNTS = {"S300": [39, 88, 77, 74, 22], "S600": [79, 175, 153, 148, 45]}
SPLITS = {"TRAIN": (0, 4368), "MONITOR": (4368, 5112), "DEV": (5112, 6576), "RESERVED": (6576, 8784)}
HISTORY = 168
HORIZON = 24


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def safe_child(root, relative):
    root = Path(root).resolve()
    s = str(relative)
    if "\\" in s or ":" in s or not s or any(x in ("", ".", "..") for x in s.split("/")):
        raise ValueError("Unsafe manifest path: " + s)
    p = root / s
    if p.resolve().is_relative_to(root) is False or p.is_symlink():
        raise ValueError("Unsafe manifest destination: " + s)
    return p


def mask_digest(ids, origins, valid):
    h = hashlib.sha256(json.dumps(list(map(str, ids)), separators=(",", ":")).encode())
    h.update(np.asarray(origins, dtype="<i8").tobytes())
    h.update(np.asarray(valid, dtype=np.uint8).tobytes())
    return h.hexdigest()


def common_windows(valid_hours, start, end, history=HISTORY, horizon=HORIZON, stride=24):
    """Masks fixed from data, before any model output. No hidden method-dependent drop.

    Multivariate Global models require the full channel panel. An invalid history
    in one channel excludes that origin for ALL methods/models, while invalid
    targets exclude only the corresponding site. Both effects are reported.
    """
    valid_hours = np.asarray(valid_hours, dtype=bool)
    if valid_hours.ndim != 2 or start < history or end > valid_hours.shape[1]:
        raise ValueError("Invalid hourly mask bounds")
    origins = np.arange(start, end - horizon + 1, stride, dtype=np.int64)
    bad = np.concatenate([np.zeros((len(valid_hours), 1), dtype=np.int64),
                          np.cumsum(~valid_hours, axis=1, dtype=np.int64)], axis=1)
    history_ok = (bad[:, origins] - bad[:, origins - history] == 0).T
    target_ok = (bad[:, origins + horizon] - bad[:, origins] == 0).T
    base_valid = history_ok & target_ok
    panel_history_ok = history_ok.all(axis=1)
    common = base_valid & panel_history_ok[:, None]
    return {"origins": origins, "history_ok": history_ok, "target_ok": target_ok,
            "base_valid": base_valid, "panel_history_ok": panel_history_ok, "valid": common,
            "summary": {"candidate_origins": len(origins), "candidate_site_origins": int(base_valid.size),
                        "base_quality_valid_site_origins": int(base_valid.sum()),
                        "invalid_history_site_origins": int((~history_ok).sum()),
                        "invalid_target_site_origins": int((~target_ok).sum()),
                        "incomplete_panel_history_origins": int((~panel_history_ok).sum()),
                        "additional_panel_history_excluded_site_origins": int((base_valid & ~common).sum()),
                        "common_site_origins": int(common.sum()),
                        "common_target_hours": int(common.sum()) * horizon}}


class Population:
    """Use immutable accepted rows with exact manifest pinning; old metadata untouched."""
    def __init__(self, folder, *, verify=True):
        self.folder = Path(folder).resolve()
        if sha256(self.folder / "MANIFEST.json") != POPULATION_MANIFEST_SHA256:
            raise ValueError("Population manifest differs from Master-accepted identity")
        self.manifest = read_json(self.folder / "MANIFEST.json")
        self.summary = read_json(self.folder / "SUMMARY.json")
        complete = read_json(self.folder / "COMPLETE.json")
        if (self.manifest["scientific_signature"] != POPULATION_SIGNATURE or
                self.summary["scientific_signature"] != POPULATION_SIGNATURE or
                complete["manifest_sha256"] != POPULATION_MANIFEST_SHA256 or
                self.summary["run_id"] != POPULATION_RUN or self.summary["status"] != "COMPLETE"):
            raise ValueError("Population completion/signature mismatch")
        entries = self.manifest["files"]
        names = [r["path"].casefold() for r in entries]
        if len(entries) != 57 or len(set(names)) != 57:
            raise ValueError("Population must have 57 distinct accepted manifest files")
        if verify:
            for item in entries:
                p = safe_child(self.folder, item["path"])
                if p.stat().st_size != item["size"] or sha256(p) != item["sha256"]:
                    raise ValueError("Population changed: " + item["path"])
        rows = read_csv(self.folder / "HOURLY_SITE_IDS.csv")
        if [int(r["row_index"]) for r in rows] != list(range(2839)):
            raise ValueError("Hourly ID row order/count invalid")
        self.all_ids = [r["site_id"] for r in rows]
        if len(set(self.all_ids)) != 2839:
            raise ValueError("Duplicate hourly IDs")
        self.index = {v: i for i, v in enumerate(self.all_ids)}
        self.labels = {r["site_id"]: int(r["spectral_nn_k05"]) for r in read_csv(self.folder / "CLUSTER_ASSIGNMENTS.csv")}
        if len(self.labels) != 2835 or set(self.labels.values()) != set(range(5)):
            raise ValueError("Accepted Spectral population mismatch")
        self.membership = {r["site_id"]: r for r in read_csv(self.folder / "SAMPLE_MEMBERSHIP.csv")}
        self.kw = np.load(self.folder / "arrays/hourly_kw.npy", mmap_mode="r", allow_pickle=False)
        self.valid = np.load(self.folder / "arrays/hourly_valid_nonnegative.npy", mmap_mode="r", allow_pickle=False)
        self.observed = np.load(self.folder / "arrays/hourly_observed.npy", mmap_mode="r", allow_pickle=False)
        if any(x.shape != (2839, 8784) for x in (self.kw, self.valid, self.observed)):
            raise ValueError("Hourly shape must be [2839,8784]")
        if self.kw.dtype != np.float64 or self.valid.dtype != np.bool_ or self.observed.dtype != np.bool_:
            raise ValueError("Unexpected array dtype")
        time_rows = read_csv(self.folder / "HOURLY_TIME_AXIS.csv")
        expected = np.datetime64("2016-01-01T00", "h") + np.arange(8784).astype("timedelta64[h]")
        actual = np.array([r["nominal_start"] for r in time_rows], dtype="datetime64[h]")
        if len(actual) != 8784 or not np.array_equal(actual, expected):
            raise ValueError("Nominal time axis mismatch")
        self.time_axis = expected
        self.samples = {}
        for sample, counts in SAMPLE_COUNTS.items():
            ids = [r["site_id"] for r in read_csv(self.folder / (sample + "_IDS.csv"))]
            if len(ids) != int(sample[1:]) or len(ids) != len(set(ids)) or ids != sorted(ids):
                raise ValueError("Sample ID uniqueness/order/count mismatch: " + sample)
            if not set(ids).issubset(self.labels):
                raise ValueError("Sample outside accepted TRAIN cohort")
            labels = np.array([self.labels[s] for s in ids], dtype=np.int64)
            if np.bincount(labels, minlength=5).tolist() != counts:
                raise ValueError("Frozen sample label counts changed")
            weights = np.array([float(self.membership[s]["weight_" + sample]) for s in ids])
            if not np.isclose(weights.sum(), 2835) or not (weights > 0).all():
                raise ValueError("Sample design weights invalid")
            self.samples[sample] = {"ids": ids, "rows": np.array([self.index[s] for s in ids]),
                                    "clusters": labels, "weights": weights}
        if not set(self.samples["S300"]["ids"]).issubset(self.samples["S600"]["ids"]):
            raise ValueError("Samples are not nested")
        self.provenance = {"run_id": POPULATION_RUN, "directory_on_this_host": str(self.folder),
                           "scientific_signature": POPULATION_SIGNATURE,
                           "manifest_sha256": POPULATION_MANIFEST_SHA256, "files_verified": 57 if verify else None,
                           "raw_csv_rescanned": False, "old_summary_modified": False,
                           "unit": "kW", "hourly_aggregation": "mean_of_four_raw_quarterhours"}

    def sample(self, name):
        if name not in self.samples:
            raise ValueError("Select one frozen S300/S600 sample")
        return self.samples[name]

    def training_data(self, name, cluster=None):
        s = self.sample(name)
        keep = np.ones(len(s["ids"]), dtype=bool) if cluster is None else s["clusters"] == int(cluster)
        ids = [x for x, k in zip(s["ids"], keep) if k]
        values = np.asarray(self.kw[s["rows"][keep], :SPLITS["MONITOR"][1]], dtype=np.float64)
        valid = np.asarray(self.valid[s["rows"][keep], :SPLITS["MONITOR"][1]], dtype=bool)
        if not valid.all() or not np.isfinite(values).all():
            raise ValueError("TRAIN/MONITOR contains invalid histories; no implicit imputation is permitted")
        return ids, values, valid

    def keys(self, name, split, *, short_dev=False):
        if split not in ("DEV", "RESERVED", "MONITOR"):
            raise ValueError("Only explicit evaluation roles supported")
        s = self.sample(name)
        start, end = SPLITS[split]
        if short_dev and split == "DEV":
            end = start + 7 * 24
        k = common_windows(np.asarray(self.valid[s["rows"], :end]), start, end)
        k["ids"] = s["ids"]
        k["clusters"] = s["clusters"]
        k["weights"] = s["weights"]
        k["datetimes"] = self.time_axis[k["origins"]]
        k["digest"] = mask_digest(s["ids"], k["origins"], k["valid"])
        k["summary"].update({"sample": name, "split": split, "short_dev": short_dev,
                              "key_digest": k["digest"], "zero_is_observed": True,
                              "imputation": "NONE", "multivariate_shared_panel_history_gate": True})
        return k

    def histories(self, name, keys, cluster=None):
        s = self.sample(name)
        keep = np.ones(len(s["ids"]), dtype=bool) if cluster is None else s["clusters"] == int(cluster)
        good_origins = np.flatnonzero(keys["panel_history_ok"])
        indices = keys["origins"][good_origins]
        rows = s["rows"][keep]
        histories = np.stack([self.kw[rows, o-HISTORY:o] for o in indices], axis=0) if len(indices) else np.empty((0,len(rows),HISTORY))
        if not np.isfinite(histories).all() or (histories < 0).any():
            raise ValueError("Invalid model input passed shared panel history gate")
        return good_origins, np.asarray(histories, dtype=np.float64), keep

    def targets(self, name, keys, *, authorized_role):
        if authorized_role != keys["summary"]["split"]:
            raise ValueError("Target access role mismatch")
        s = self.sample(name)
        return np.stack([self.kw[s["rows"], o:o+HORIZON] for o in keys["origins"]], axis=0)

    def naive(self, name, keys, season):
        if season not in (24, 168):
            raise ValueError("Only approved 24h/168h seasonal naive")
        s = self.sample(name)
        result = np.full((len(keys["origins"]), len(s["ids"]), HORIZON), np.nan)
        for j, o in enumerate(keys["origins"]):
            if keys["panel_history_ok"][j]:
                result[j] = self.kw[s["rows"], o-season:o-season+HORIZON]
        return result
