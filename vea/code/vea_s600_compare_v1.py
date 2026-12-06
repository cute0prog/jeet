"""Read-only cached-prediction comparison of the approved nested VEA S300/S600.

This module does not import a training backend and never trains, predicts, selects
coefficients, or writes either source run's existing files. The caller owns the
VEA workspace lock. Output is a separate, immutable comparison attempt. Metrics
and seed aggregation are delegated to the original frozen V2 science module.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import traceback
import uuid

import numpy as np

import vea_forecast_data_v2 as data
import vea_forecast_science_v2 as science

VERSION = "1.0.0"
S300_SIGNATURE = "a9aa28b88f0aba3898edb42ac71852600ddb5dc6222cd8a027f7d144b6d03a0c"
MODELS = ["dlinear", "nlinear", "tide", "tsmixer", "itransformer", "patchtst", "nbeats", "nhits"]
SEEDS = [42, 123, 777]
METHODS = ["global", "scratch", "full_ft_raw", "full_ft_fixed", "full_ft_hierarchical",
           "l2sp_raw", "l2sp_fixed", "l2sp_hierarchical", "seasonal_naive24h", "seasonal_naive168h"]
GROUPS = ("A_S600_ALL", "B_S600_ORIGINAL300_COMMON", "C_S600_ADDITIONAL300", "D_S300_COMMON")


class ComparisonError(RuntimeError):
    pass


def utc():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(science.json_safe(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def object_sha(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp." + uuid.uuid4().hex)
    tmp.write_text(json.dumps(science.json_safe(value), ensure_ascii=False, indent=2,
                             allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _csv(path, rows, fieldnames=None):
    rows = list(rows)
    fields = list(fieldnames or dict.fromkeys(k for row in rows for k in row))
    if not fields:
        raise ComparisonError("Empty CSV requires explicit field names")
    with CsvStream(path, fields) as writer:
        writer.write(rows)


class CsvStream:
    """One stream per artifact, with UTF-8 BOM for the user's Windows tools."""
    def __init__(self, path, fields=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = None
        self.writer = None
        self.fields = fields
        self.count = 0

    def __enter__(self):
        op = gzip.open if self.path.name.endswith(".gz") else open
        self.handle = op(self.path, "wt", encoding="utf-8-sig", newline="")
        if self.fields:
            self.writer = csv.DictWriter(self.handle, fieldnames=self.fields, extrasaction="raise")
            self.writer.writeheader()
        return self

    def write(self, rows):
        rows = list(rows)
        if not rows:
            return
        if self.writer is None:
            self.fields = list(dict.fromkeys(k for row in rows for k in row))
            self.writer = csv.DictWriter(self.handle, fieldnames=self.fields, extrasaction="raise")
            self.writer.writeheader()
        for row in rows:
            self.writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                                  for k, v in science.json_safe(row).items()})
        self.count += len(rows)

    def ensure_fields(self, fields):
        """Preserve the scientific schema even when an exception table is empty."""
        if self.writer is None:
            self.fields = list(fields)
            self.writer = csv.DictWriter(self.handle, fieldnames=self.fields, extrasaction="raise")
            self.writer.writeheader()

    def __exit__(self, *args):
        self.handle.close()


def _record(path, root):
    path = Path(path)
    return {"path": path.relative_to(root).as_posix(), "size": path.stat().st_size,
            "sha256": data.sha256(path)}


def _verify_records(root, records):
    seen = set()
    for item in records:
        name = item["path"]
        if name.casefold() in seen:
            raise ComparisonError("Duplicate artifact path: " + name)
        seen.add(name.casefold())
        path = data.safe_child(root, name)
        if not path.is_file():
            raise ComparisonError("Required cached artifact is missing: " + str(path))
        if path.stat().st_size != item["size"] or data.sha256(path) != item["sha256"]:
            raise ComparisonError("Changed cached artifact: " + str(path))


def preflight_cache_inventory(s300_dir):
    """Availability only, suitable before S600 training; no predictions consumed."""
    folder = Path(s300_dir).resolve()
    c = data.read_json(folder / "RUN_CONTRACT.json")
    if c.get("experiment_signature") != S300_SIGNATURE or c.get("sample") != "S300":
        raise ComparisonError("Wrong accepted S300 run")
    missing = []
    for job in c["jobs"]:
        for relative in ("predictions/RESERVED/" + job["job_id"] + ".npz",
                         "reserved_jobs/" + job["job_id"] + ".json",
                         "jobs/" + job["job_id"] + "/DONE.json"):
            if not data.safe_child(folder, relative).is_file():
                missing.append(relative)
    return {"status": "PASS" if not missing else "MISSING_CACHE", "checks_are_availability_only": True,
            "required_prediction_files": len(c["jobs"]), "missing": missing,
            "no_S300_training_or_prediction_started": True}


def _contract(folder):
    c = data.read_json(folder / "RUN_CONTRACT.json")
    identity = data.read_json(folder / "RUN_CONTRACT_IDENTITY.json")
    if data.sha256(folder / "RUN_CONTRACT.json") != identity["sha256"]:
        raise ComparisonError("Contract bytes changed: " + str(folder))
    if (object_sha({k: v for k, v in c.items() if k != "experiment_signature"}) != c["experiment_signature"]
            or identity["experiment_signature"] != c["experiment_signature"]):
        raise ComparisonError("Contract signature mismatch")
    if data.sha256(folder / "INPUT_AND_KEYS_MANIFEST.json") != identity["input_and_keys_manifest_sha256"]:
        raise ComparisonError("Frozen input/key manifest changed")
    _verify_records(folder, data.read_json(folder / "INPUT_AND_KEYS_MANIFEST.json")["files"])
    for name in ("DEV_COMPLETE.json", "RESERVED_COMPLETE.json"):
        seal = data.read_json(folder / name)
        if seal["experiment_signature"] != c["experiment_signature"]:
            raise ComparisonError("Completion seal belongs to another run")
        _verify_records(folder, seal["artifacts"])
        if seal["calibration_sha256"] != data.sha256(folder / "CALIBRATION.json"):
            raise ComparisonError("Calibration identity is not frozen")
    started = data.read_json(folder / "RESERVED_STARTED.json")
    if (started["dev_seal_sha256"] != data.sha256(folder / "DEV_COMPLETE.json")
            or started["calibration_sha256"] != data.sha256(folder / "CALIBRATION.json")
            or started["experiment_signature"] != c["experiment_signature"]):
        raise ComparisonError("RESERVED did not use the preserved DEV seal")
    return c


def _validate_contract_pair(c300, c600, population):
    if c300["experiment_signature"] != S300_SIGNATURE:
        raise ComparisonError("S300 is not the accepted base run")
    if c300["sample"] != "S300" or c600["sample"] != "S600":
        raise ComparisonError("Expected original S300 and separate S600")
    if c300["experiment_signature"] == c600["experiment_signature"]:
        raise ComparisonError("Expansion must have its own run identity")
    fixed = ("history", "horizon", "origin_stride", "unit", "partition", "cluster_seed",
             "population_manifest_sha256", "population_signature", "models", "seeds", "clusters",
             "model_settings", "training_policy", "mask_policy", "short_dev", "source_hashes", "methods")
    for name in fixed:
        if c300[name] != c600[name]:
            raise ComparisonError("S600 changed the approved fixed scientific specification: " + name)
    for c in (c300, c600):
        if (c["stage"] != "main" or c["models"] != MODELS or c["seeds"] != SEEDS
                or c["clusters"] != list(range(5)) or len(c["jobs"]) != 384
                or c["methods"] != METHODS or c["short_dev"] or c["horizon"] != 24):
            raise ComparisonError("Comparison requires the complete approved main matrix")
        s = population.sample(c["sample"])
        if (c["site_ids"] != s["ids"] or c["site_clusters"] != s["clusters"].tolist()
                or c["weights"] != s["weights"].tolist()):
            raise ComparisonError("Run sample differs from accepted Population")
    for module in (data, science):
        path = Path(module.__file__)
        if c300["source_hashes"].get(path.name) != data.sha256(path):
            raise ComparisonError("Original frozen science/data source is required: " + path.name)


def _keys(folder, contract, pop):
    keys = pop.keys(contract["sample"], "RESERVED", short_dev=False)
    if data.read_json(folder / "keys/RESERVED_support.json") != keys["summary"]:
        raise ComparisonError("Population mask differs from frozen support")
    with np.load(folder / "keys/RESERVED_keys.npz", allow_pickle=False) as saved:
        for field in ("origins", "valid", "history_ok", "target_ok", "panel_history_ok"):
            if not np.array_equal(saved[field], keys[field]):
                raise ComparisonError("Frozen RESERVED key array differs: " + field)
        if saved["site_ids"].tolist() != keys["ids"]:
            raise ComparisonError("Frozen key ID order changed")
    return keys


def exact_target_identity(ids, origins, valid, targets):
    """Canonical key and finite target bytes; invalid targets are not recoded."""
    ids = list(map(str, ids))
    origins = np.asarray(origins, dtype=np.int64)
    mask = np.asarray(valid, dtype=bool)
    values = np.asarray(targets, dtype=np.float64)
    if values.ndim != 3 or values.shape[:2] != mask.shape or mask.shape != (len(origins), len(ids)):
        raise ComparisonError("Target identity axes do not match")
    if len(set(ids)) != len(ids) or len(origins) == 0 or np.any(np.diff(origins) <= 0):
        raise ComparisonError("Duplicate or unordered comparison keys")
    if not np.isfinite(values[mask]).all():
        raise ComparisonError("Nonfinite target on a declared common key")
    key = hashlib.sha256(b"JEET_VEA_S600_EXACT_KEYS_V1\0")
    key.update(canonical(ids))
    key.update(np.asarray(origins, dtype="<i8").tobytes())
    key.update(int(values.shape[2]).to_bytes(4, "little"))
    key.update(np.asarray(mask, dtype=np.uint8, order="C").tobytes())
    h = hashlib.sha256(b"JEET_VEA_S600_EXACT_TARGETS_V1\0")
    h.update(key.digest())
    h.update(np.asarray(values[mask], dtype="<f8", order="C").tobytes())
    return {"key_sha256": key.hexdigest(), "target_sha256": h.hexdigest(),
            "site_count": len(ids), "candidate_origins": len(origins), "horizon": values.shape[2],
            "valid_site_origins": int(mask.sum()), "valid_target_hours": int(mask.sum()) * values.shape[2],
            "target_encoding": "finite common targets, origin/site/horizon C order, little-endian float64",
            "unit": "kW"}


def make_groups(keys300, keys600, truth300, truth600):
    """Determine evaluation masks only from frozen quality keys, never errors."""
    old_ids, new_ids = list(keys300["ids"]), list(keys600["ids"])
    if not set(old_ids) < set(new_ids):
        raise ComparisonError("Expected a strict nested cohort expansion")
    if not np.array_equal(keys300["origins"], keys600["origins"]):
        raise ComparisonError("Both runs must retain the same declared RESERVED origin axis")
    if not np.array_equal(keys300["datetimes"], keys600["datetimes"]):
        raise ComparisonError("Origin timestamps differ across runs")
    new_index = {uid: i for i, uid in enumerate(new_ids)}
    old_in_new = np.array([new_index[uid] for uid in old_ids], dtype=np.int64)
    additional = np.array([i for i, uid in enumerate(new_ids) if uid not in set(old_ids)], dtype=np.int64)
    oldmask = np.asarray(keys300["valid"], dtype=bool)
    newmask = np.asarray(keys600["valid"], dtype=bool)
    if np.any(newmask[:, old_in_new] & ~oldmask):
        raise ComparisonError("S600 has valid original-site keys absent in S300; inspect mask/lineage")
    common = oldmask & newmask[:, old_in_new]
    oldidentity = exact_target_identity(old_ids, keys300["origins"], common, truth300)
    newidentity = exact_target_identity(old_ids, keys600["origins"], common, truth600[:, old_in_new, :])
    if oldidentity != newidentity:
        raise ComparisonError("Exact common target bytes differ between S300 and S600")
    def group(name, training_sample, ids, indices, keys, mask, truth):
        return {"name": name, "training_sample": training_sample, "ids": ids, "indices": indices,
                "origins": np.asarray(keys["origins"]), "datetimes": np.asarray(keys["datetimes"]),
                "valid": mask, "truth": truth, "clusters": np.asarray(keys["clusters"])[indices],
                "weights": np.asarray(keys["weights"])[indices],
                "identity": exact_target_identity(ids, keys["origins"], mask, truth)}
    groups = {
        GROUPS[0]: group(GROUPS[0], "S600", new_ids, np.arange(len(new_ids)), keys600, newmask, truth600),
        GROUPS[1]: group(GROUPS[1], "S600", old_ids, old_in_new, keys600, common, truth600[:, old_in_new, :]),
        GROUPS[2]: group(GROUPS[2], "S600", [new_ids[i] for i in additional], additional, keys600,
                         newmask[:, additional], truth600[:, additional, :]),
        GROUPS[3]: group(GROUPS[3], "S300", old_ids, np.arange(len(old_ids)), keys300, common, truth300),
    }
    return groups


class CachedRun:
    """Every prediction is checked against its sealed receipt and quality mask."""
    def __init__(self, folder, contract, keys):
        self.folder = Path(folder)
        self.c = contract
        self.keys = keys
        self.calibration = data.read_json(self.folder / "CALIBRATION.json")
        cal = self.calibration
        if (cal["experiment_signature"] != contract["experiment_signature"] or cal["source_role"] != "DEV"
                or cal["technical"] or cal["seeds"] != contract["seeds"] or len(cal["records"]) != 80):
            raise ComparisonError("A complete frozen 80-cell DEV calibration is required")
        self.cal = {(r["model"], int(r["cluster"]), r["method"]): r for r in cal["records"]}
        required = {(m, cl, method) for m in contract["models"] for cl in contract["clusters"]
                    for method in ("full_ft", "l2sp")}
        if set(self.cal) != required or len(self.cal) != len(cal["records"]):
            raise ComparisonError("Missing or duplicate calibration cells")
        for r in self.cal.values():
            for field in ("lambda_fixed", "lambda_hierarchical"):
                if not math.isfinite(float(r[field])) or not 0 <= float(r[field]) <= 1:
                    raise ComparisonError("Invalid frozen shrinkage coefficient")
        self.jobs = {(j["model"], j["seed"], j["method"], j["cluster"]): j for j in contract["jobs"]}
        if len(self.jobs) != len(contract["jobs"]):
            raise ComparisonError("Duplicate job key")
        self.loaded = {}
        self.coverage = []

    def load(self, model, seed, method, cluster=None):
        job = self.jobs[(model, seed, method, cluster)]
        done = data.read_json(self.folder / "jobs" / job["job_id"] / "DONE.json")
        if (done["job"] != job or done["experiment_signature"] != self.c["experiment_signature"]
                or done["status"] not in ("COMPLETE", "FALLBACK_GLOBAL")):
            raise ComparisonError("Invalid source job completion")
        keep = np.ones(len(self.keys["ids"]), dtype=bool) if cluster is None else self.keys["clusters"] == cluster
        ids = [uid for uid, k in zip(self.keys["ids"], keep) if k]
        receipt = data.read_json(self.folder / "reserved_jobs" / (job["job_id"] + ".json"))
        relative = "predictions/RESERVED/" + job["job_id"] + ".npz"
        if (receipt["status"] != "COMPLETE" or receipt["job"] != job
                or receipt["experiment_signature"] != self.c["experiment_signature"]
                or len(receipt["artifacts"]) != 1 or receipt["artifacts"][0]["path"] != relative):
            raise ComparisonError("Wrong prediction receipt")
        record = receipt["artifacts"][0]
        path = data.safe_child(self.folder, relative)
        if not path.is_file():
            raise ComparisonError("Required exact-origin prediction cache is absent: " + str(path))
        blob = path.read_bytes()
        if len(blob) != record["size"] or hashlib.sha256(blob).hexdigest() != record["sha256"]:
            raise ComparisonError("Cached prediction hash differs from its sealed receipt: " + relative)
        with np.load(io.BytesIO(blob), allow_pickle=False) as saved:
            if (str(saved["experiment_signature"].item()) != self.c["experiment_signature"]
                    or saved["site_ids"].tolist() != ids
                    or not np.array_equal(saved["origins"], self.keys["origins"])
                    or not np.array_equal(saved["common_valid"], self.keys["valid"][:, keep])):
                raise ComparisonError("Prediction site/origin/common-mask identity mismatch: " + relative)
            pred = np.asarray(saved["prediction_kw"], dtype=np.float64)
        if pred.shape != (len(self.keys["origins"]), len(ids), self.c["horizon"]):
            raise ComparisonError("Wrong cached prediction axes")
        if not np.isfinite(pred[self.keys["valid"][:, keep]]).all():
            raise ComparisonError("Nonfinite prediction on a frozen key; no dropping is permitted")
        fit = done["fit"]
        expected_n = 0 if done["status"] == "FALLBACK_GLOBAL" else len(ids)
        if int(fit["n_training_sites"]) != expected_n:
            raise ComparisonError("Actual fitted participant count differs from explicit fallback policy")
        if done["status"] == "FALLBACK_GLOBAL" and int(fit["actual_steps"]) != 0:
            raise ComparisonError("Fallback cannot be counted as a successful fit")
        self.loaded[job["job_id"]] = record
        self.coverage.append({"sample": self.c["sample"], "model": model, "seed": seed, "method": method,
                              "cluster": "GLOBAL" if cluster is None else cluster, "job_id": job["job_id"],
                              "status": done["status"], "planned_target_sites": len(ids),
                              "actual_training_sites": int(fit["n_training_sites"]),
                              "actual_steps": int(fit["actual_steps"]),
                              "fallback_is_successful_fit": False})
        return pred, done


def _add_site_gains(rows):
    global_ = {(r["model"], r["seed"], r["site_id"], r["month"]): r for r in rows if r["method"] == "global"}
    for row in rows:
        gm = global_[(row["model"], row["seed"], row["site_id"], row["month"])]["mae"]
        row["global_mae"] = gm
        row["gain_pct"] = science.relative_gain(gm, row["mae"])
        row["absolute_mae_improvement_kw"] = gm - row["mae"] if gm is not None and row["mae"] is not None else None


def _enrich_summary(summary, rows):
    summaries = summary["summaries"] + summary["seed_summaries"]
    means = summary["site_seed_means"]
    globals_ = {(r["model"], r["split"], r["month"], r["cluster"], r["seed_scope"]): r
                for r in summaries if r["method"] == "global"}
    grouped = defaultdict(list)
    for sequence, seeded in ((means, False), (rows, True)):
        for r in sequence:
            stem = (r["model"], r["method"], r["month"], str(r["seed"]) if seeded else "mean_of_declared_seeds")
            grouped[(*stem, "ALL")].append(r)
            grouped[(*stem, str(r["cluster"]))].append(r)
    for target in summaries:
        selected = grouped[(target["model"], target["method"], target["month"], target["seed_scope"], target["cluster"])]
        gains = np.asarray([r["gain_pct"] for r in selected if r.get("gain_pct") is not None], dtype=float)
        target.update(n_improved_sites=int(np.sum(gains > 0)), n_tie_sites=int(np.sum(gains == 0)),
                      n_negative_sites=int(np.sum(gains < 0)), n_severe_sites=int(np.sum(gains <= -5)),
                      tie_rate=float(np.mean(gains == 0)) if len(gains) else None)
        glob = globals_[(target["model"], target["split"], target["month"], target["cluster"], target["seed_scope"])]
        target["global_macro_mae_kw"] = glob["mae"]
        target["ratio_of_macro_mae_reduction_pct"] = science.relative_gain(glob["mae"], target["mae"])


def evaluate_model(reader, pop, groups, model):
    """Evaluate one backbone without retaining all eight models in memory."""
    relevant = [g for g in groups.values() if g["training_sample"] == reader.c["sample"]]
    rows = {g["name"]: [] for g in relevant}
    keys, c = reader.keys, reader.c
    truth = pop.targets(c["sample"], keys, authorized_role="RESERVED")
    naive = {season: pop.naive(c["sample"], keys, season) for season in (24, 168)}
    for seed in c["seeds"]:
        gp, _ = reader.load(model, seed, "global")
        for cluster in c["clusters"]:
            source_keep = keys["clusters"] == cluster
            source_indices = np.flatnonzero(source_keep)
            output = {"global": (gp[:, source_keep, :], "TRAINED_GLOBAL")}
            for method in ("scratch", "full_ft", "l2sp"):
                local, done = reader.load(model, seed, method, cluster)
                fallback = done["status"] == "FALLBACK_GLOBAL"
                if fallback and not np.array_equal(local, gp[:, source_keep, :], equal_nan=True):
                    raise ComparisonError("Explicit fallback prediction is not its parent Global")
                status = "GLOBAL_FALLBACK_TRANSFER" if fallback else "TRAINED_LOCAL"
                if method == "scratch":
                    output[method] = (local, status)
                else:
                    cal = reader.cal[(model, cluster, method)]
                    output[method + "_raw"] = (local, status)
                    output[method + "_fixed"] = (science.blend_predictions(gp[:, source_keep, :], local, cal["lambda_fixed"]), status)
                    output[method + "_hierarchical"] = (science.blend_predictions(gp[:, source_keep, :], local, cal["lambda_hierarchical"]), status)
            for season in (24, 168):
                output[f"seasonal_naive{season}h"] = (naive[season][:, source_keep, :], "DETERMINISTIC_AUXILIARY_NO_NEURAL_FIT")
            source_lookup = {int(index): i for i, index in enumerate(source_indices)}
            for group in relevant:
                group_keep = group["clusters"] == cluster
                if not group_keep.any():
                    continue
                gidx = np.flatnonzero(group_keep)
                pidx = [source_lookup[int(group["indices"][i])] for i in gidx]
                ids = [group["ids"][i] for i in gidx]
                for method, (pred, status) in output.items():
                    records = science.metrics_by_site(group["truth"][:, gidx, :], pred[:, pidx, :],
                              group["valid"][:, gidx], ids, group["datetimes"], seed=seed, model=model, method=method,
                              clusters=group["clusters"][gidx], weights=group["weights"][gidx], split="RESERVED",
                              prediction_status=status, include_months=True)
                    for row in records:
                        row["comparison_group"] = group["name"]
                        row["training_sample"] = group["training_sample"]
                    rows[group["name"]].extend(records)
    result = {}
    for group in relevant:
        sequence = rows[group["name"]]
        _add_site_gains(sequence)
        summary = science.summarize_site_seed_rows(sequence, expected_seeds=c["seeds"],
                    expected_site_ids=group["ids"], expected_methods=METHODS, expected_models=[model])
        if any(r["status"] not in ("COMPLETE", "NO_COMMON_KEYS") for r in summary["summaries"]):
            raise ComparisonError("Incomplete common-key metric grid")
        _enrich_summary(summary, sequence)
        for collection in (summary["site_seed_means"], summary["summaries"], summary["seed_summaries"]):
            for row in collection:
                row["comparison_group"] = group["name"]
                row["training_sample"] = group["training_sample"]
        result[group["name"]] = {"site_metrics": sequence, **summary}
    return result


def _pair_site_rows(new_rows, old_rows, seeded=False):
    fields = ("model", "method", "site_id", "month") + (("seed",) if seeded else ())
    old = {tuple(row[k] for k in fields): row for row in old_rows}
    if len(old) != len(old_rows) or len(new_rows) != len(old_rows):
        raise ComparisonError("Paired metrics have duplicate or mismatched cells")
    result = []
    for row in new_rows:
        key = tuple(row[k] for k in fields)
        if key not in old:
            raise ComparisonError("Paired metrics missing exact site/seed/month/method")
        base = old.pop(key)
        if row["common_key_sha256"] != base["common_key_sha256"]:
            raise ComparisonError("B and D metrics do not share exact target keys")
        rec = {k: row[k] for k in fields}
        rec.update(cluster=row["cluster"], common_key_sha256=row["common_key_sha256"],
                   s300_status=base["status"], s600_status=row["status"], unit="kW", smape_unit="%",
                   n_common_targets_per_seed=row["n_common_targets"] if seeded else row["n_common_targets_per_seed"],
                   s300_global_mae_kw=base["global_mae"], s600_global_mae_kw=row["global_mae"],
                   s300_own_global_gain_pct=base["gain_pct"], s600_own_global_gain_pct=row["gain_pct"],
                   own_global_gain_difference_percentage_points=(row["gain_pct"] - base["gain_pct"])
                       if row["gain_pct"] is not None and base["gain_pct"] is not None else None,
                   s300_is_global_fallback=base["is_global_fallback"], s600_is_global_fallback=row["is_global_fallback"],
                   s300_design_weight=base["design_weight"], s600_design_weight=row["design_weight"])
        for field in science.METRIC_FIELDS:
            rec["s300_" + field] = base[field]
            rec["s600_" + field] = row[field]
            rec["s600_minus_s300_" + field] = row[field] - base[field] if row[field] is not None and base[field] is not None else None
        rec["mae_reduction_vs_s300_pct"] = science.relative_gain(base["mae"], row["mae"])
        result.append(rec)
    if old:
        raise ComparisonError("Unpaired S300 cells remain")
    return result


def _pair_summaries(new, old):
    fields = ("model", "method", "month", "cluster", "seed_scope")
    index = {tuple(row[k] for k in fields): row for row in old}
    rows = []
    for r in new:
        b = index.pop(tuple(r[k] for k in fields))
        if (r["n_sites_expected"] != b["n_sites_expected"]
                or r["n_sites_quality_eligible"] != b["n_sites_quality_eligible"]):
            raise ComparisonError("Common comparison denominators differ")
        row = {k: r[k] for k in fields}
        for name in ("mae", "rmse", "smape", "mean_gain_pct", "ratio_of_macro_mae_reduction_pct",
                     "negative_transfer_rate", "severe_negative_transfer_rate", "n_tie_sites",
                     "n_fallback_sites", "n_sites_expected", "n_sites_quality_eligible"):
            row["s300_" + name] = b[name]
            row["s600_" + name] = r[name]
            row["s600_minus_s300_" + name] = r[name] - b[name] if r[name] is not None and b[name] is not None else None
        row["mae_reduction_vs_s300_macro_pct"] = science.relative_gain(b["mae"], r["mae"])
        row["comparison"] = "S600 trained versus S300 trained, identical original-site/origin/horizon keys"
        row["design_weighted_difference_is_primary"] = False
        row["mae_rmse_unit"] = "kW"
        row["smape_unit"] = "%"
        row["gain_unit"] = "%"
        row["transfer_rate_unit"] = "fraction_0_to_1"
        rows.append(row)
    if index:
        raise ComparisonError("Paired summary grid is incomplete")
    return rows


def _tsmixer_subgroups(summary, seeds):
    rows = []
    means = summary["site_seed_means"]
    if not means or means[0]["model"] != "tsmixer":
        return rows
    for method in [m for m in METHODS if m.startswith(("full_ft_", "l2sp_"))]:
        for month in sorted({r["month"] for r in means}):
            base = [r for r in means if r["method"] == method and r["month"] == month]
            for scope, chosen in (("ALL_COHORT", base),
                                  ("ALL_SEEDS_FALLBACK", [r for r in base if r["fallback_seed_count"] == len(seeds)]),
                                  ("ALL_SEEDS_ACTUAL_LOCAL_FIT", [r for r in base if r["fallback_seed_count"] == 0]),
                                  ("MIXED_SEED_STATUS", [r for r in base if 0 < r["fallback_seed_count"] < len(seeds)])):
                agg = science._aggregate(chosen, model="tsmixer", method=method, split="RESERVED", month=month,
                                         cluster="ALL", seed_scope="mean_of_declared_seeds", expected_sites=len(chosen))
                agg.update(subgroup=scope, comparison_group=base[0]["comparison_group"], training_sample=base[0]["training_sample"],
                           n_sites_in_full_cohort=len(base),
                           subgroup_fraction_of_full_cohort=len(chosen) / len(base),
                           n_tie_sites=sum(r.get("gain_pct") == 0 for r in chosen),
                           fallback_counts_as_actual_adaptation=False)
                rows.append(agg)
    return rows


def _read_summary_index(folder, filename):
    rows = data.read_csv(folder / "metrics" / filename)
    fields = ("model", "method", "split", "month", "cluster", "seed_scope")
    return {tuple(r[k] for k in fields): r for r in rows}


def _match_original_s600(summary, existing):
    count = 0
    fields = ("model", "method", "split", "month", "cluster", "seed_scope")
    for row in summary:
        key = tuple(str(row[k]) for k in fields)
        if key not in existing:
            raise ComparisonError("Recomputed all-S600 summary is not in frozen RESERVED summaries")
        original = existing[key]
        for field, text in original.items():
            if field not in row:
                raise ComparisonError("Original summary field not reproduced: " + field)
            value = row[field]
            if value is None:
                equal = text == ""
            elif isinstance(value, bool):
                equal = text.lower() == str(value).lower()
            elif isinstance(value, (int, float)):
                equal = text != "" and math.isclose(float(text), float(value), rel_tol=1e-12, abs_tol=1e-9)
            else:
                equal = str(value) == text
            if not equal:
                raise ComparisonError("All-S600 recomputation mismatch: " + repr(key) + " field=" + field)
            count += 1
    return count


def _support_files(attempt, groups, keys300):
    identities = {name: g["identity"] for name, g in groups.items()}
    identities["B_D_exact_target_identity_equal"] = identities[GROUPS[1]] == identities[GROUPS[3]]
    identities["counts_are_actual_key_builds_on_this_host"] = True
    _json(attempt / "COMMON_KEY_AND_TARGET_IDENTITIES.json", identities)
    np.savez_compressed(attempt / "COMMON_COMPARISON_KEYS.npz",
                        origins=groups[GROUPS[0]]["origins"], s600_ids=np.asarray(groups[GROUPS[0]]["ids"]),
                        s300_ids=np.asarray(groups[GROUPS[3]]["ids"]),
                        s600_valid=groups[GROUPS[0]]["valid"], common_original300_valid=groups[GROUPS[3]]["valid"],
                        s300_original_valid=keys300["valid"])
    rows, excluded = [], []
    for name, group in groups.items():
        for j, origin in enumerate(group["origins"]):
            active = int(group["valid"][j].sum())
            rows.append({"group": name, "origin_hour_index": int(origin), "origin_datetime": str(group["datetimes"][j]),
                         "n_sites": len(group["ids"]), "valid_site_origins": active,
                         "excluded_site_origins": len(group["ids"]) - active, "valid_targets": active * 24,
                         "entire_origin_excluded": active == 0})
            for i in np.flatnonzero(~group["valid"][j]):
                excluded.append({"group": name, "site_id": group["ids"][i], "cluster": int(group["clusters"][i]),
                                 "origin_hour_index": int(origin), "origin_datetime": str(group["datetimes"][j]),
                                 "reason": "FROZEN_QUALITY_MASK_OR_REQUIRED_COMMON_KEY_INTERSECTION"})
    _csv(attempt / "ORIGIN_SUPPORT.csv", rows)
    _csv(attempt / "EXCLUDED_SITE_ORIGINS.csv.gz", excluded,
         ["group", "site_id", "cluster", "origin_hour_index", "origin_datetime", "reason"])


def _lineage(s300, s600, c300, c600):
    names = ("RUN_CONTRACT.json", "RUN_CONTRACT_IDENTITY.json", "CALIBRATION.json", "DEV_COMPLETE.json",
             "RESERVED_STARTED.json", "RESERVED_COMPLETE.json", "INPUT_AND_KEYS_MANIFEST.json")
    return {"schema": "JEET_VEA_S600_COMMON_COMPARISON_LINEAGE_V1", "version": VERSION,
            "s300_experiment_signature": c300["experiment_signature"], "s600_experiment_signature": c600["experiment_signature"],
            "s300_identity_files": [_record(s300 / name, s300) for name in names],
            "s600_identity_files": [_record(s600 / name, s600) for name in names],
            "comparison_source_sha256": data.sha256(Path(__file__)),
            "data_source_sha256": data.sha256(Path(data.__file__)),
            "science_source_sha256": data.sha256(Path(science.__file__)),
            "population_manifest_sha256": data.POPULATION_MANIFEST_SHA256,
            "aggregation": "seed-specific metric -> same-site three-seed metric mean -> equal-site summary",
            "prediction_ensemble": False, "coefficients": "each run's sealed DEV coefficients, unchanged",
            "relative_gain_reference": "each run's own Global on the same group keys",
            "design_weights": "each run's frozen design weights; supplementary, not primary paired weights",
            "new_training": False, "new_predictions": False, "new_calibration": False,
            "new_inferential_statistics": False}


def verify_comparison(output_dir):
    output_dir = Path(output_dir).resolve()
    pointer = data.read_json(output_dir / "LATEST_COMPLETE.json")
    attempt = data.safe_child(output_dir, pointer["attempt_directory"])
    complete = data.read_json(attempt / "COMPARISON_COMPLETE.json")
    if data.sha256(attempt / "COMPARISON_COMPLETE.json") != pointer["complete_sha256"]:
        raise ComparisonError("Comparison completion identity changed")
    _verify_records(attempt, complete["artifacts"])
    return {"status": "PASS", "attempt_directory": str(attempt), "comparison_signature": complete["comparison_signature"],
            "artifact_count": len(complete["artifacts"]), "completion": complete}


def compare_runs(root, s300_dir, s600_dir, output_dir, *, population=None):
    """Return a complete attempt; caller must hold its own workspace write lock.

    A partial comparison is retained under attempts and a new attempt is made on
    retry. Source runs are read only. No source weights are needed to recalculate
    cached errors, but all 768 prediction receipts and actual cache hashes are
    required across the two main runs. A completed comparison is reused only
    after its artifacts and the full input lineage are verified.
    """
    root, s300, s600, out = map(lambda p: Path(p).resolve(), (root, s300_dir, s600_dir, output_dir))
    if s300 == s600 or out in (s300, s600) or out.is_relative_to(s300):
        raise ComparisonError("Comparison output must not overwrite either run or write inside S300")
    c300, c600 = _contract(s300), _contract(s600)
    lineage = _lineage(s300, s600, c300, c600)
    signature = object_sha(lineage)
    # A manifest identity alone does not prove the actual observation-array
    # bytes still match it. Validate Population before first use AND reuse.
    pop = population or data.Population(root / "vea/results/population" / data.POPULATION_RUN, verify=True)
    _validate_contract_pair(c300, c600, pop)
    if (out / "LATEST_COMPLETE.json").exists():
        verified = verify_comparison(out)
        if verified["comparison_signature"] != signature:
            raise ComparisonError("Existing comparison belongs to a different input/code lineage; use a new output directory")
        caches = data.read_json(Path(verified["attempt_directory"]) / "VERIFIED_PREDICTION_CACHE_IDENTITIES.json")
        _verify_records(s300, list(caches["S300"].values()))
        _verify_records(s600, list(caches["S600"].values()))
        return {"status": "COMPLETE", "reused": True, "output_directory": str(out),
                "attempt_directory": verified["attempt_directory"], "comparison_signature": signature}
    keys300, keys600 = _keys(s300, c300, pop), _keys(s600, c600, pop)
    truth300 = pop.targets("S300", keys300, authorized_role="RESERVED")
    truth600 = pop.targets("S600", keys600, authorized_role="RESERVED")
    groups = make_groups(keys300, keys600, truth300, truth600)
    out.mkdir(parents=True, exist_ok=True)
    attempt = out / "attempts" / ("ATTEMPT_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8])
    attempt.mkdir(parents=True, exist_ok=False)
    pointer = {"attempt_directory": attempt.relative_to(out).as_posix(), "comparison_signature": signature, "started_utc": utc()}
    _json(out / "LATEST_ATTEMPT.json", {**pointer, "status": "IN_PROGRESS"})
    streams = []
    try:
        _json(attempt / "COMPARISON_LINEAGE.json", lineage)
        _support_files(attempt, groups, keys300)
        reader300, reader600 = CachedRun(s300, c300, keys300), CachedRun(s600, c600, keys600)
        original = {**_read_summary_index(s600, "RESERVED_summaries.csv"),
                    **_read_summary_index(s600, "RESERVED_seed_summaries.csv")}
        metrics_writers = {}
        for name in GROUPS:
            for kind in ("site_metrics", "site_seed_means", "summaries", "seed_summaries"):
                suffix = ".csv.gz" if kind.startswith("site_") else ".csv"
                writer = CsvStream(attempt / "metrics" / (name + "_" + kind + suffix))
                writer.__enter__(); streams.append(writer); metrics_writers[(name, kind)] = writer
        pair_sites = CsvStream(attempt / "PAIRED_COMMON_SITE_SEED_MEANS.csv.gz")
        pair_seeds = CsvStream(attempt / "PAIRED_COMMON_SITE_METRICS.csv.gz")
        pair_summary = CsvStream(attempt / "PAIRED_COMMON_SUMMARIES.csv")
        severe_means = CsvStream(attempt / "MONTHLY_SEVERE_SITE_SEED_MEANS.csv.gz")
        severe_seeds = CsvStream(attempt / "MONTHLY_SEVERE_SITE_SEED_METRICS.csv.gz")
        for writer in (pair_sites, pair_seeds, pair_summary, severe_means, severe_seeds):
            writer.__enter__(); streams.append(writer)
        tsm_rows, main_rows, hierarchical_cases = [], [], []
        reproduced_checks = 0
        for model in MODELS:
            print("[common comparison] " + model + ": reading sealed S300/S600 cached predictions", flush=True)
            result = {**evaluate_model(reader600, pop, groups, model), **evaluate_model(reader300, pop, groups, model)}
            for name, summary in result.items():
                for kind in ("site_metrics", "site_seed_means", "summaries", "seed_summaries"):
                    metrics_writers[(name, kind)].write(summary[kind])
                main_rows.extend(r for r in summary["summaries"] if r["month"] == "ALL" and r["cluster"] == "ALL")
                means_severe = [r for r in summary["site_seed_means"] if r["month"] != "ALL" and r.get("gain_pct") is not None and r["gain_pct"] <= -5]
                seeds_severe = [r for r in summary["site_metrics"] if r["month"] != "ALL" and r.get("gain_pct") is not None and r["gain_pct"] <= -5]
                severe_means.ensure_fields(summary["site_seed_means"][0])
                severe_seeds.ensure_fields(summary["site_metrics"][0])
                severe_means.write(means_severe); severe_seeds.write(seeds_severe)
                hierarchical_cases.extend(r for r in means_severe if r["method"].endswith("_hierarchical"))
                tsm_rows.extend(_tsmixer_subgroups(summary, SEEDS))
            a, b, d = result[GROUPS[0]], result[GROUPS[1]], result[GROUPS[3]]
            reproduced_checks += _match_original_s600(a["summaries"] + a["seed_summaries"], original)
            pair_sites.write(_pair_site_rows(b["site_seed_means"], d["site_seed_means"]))
            pair_seeds.write(_pair_site_rows(b["site_metrics"], d["site_metrics"], seeded=True))
            pair_summary.write(_pair_summaries(b["summaries"] + b["seed_summaries"], d["summaries"] + d["seed_summaries"]))
            _json(attempt / "PROGRESS.json", {"last_completed_model": model, "models_completed": MODELS[:MODELS.index(model) + 1],
                                           "original_s600_summary_fields_reproduced": reproduced_checks, "updated_utc": utc()})
        for writer in streams:
            if writer.writer is None:
                raise ComparisonError("Output schema was not initialized: " + str(writer.path))
            writer.__exit__(None, None, None)
        streams = []
        if len(reader300.loaded) != 384 or len(reader600.loaded) != 384:
            raise ComparisonError("Not all 768 frozen cached predictions were used and verified")
        _csv(attempt / "MAIN_COMPARISON_320_ROWS.csv", main_rows)
        _csv(attempt / "TSMIXER_APPLICABILITY_SUBGROUPS.csv", tsm_rows)
        _csv(attempt / "TRANSFER_COVERAGE_BY_JOB.csv", reader300.coverage + reader600.coverage)
        severe_fields = list(result[GROUPS[0]]["site_seed_means"][0])
        _csv(attempt / "HIERARCHICAL_MONTHLY_SEVERE.csv", hierarchical_cases, severe_fields)
        _json(attempt / "VERIFIED_PREDICTION_CACHE_IDENTITIES.json", {"S300": reader300.loaded, "S600": reader600.loaded})
        _verify_records(s300, lineage["s300_identity_files"])
        _verify_records(s600, lineage["s600_identity_files"])
        report = {"schema": "JEET_VEA_S600_COMMON_COMPARISON_REPORT_V1", "status": "COMPLETE",
                  "comparison_signature": signature, "completed_utc": utc(), "groups": {n: g["identity"] for n, g in groups.items()},
                  "B_D_exact_keys_and_target_bytes_equal": True, "prediction_receipts_and_cache_files_verified": 768,
                  "calibration_cells_each_run": 80, "all_s600_original_summary_fields_reproduced": reproduced_checks,
                  "same_site_seed_metric_averaging_not_prediction_ensemble": True, "new_training_performed": False,
                  "new_forecasts_generated": False, "new_coefficient_selection_performed": False,
                  "S300_source_artifacts_written": False, "new_pvalues_or_confidence_intervals": False,
                  "hierarchical_monthly_severe_combination_count": len(hierarchical_cases),
                  "hierarchical_monthly_severe_unique_site_count": len({r["site_id"] for r in hierarchical_cases}),
                  "main_summary": main_rows,
                  "interpretation": ["S300 original 92-day report remains unchanged; B and D use actual common keys",
                      "A/B/C overlap and must not be pooled as independent cohorts",
                      "Three seeds repeat each site's training; 600x3 is not 1800 independent sites",
                      "Gain is relative to each training cohort's own Global; absolute MAE comparison is separately reported",
                      "Design-weighted summaries use each run's original weights and remain supplementary",
                      "Monthly severe combinations are not independent sites",
                      "S600 expansion decision followed observation of S300 RESERVED; not an independent time holdout"]}
        _json(attempt / "COMPARISON_REPORT.json", report)
        files = [_record(p, attempt) for p in sorted(attempt.rglob("*")) if p.is_file()]
        complete = {"schema": "JEET_VEA_S600_COMPARISON_COMPLETE_V1", "status": "COMPLETE", "comparison_signature": signature,
                    "completed_utc": utc(), "artifacts": files, "source_runs_modified": False}
        _json(attempt / "COMPARISON_COMPLETE.json", complete)
        _json(out / "LATEST_COMPLETE.json", {**pointer, "status": "COMPLETE",
                                             "complete_sha256": data.sha256(attempt / "COMPARISON_COMPLETE.json")})
        _json(out / "LATEST_ATTEMPT.json", {**pointer, "status": "COMPLETE"})
        verify_comparison(out)
        return {"status": "COMPLETE", "reused": False, "output_directory": str(out),
                "attempt_directory": str(attempt), "comparison_signature": signature,
                "common_target_identity": groups[GROUPS[1]]["identity"]}
    except BaseException as exc:
        for writer in streams:
            if writer.handle and not writer.handle.closed:
                writer.__exit__(None, None, None)
        _json(attempt / "COMPARISON_FAILED.json", {"status": "NOT_COMPLETE", "error": str(exc), "traceback": traceback.format_exc(),
                                                   "failed_utc": utc(), "source_runs_modified": False})
        _json(out / "LATEST_ATTEMPT.json", {**pointer, "status": "NOT_COMPLETE"})
        raise
