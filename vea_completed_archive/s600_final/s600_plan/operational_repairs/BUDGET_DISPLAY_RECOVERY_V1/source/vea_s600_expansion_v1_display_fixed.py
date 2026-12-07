"""One Master-authorized fixed S600 expansion; original V2 and S300 are read-only.

Reuses the four byte-pinned V2 modules for every scientific fit/calibration/final.
The new controller only supplies scope, feasibility evidence, lineage, comparison,
and lossless mandatory-metrics collection. No GPU-process enumeration is used.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import gc
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
import traceback
from types import SimpleNamespace
import uuid
import zipfile

import numpy as np

import vea_forecast_v2 as v2
from vea_forecast_data_v2 import Population, read_csv, read_json, sha256, safe_child, SAMPLE_COUNTS, mask_digest

VERSION = "1.0.0"
KST = timezone(timedelta(hours=9))
ACTIONS = ("check", "prepare", "probe", "budget", "freeze", "train", "calibrate", "final", "compare",
           "collect", "packtransfer", "status", "verify", "unlock", "alldev")
NEW_FILES = ("vea/code/vea_s600_expansion_v1.py", "vea/code/vea_s600_compare_v1.py",
             "vea/scripts/RUN_VEA_S600_V1.ps1", "vea/configs/vea_s600_expansion_v1.json")
METRICS = ("site_metrics.csv.gz", "site_seed_means.csv.gz", "summaries.csv", "seed_summaries.csv")


def must(condition, message):
    if not condition:
        raise v2.ForecastError(message)


def rel(root, path):
    path = Path(path).resolve()
    must(path.is_relative_to(root.resolve()), "Path must be inside this VEA workspace: " + str(path))
    return path.relative_to(root.resolve()).as_posix()


def new_dir(parent, prefix):
    p = Path(parent) / (prefix + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8])
    p.mkdir(parents=True, exist_ok=False)
    return p


def extension_identity(root):
    return {name: sha256(root / name) for name in NEW_FILES}


def seal(folder, name, files, **extra):
    result = {"created_utc": v2.utc(), **extra,
              "artifacts": [v2.artifact_record(Path(p), folder) for p in files]}
    v2.dump_json(Path(folder) / name, result)
    return result


def verify_local_seal(folder, name):
    result = read_json(Path(folder) / name)
    v2.verify_artifacts(folder, result["artifacts"])
    return result


def context(args, *, strict=True):
    root = Path(args.root).resolve()
    must((root / "tools/JEET.ps1").is_file(), "Use the existing VEA workspace containing tools/JEET.ps1")
    config_path = Path(args.config).resolve() if args.config else root / NEW_FILES[-1]
    must(config_path == (root / NEW_FILES[-1]).resolve(), "Use the installed, separately versioned S600 configuration")
    cfg = read_json(config_path)
    must(cfg.get("schema") == "JEET_VEA_S600_EXTENSION_CONFIG_V1", "Unsupported S600 configuration")
    refs = safe_child(root, cfg["authority_reference"])
    ref_manifest = refs / "REFERENCE_MANIFEST.json"
    must(sha256(ref_manifest) == cfg["reference_manifest_sha256"], "S600 reference manifest changed")
    if strict:
        v2.verify_artifacts(refs, read_json(ref_manifest)["files"])
        must(v2.code_identity() == cfg["original_source_hashes"], "Original four V2 source hashes differ; nothing will be overwritten")
    s300 = Path(args.s300_dir).resolve() if args.s300_dir else root / cfg["s300_run_relative"]
    popdir = Path(args.population_dir).resolve() if args.population_dir else root / cfg["population_relative"]
    must(s300 == (root / cfg["s300_run_relative"]).resolve(), "S300 must be the accepted exact parent run in this workspace")
    must(popdir == (root / cfg["population_relative"]).resolve(), "Use the accepted exact Population path in this workspace")
    return root, cfg, refs, s300, popdir


def parent_check(cfg, refs, s300):
    """Identity/cache inventory only. No redundant S300 weight audit or mutation."""
    must(sha256(s300 / "RUN_CONTRACT.json") == cfg["s300_contract_sha256"], "Accepted S300 contract hash differs")
    must(sha256(s300 / "RESERVED_COMPLETE.json") == cfg["s300_reserved_seal_sha256"], "Accepted S300 completion seal differs")
    c = v2.read_contract(s300)
    must(c["experiment_signature"] == cfg["s300_experiment_signature"] and c["sample"] == "S300", "Wrong S300 parent")
    must(c["stage"] == "main" and c["models"] == v2.MODELS and c["seeds"] == v2.SEEDS and len(c["jobs"]) == 384,
         "Accepted S300 matrix is incomplete")
    source_cfg = v2.load_config(s300 / "CONFIG_SNAPSHOT.json")
    must(source_cfg == read_json(refs / "BASE_CONFIG_REFERENCE.json"), "S300 frozen settings differ from Master reference")
    done = read_json(s300 / "RESERVED_COMPLETE.json")
    for r in done["artifacts"]:
        if r["path"] in ("CALIBRATION.json", "DEV_COMPLETE.json", "RESERVED_STARTED.json"):
            v2.verify_artifacts(s300, [r])
    missing = []
    for j in c["jobs"]:
        receipt = s300 / "reserved_jobs" / (j["job_id"] + ".json")
        pred = v2.prediction_path(s300, j, "RESERVED")
        if not receipt.is_file() or not pred.is_file():
            missing.append({"job_id": j["job_id"], "receipt_missing": not receipt.is_file(), "prediction_missing": not pred.is_file(),
                            "needed_prediction": str(pred)})
        else:
            r = read_json(receipt)
            must(r.get("status") == "COMPLETE" and r.get("experiment_signature") == c["experiment_signature"],
                 "S300 RESERVED receipt identity differs: " + j["job_id"])
    return c, source_cfg, {"status": "AVAILABLE" if not missing else "MISSING_CACHED_PREDICTIONS",
                          "expected_receipts_and_caches": 384, "missing": missing,
                          "hash_verification_deferred_to_common_key_comparison": True, "weights_not_reread": True}


def membership_audit(pop, refs, cfg):
    reference = read_json(refs / "FROZEN_POPULATION_METADATA.json")
    v2.verify_artifacts(pop.folder, reference["original_files"])
    design = read_json(pop.folder / "SAMPLING_DESIGN.json")
    must(design["sampling_seed"] == 20261205 and design["targets"] == [300, 600]
         and design["allocation_algorithm"] == "minimum_one_capped_highest_averages_v1", "Sampling design changed")
    ids = pop.sample("S600")["ids"]
    digest = hashlib.sha256(json.dumps(ids, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    must(digest == cfg["s600_sorted_ids_sha256"], "Exact sorted S600 ID hash differs")
    checked = 0
    capacities = [sum(label == cluster for label in pop.labels.values()) for cluster in range(5)]
    quotas = [1] * 5
    for allocated in range(5, 600):
        candidates = [i for i in range(5) if quotas[i] < capacities[i]]
        best = candidates[0]
        for i in candidates[1:]:
            if capacities[i] * (quotas[best] + 1) > capacities[best] * (quotas[i] + 1):
                best = i
        quotas[best] += 1
        if allocated + 1 in (300, 600):
            must(quotas == SAMPLE_COUNTS["S" + str(allocated + 1)], "Stored highest-averages quota differs")
    for cluster in range(5):
        members = sorted(site for site, label in pop.labels.items() if label == cluster)
        rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([20261205, cluster])))
        permuted = np.asarray(members)[rng.permutation(len(members))].tolist()
        for rank, site in enumerate(permuted, 1):
            row = pop.membership[site]
            must(int(row["stratum_rank"]) == rank and int(row["primary_label"]) == cluster, "Stored uniform-permutation rank differs: " + site)
            for sample in ("S300", "S600"):
                n = SAMPLE_COUNTS[sample][cluster]
                must(int(row["in_" + sample]) == int(rank <= n), "Stored prefix membership differs")
                must(np.isclose(float(row["weight_" + sample]), len(members) / n, atol=1e-12, rtol=0), "Stored design weight differs")
            checked += 1
    return {"status": "PASS", "ranks_checked": checked, "sorted_s600_ids_sha256": digest,
            "s300_subset_s600": True, "s300_counts": SAMPLE_COUNTS["S300"], "s600_counts": SAMPLE_COUNTS["S600"],
            "sampling_seed": 20261205, "resampled": False, "sample_files_modified": False}


def support_audit(pop, out):
    """Uses observed masks, never RESERVED target values or errors."""
    s = pop.sample("S600")
    ids, values, valid = pop.training_data("S600")
    must(len(ids) == 600 and valid.all() and np.isfinite(values).all(), "S600 TRAIN/MONITOR invalid; no imputation permitted")
    keys = {}
    for role in ("MONITOR", "DEV", "RESERVED"):
        k = pop.keys("S600", role)
        keys[role] = k
        v2.save_npz(out / "keys" / (role + "_keys.npz"), origins=k["origins"], valid=k["valid"],
                    history_ok=k["history_ok"], target_ok=k["target_ok"], panel_history_ok=k["panel_history_ok"], site_ids=np.asarray(k["ids"]))
        v2.dump_json(out / "keys" / (role + "_support.json"), k["summary"])
    k = keys["RESERVED"]
    old = pop.keys("S300", "RESERVED")
    indices = np.asarray([s["ids"].index(site) for site in old["ids"]])
    must(np.array_equal(k["origins"], old["origins"]), "S300/S600 origin grids differ")
    common = k["valid"][:, indices] & old["valid"]
    excluded = []
    for oi, date in enumerate(k["datetimes"]):
        bad = ~k["valid"][oi]
        if bad.any():
            excluded.append({"origin_hour": int(k["origins"][oi]), "origin": str(date),
                             "whole_panel_history_excluded": bool(not k["panel_history_ok"][oi]),
                             "excluded_site_origins": int(bad.sum()),
                             "invalid_target_ids": [site for site, ok in zip(k["ids"], k["target_ok"][oi]) if not ok]})
    expected_days = ["2016-10-%02d" % d for d in range(23, 30)]
    observed_days = [str(d)[:10] for d in k["datetimes"][~k["panel_history_ok"]]]
    expected = {"common_site_origins": 50999, "common_target_hours": 1223976, "common_s300_target_hours": 612000,
                "panel_history_excluded_days": expected_days}
    observed = {"common_site_origins": int(k["valid"].sum()), "common_target_hours": int(k["valid"].sum()) * 24,
                "common_s300_target_hours": int(common.sum()) * 24, "panel_history_excluded_days": observed_days}
    result = {"status": "PASS" if observed == expected else "HOLD_SUPPORT_DIFFERS", "measurement": "ACTUAL_POPULATION_ARRAY_MASKS",
              "expected_metadata_derivation": expected, "observed": observed,
              "splits": {r: x["summary"] for r, x in keys.items()}, "excluded_origins": excluded,
              "common_s300_valid_origins_per_site": np.unique(common.sum(axis=0)).tolist(),
              "common_s300_key_digest": mask_digest(old["ids"], old["origins"], common),
              "reserved_targets_read": False, "performance_used_for_sample_selection": False}
    v2.dump_json(out / "SUPPORT_AUDIT.json", result)
    v2.dump_csv(out / "EXCLUDED_ORIGINS.csv", excluded,
                ["origin_hour", "origin", "whole_panel_history_excluded", "excluded_site_origins", "invalid_target_ids"])
    return result


def get_plan(root, args, *, required=True):
    pointer = root / ".local/vea_s600_plan_v1.json"
    if args.plan_dir:
        plan = Path(args.plan_dir).resolve()
    elif args.run_dir:
        run = Path(args.run_dir).resolve()
        lineage = read_json(run / "S600_EXTENSION_LINEAGE.json")
        plan = safe_child(root, lineage["plan_relative"])
    elif pointer.exists():
        plan = safe_child(root, read_json(pointer)["plan_relative"])
    else:
        must(not required, "No saved S600 plan. Run Prepare first; on a receiving PC pass -PlanDirectory explicitly")
        return None
    must(plan.is_relative_to((root / "vea/results/s600_expansion_v1").resolve()) and (plan / "PLAN_CONTRACT.json").is_file(), "Invalid S600 plan path")
    c = read_json(plan / "PLAN_CONTRACT.json")
    must(c.get("schema") == "JEET_VEA_S600_PLAN_V1" and c.get("sample") == "S600", "Not a fixed S600 plan")
    must(c["plan_signature"] == v2.object_sha({k: x for k, x in c.items() if k != "plan_signature"}), "Plan contract changed")
    if args.run_dir:
        must(read_json(plan / "PLAN_STATE.json").get("run_relative") == rel(root, args.run_dir), "RunDirectory does not match this plan's exact frozen run")
    return plan


def verify_plan_code(root, plan, cfg):
    p = read_json(plan / "PLAN_CONTRACT.json")
    must(p["extension_sources"] == extension_identity(root), "S600 extension changed after plan creation; preserve existing lineage")
    must(p["reference_manifest_sha256"] == cfg["reference_manifest_sha256"], "S600 authority identity changed")
    must(sha256(plan / "BASE_CONFIG.json") == p["base_config_sha256"], "Prepared S600 base configuration changed")
    reference_config = safe_child(root, cfg["authority_reference"]) / "BASE_CONFIG_REFERENCE.json"
    must(read_json(plan / "BASE_CONFIG.json") == read_json(reference_config), "S600 settings differ from the accepted parent configuration")
    return p


def state_update(plan, **values):
    state_path = plan / "PLAN_STATE.json"
    state = read_json(state_path) if state_path.exists() else {}
    state.update(values, updated_utc=v2.utc())
    v2.dump_json(state_path, state)
    return state


def prepare(root, cfg, refs, s300, popdir, args):
    c300, base, cache = parent_check(cfg, refs, s300)
    plan = get_plan(root, args, required=False)
    if plan is None:
        # A lost pointer is not permission to create another S600 lineage.
        prior = list((root / "vea/results/s600_expansion_v1").glob("VEA_S600_PLAN_*/PLAN_CONTRACT.json"))
        if len(prior) == 1:
            plan = prior[0].parent
        else:
            must(not prior, "Multiple S600 plans exist; specify the intended -PlanDirectory, never select latest by date")
            plan = new_dir(root / "vea/results/s600_expansion_v1", "VEA_S600_PLAN_")
            v2.dump_json(plan / "BASE_CONFIG.json", base)
            pc = {"schema": "JEET_VEA_S600_PLAN_V1", "version": VERSION, "plan_id": plan.name, "sample": "S600",
                  "created_utc": v2.utc(), "s300_signature": c300["experiment_signature"],
                  "s300_relative": rel(root, s300), "population_relative": rel(root, popdir),
                  "reference_manifest_sha256": cfg["reference_manifest_sha256"], "extension_sources": extension_identity(root),
                  "base_config_sha256": sha256(plan / "BASE_CONFIG.json"),
                  "original_sources": v2.code_identity(), "probe_policy": cfg["technical_probe"],
                  "device_policy": args.device or "auto", "budget_hours": cfg["budget_hours"],
                  "reason": cfg["development_change_reason"], "membership_predates_s300_performance": True,
                  "expansion_decision_after_s300_reserved": True, "new_independent_time_holdout": False}
            pc["plan_signature"] = v2.object_sha(pc)
            v2.dump_json(plan / "PLAN_CONTRACT.json", pc)
            state_update(plan, phase="CREATED")
    verify_plan_code(root, plan, cfg)
    v2.dump_json(root / ".local/vea_s600_plan_v1.json", {"plan_relative": rel(root, plan), "plan_signature": read_json(plan / "PLAN_CONTRACT.json")["plan_signature"]})
    state = read_json(plan / "PLAN_STATE.json")
    if state.get("preparation_relative"):
        verify_local_seal(plan / state["preparation_relative"], "PREPARED.json")
        print("Verified prepared S600 plan reused: " + str(plan), flush=True)
        return plan
    attempt = new_dir(plan / "preparation", "ATTEMPT_")
    try:
        v2.record_console_reference(plan, root)
        v2.dump_json(attempt / "S300_CACHE_INVENTORY.json", cache)
        must(not cache["missing"], "S300 cached predictions missing; see S300_CACHE_INVENTORY.json. Restore those exact files, do not retrain S300")
        r = v2.runtime()
        must(v2.runtime_key(r) == c300["runtime_contract"], "Runtime differs from the accepted S300 environment; no packages changed")
        v2.dump_json(attempt / "RUNTIME.json", r)
        with v2.heartbeat("verify accepted Population and build actual S600 support masks"):
            pop = Population(popdir)
            v2.dump_json(attempt / "MEMBERSHIP_AUDIT.json", membership_audit(pop, refs, cfg))
            support = support_audit(pop, attempt)
        shapes = []
        pseudo = {**c300, "sample": "S600", "device_policy": read_json(plan / "PLAN_CONTRACT.json")["device_policy"]}
        for model in v2.MODELS:
            job = {"model": model, "seed": 42, "method": "global"}
            result = v2.backend.shape_preflight(v2.job_spec(pseudo, job), 600, SAMPLE_COUNTS["S600"])
            v2.dump_json(attempt / "shape_preflight" / (model + ".json"), result)
            for local in result["locals"]:
                shapes.append({"model": model, "cluster": local["cluster"], "planned_sites": local["n_training_sites"],
                               "disposition": local["disposition"], **local["transfer"]})
        fallbacks = sum(x["disposition"] != "FIT_ALLOWED" for x in shapes) * 2 * 3
        expected = all((x["disposition"] != "FIT_ALLOWED") == (x["model"] == "tsmixer") for x in shapes)
        shape_report = {"status": "PASS" if expected else "HOLD_SHAPE_DIFFERS", "measurement": "ACTUAL_MODEL_CONSTRUCTION_NO_FIT",
                        "expected_logical_states": 384, "expected_fits_from_actual_shapes": 384 - fallbacks,
                        "expected_fallbacks_from_actual_shapes": fallbacks, "rows": shapes, "threshold_unchanged": 0.5}
        v2.dump_json(attempt / "SHAPE_SUMMARY.json", shape_report)
        v2.dump_csv(attempt / "TRANSFER_COVERAGE.csv", shapes)
        must(support["status"] == "PASS", "Observed support differs from documented expectation. Preserve SUPPORT_AUDIT.json and investigate time/masks; never resample or clip")
        must(expected, "Observed transfer shape differs from documented expectation. Preserve SHAPE_SUMMARY.json and investigate source/runtime; do not change threshold")
        files = sorted(p for p in attempt.rglob("*") if p.is_file())
        seal(attempt, "PREPARED.json", files, status="PASS", population=pop.provenance,
             scientific_fits=0, reserved_predictions_or_errors=0, extension_sources=extension_identity(root))
        state_update(plan, phase="PREPARED", preparation_relative=attempt.relative_to(plan).as_posix())
        print("PREPARE PASS: " + str(plan), flush=True)
        return plan
    except BaseException as exc:
        v2.dump_json(attempt / "FAILURE.json", {"error": str(exc), "traceback": traceback.format_exc(), "utc": v2.utc()})
        state_update(plan, phase="PREPARATION_FAILED", failed_preparation_relative=attempt.relative_to(plan).as_posix())
        raise


def prepared(plan):
    state = read_json(plan / "PLAN_STATE.json")
    must(state.get("preparation_relative"), "Prepare must complete before this action")
    p = safe_child(plan, state["preparation_relative"])
    verify_local_seal(p, "PREPARED.json")
    return p


def probe(plan, root, cfg, popdir, args):
    prep = prepared(plan)
    pc = verify_plan_code(root, plan, cfg)
    must(not read_json(plan / "PLAN_STATE.json").get("run_relative"), "Technical probe is closed after the production freeze")
    results = []
    policy = cfg["technical_probe"]
    base = read_json(plan / "BASE_CONFIG.json")
    pop = Population(popdir)
    runtime = v2.runtime()
    must(v2.runtime_key(runtime) == v2.runtime_key(read_json(prep / "RUNTIME.json")), "Probe runtime changed after preparation")
    pseudo = {"sample": "S600", "model_settings": base["model_settings"], "training_policy": base["training_policy"],
              "device_policy": pc["device_policy"], "experiment_signature": "TECHNICAL_PROBE_" + pc["plan_signature"]}
    k = pop.keys("S600", "DEV")
    completed_count = 0
    failures = []
    for model in v2.MODELS:
        for method in ("global", "scratch", "full_ft", "l2sp"):
            key = model + "__" + method
            home = plan / "probe" / key
            receipt = home / "PROBE_COMPLETE.json"
            if receipt.exists():
                d = verify_local_seal(home, "PROBE_COMPLETE.json")
                must(d["plan_signature"] == pc["plan_signature"], "Probe identity changed")
                results.append(d)
                continue
            if args.max_jobs is not None and completed_count >= args.max_jobs:
                break
            attempts = list(home.glob("attempt_*"))
            if attempts and not args.retry_failed:
                failures.append({"job": key, "reason": "PRESERVED_INCOMPLETE_USE_RETRYFAILED"})
                continue
            parent = None
            if method in ("full_ft", "l2sp"):
                gp = plan / "probe" / (model + "__global") / "PROBE_COMPLETE.json"
                if not gp.exists():
                    failures.append({"job": key, "reason": "GLOBAL_PROBE_DEPENDENCY_INCOMPLETE"})
                    continue
                parent = plan / "probe" / (model + "__global") / read_json(gp)["attempt_relative"]
            attempt = home / ("attempt_%03d" % (len(attempts) + 1))
            attempt.mkdir(parents=True, exist_ok=False)
            cluster = None if method == "global" else policy["cluster"]
            job = {"model": model, "seed": policy["seed"], "method": method, "cluster": cluster}
            spec = v2.job_spec(pseudo, job)
            spec["max_steps"] = policy["global_steps"] if method == "global" else policy["local_steps"]
            started = time.monotonic()
            completed_count += 1
            print("TECHNICAL PROBE " + key + "; production states unchanged", flush=True)
            try:
                ids, values, valid = pop.training_data("S600", cluster)
                fit = v2.backend.fit_job(attempt, spec, ids, values, valid, 4368, global_job_dir=parent)
                after_fit = time.monotonic()
                if fit["status"] == "COMPLETE":
                    good, histories, _ = pop.histories("S600", k, cluster)
                    count = min(policy["input_origins"], len(good))
                    pstart = time.monotonic()
                    pred = v2.backend.predict_windows(attempt, spec, ids, histories[:count], origins=k["datetimes"][good[:count]])
                    prediction_seconds = time.monotonic() - pstart
                    must(pred.shape == (count, len(ids), 24) and np.isfinite(pred).all(), "Technical prediction shape/finite failure")
                    prediction_digest = hashlib.sha256(np.asarray(pred, dtype="<f8").tobytes()).hexdigest()
                else:
                    count = 0
                    prediction_seconds = 0.0
                    prediction_digest = None
                files = sorted(p for p in attempt.iterdir() if p.is_file() and ".tmp." not in p.name)
                d = seal(home, "PROBE_COMPLETE.json", files, status=fit["status"], plan_signature=pc["plan_signature"],
                         attempt_relative=attempt.name, model=model, method=method, seed=42, cluster=cluster,
                         planned_sites=len(ids), fit=fit, fit_call_wall_seconds=after_fit-started,
                         prediction_seconds=prediction_seconds, prediction_origins=count, prediction_digest=prediction_digest,
                         target_values_or_errors_used=False, production_states_completed=0, settings_for_timing_only=spec)
                results.append(d)
            except BaseException as exc:
                v2.dump_json(attempt / "FAILURE.json", {"error": str(exc), "traceback": traceback.format_exc(), "utc": v2.utc()})
                failures.append({"job": key, "error": str(exc)})
                if isinstance(exc, KeyboardInterrupt):
                    raise
                # Stop at the first runtime failure. Do not alter any batch/cap.
                break
            finally:
                gc.collect()
                try:
                    import torch
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except ImportError:
                    pass
        if failures or (args.max_jobs is not None and completed_count >= args.max_jobs):
            break
    count_done = len(list((plan / "probe").glob("*/PROBE_COMPLETE.json")))
    report = {"status": "PASS" if count_done == 32 and not failures else "PARTIAL", "completed_technical_states": count_done,
              "expected_technical_states": 32, "failures": failures, "production_states_completed": 0, "runtime": runtime}
    v2.dump_json(plan / "PROBE_STATUS.json", report)
    if report["status"] == "PASS":
        seal(plan, "PROBE_SEAL.json", sorted((plan / "probe").glob("*/PROBE_COMPLETE.json")), status="PASS", plan_signature=pc["plan_signature"])
        state_update(plan, phase="PROBE_COMPLETE")
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 2 if failures else 0


def calculate_budget(rows, probe_rows, shape_allowed, settings, good_origins, buffer_fraction=0.25):
    """Pure arithmetic: historical actual cost, observed S600 rates, full-cap plan."""
    probe_lookup = {(x["model"], x["method"]): x for x in probe_rows}
    output = []
    historical = sum(float(x["fit_seconds"] or 0) for x in rows if x["status"] == "COMPLETE")
    for model in v2.MODELS:
        fit_cost = 0.0
        call_overhead = 0.0
        pred_cost = 0.0
        rate_rows = []
        for method in ("global", "scratch", "full_ft", "l2sp"):
            p = probe_lookup[(model, method)]
            fitted = p["fit"]["status"] == "COMPLETE"
            if method == "global":
                n_jobs = 3
                cap = settings[model]["global_cap"]
            else:
                n_jobs = 3 * sum(method == "scratch" or shape_allowed[(model, cl)] for cl in range(5))
                cap = settings[model]["local_cap"]
            must(n_jobs == 0 or fitted, "Measured technical fit rate unavailable for a planned actual fit: " + model + "/" + method)
            q = float(p["fit"]["fit_seconds"]) / int(p["fit"]["actual_steps"]) if fitted else None
            if n_jobs:
                fit_cost += n_jobs * cap * q
                call_overhead += n_jobs * max(0.0, p["fit_call_wall_seconds"] - p["fit"]["fit_seconds"])
                pred_cost += n_jobs * p["prediction_seconds"] / p["prediction_origins"] * good_origins
            # Each fallback copies a parent prediction. Allocate one measured Global
            # prediction cost per fallback as a conservative planning allowance.
            if method in ("full_ft", "l2sp"):
                gp = probe_lookup[(model, "global")]
                pred_cost += (15 - n_jobs) * gp["prediction_seconds"] / gp["prediction_origins"] * good_origins
            rate_rows.append({"method": method, "actual_fits_planned": n_jobs, "seconds_per_step": q,
                              "probe_actual_steps": p["fit"].get("actual_steps", 0), "full_cap": cap})
        total = fit_cost + call_overhead + pred_cost
        output.append({"model": model, "full_cap_fit_seconds": fit_cost, "fit_call_overhead_seconds": call_overhead,
                       "dev_and_reserved_prediction_seconds": pred_cost, "unbuffered_seconds": total,
                       "planning_seconds_with_buffer": total * (1 + buffer_fraction), "rates": rate_rows})
    return {"s300_actual_fit_hours": historical / 3600, "linear_double_fit_reference_hours_not_eta": 2 * historical / 3600,
            "s600_probe_projection_hours": sum(x["unbuffered_seconds"] for x in output) / 3600,
            "planning_hours_with_buffer": sum(x["planning_seconds_with_buffer"] for x in output) / 3600,
            "buffer_fraction": buffer_fraction, "models": output,
            "projection_method": "S600 probe seconds/actual step x frozen production caps and actual shape-allowed jobs; largest-local-cluster rate used for every local cluster; no extra doubling of S600 rates",
            "historical_reference_is_measured_s600": False, "guaranteed_wall_time": False,
            "limitations": ["Short probes include cold-start and sparse validation; early stopping may differ", "GPU sharing may change elapsed time without any foreign-process query", "Planning margin is an allowance, not a bound; comparison/collection/retries can take additional time"]}


def budget(plan, root, cfg, refs):
    prep = prepared(plan)
    verify_local_seal(plan, "PROBE_SEAL.json")
    probes = []
    for p in sorted((plan / "probe").glob("*/PROBE_COMPLETE.json")):
        probes.append(verify_local_seal(p.parent, p.name))
    must(len(probes) == 32, "All 32 technical states are required before budgeting")
    shapes = read_json(prep / "SHAPE_SUMMARY.json")
    shape_allowed = {(x["model"], int(x["cluster"])): x["disposition"] == "FIT_ALLOWED" for x in shapes["rows"]}
    support = read_json(prep / "SUPPORT_AUDIT.json")
    good_origins = sum(support["splits"][role]["candidate_origins"] - support["splits"][role]["incomplete_panel_history_origins"] for role in ("DEV", "RESERVED"))
    report = calculate_budget(read_json(refs / "S300_RUNTIME_COST_REFERENCE.json")["job_details"], probes, shape_allowed,
                              read_json(plan / "BASE_CONFIG.json")["model_settings"], good_origins, cfg["cost_buffer_fraction"])
    now = datetime.now(timezone.utc)
    finish = now + timedelta(hours=report["planning_hours_with_buffer"])
    within = report["planning_hours_with_buffer"] <= cfg["budget_hours"]
    deadline = datetime.fromisoformat(cfg["deadline_kst"])
    report.update(schema="JEET_VEA_S600_MEASURED_COST_V1", generated_utc=v2.utc(), budget_hours=cfg["budget_hours"],
                  within_72_hour_budget=within, planning_finish_if_started_now_kst=finish.astimezone(KST).isoformat(),
                  experiment_finish_target_kst=deadline.isoformat(), within_primary_experiment_target=finish <= deadline,
                  status="PASS" if within and finish <= deadline else "HOLD_BUDGET_OR_SCHEDULE", selected_sample="S600",
                  forecast_errors_used=False, old_budget_report_modified=False, good_dev_and_reserved_origins=good_origins,
                  actual_production_fits_completed=0)
    out = new_dir(plan / "budgets", "BUDGET_")
    v2.dump_json(out / "BUDGET_REPORT.json", report)
    state_update(plan, budget_relative=out.relative_to(plan).as_posix())
    print("S600 planning hours with 25%% allowance: %.3f; status=%s; finish(KST)=%s" %
          (report["planning_hours_with_buffer"], report["status"], report["planning_finish_if_started_now_kst"]), flush=True)
    return report


def frozen_run(root, plan, cfg, *, runtime=False):
    pc = verify_plan_code(root, plan, cfg)
    state = read_json(plan / "PLAN_STATE.json")
    must(state.get("run_relative"), "No S600 run frozen. Complete Prepare/Probe/Budget/Freeze first")
    run = safe_child(root, state["run_relative"])
    must(run.parent == (root / "vea/results/forecast_v2").resolve() and run.name.startswith("VEA_FORECAST_S600_MAIN_"), "S600 run path is outside its designated scope")
    c = v2.read_contract(run, require_runtime=runtime)
    must(c["sample"] == "S600" and c["stage"] == "main" and c["models"] == v2.MODELS and c["seeds"] == v2.SEEDS, "S600 scope changed")
    scope = c["budget_report"]["s600_extension"]
    must(scope["plan_signature"] == pc["plan_signature"] and scope["extension_sources"] == extension_identity(root), "S600 frozen extension identity changed")
    must(scope["parent_s300_signature"] == cfg["s300_experiment_signature"], "Wrong S600 parent")
    base = read_json(plan / "BASE_CONFIG.json")
    for field in ("model_settings", "training_policy", "mask_policy"):
        must(c[field] == base[field], "Frozen S600 scientific policy changed: " + field)
    return run, c


def freeze(root, plan, cfg, refs, s300, popdir, args):
    pc = verify_plan_code(root, plan, cfg)
    prep = prepared(plan)
    state = read_json(plan / "PLAN_STATE.json")
    if state.get("run_relative"):
        run, c = frozen_run(root, plan, cfg)
        print("Existing exact S600 frozen run reused: " + str(run), flush=True)
        return run, c
    # Detect a previous interrupted creation before creating any duplicate state.
    orphan = []
    for p in (root / "vea/results/forecast_v2").glob("VEA_FORECAST*MAIN_*/RUN_CONTRACT.json"):
        c = read_json(p)
        if c.get("sample") == "S600":
            orphan.append(p.parent)
    must(not orphan, "An unregistered S600 run already exists: " + str(orphan) + ". Preserve it; repair the plan binding rather than create a duplicate")
    c300, _, cache = parent_check(cfg, refs, s300)
    must(not cache["missing"], "S300 prediction caches disappeared after preparation; restore the exact files before S600 freeze")
    observed_runtime = v2.runtime()
    must(v2.runtime_key(observed_runtime) == c300["runtime_contract"], "Environment changed after preparation/probe; restore the recorded packages before S600 freeze")
    report = budget(plan, root, cfg, refs)  # Refresh ETA using already measured probe; no new fits.
    must(report["status"] == "PASS", "Measured plan exceeds the declared 72h budget or Dec09 finish target. Keep budget report; no settings changed and no production run created")
    pop = Population(popdir)
    basepath = plan / "BASE_CONFIG.json"
    base = v2.load_config(basepath)
    report["s600_extension"] = {"plan_relative": rel(root, plan), "plan_signature": pc["plan_signature"],
        "parent_s300_signature": cfg["s300_experiment_signature"], "extension_sources": extension_identity(root),
        "reference_manifest_sha256": cfg["reference_manifest_sha256"], "preparation_seal_sha256": sha256(prep / "PREPARED.json"),
        "probe_seal_sha256": sha256(plan / "PROBE_SEAL.json"), "membership_fixed_before_s300_results": True,
        "expansion_decision_after_s300_reserved": True, "comparison_definition": "old S300 caches and S600 forecasts on exact common site/origin/horizon/targets; no refit of S300"}
    run, c = v2.create_experiment(root, pop, base, basepath, "main", pc["device_policy"], "S600", report, cfg["development_change_reason"])
    renamed = run.with_name(run.name.replace("VEA_FORECAST_MAIN_", "VEA_FORECAST_S600_MAIN_", 1))
    run.rename(renamed)
    run = renamed
    for p in (prep / "shape_preflight").glob("*.json"):
        target = run / "shape_preflight" / p.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, target)
    v2.dump_json(run / "S600_EXTENSION_LINEAGE.json", report["s600_extension"])
    state_update(plan, phase="FROZEN", run_relative=rel(root, run), experiment_signature=c["experiment_signature"])
    v2.refresh(run, c)
    print("S600 MAIN FROZEN: " + str(run), flush=True)
    return run, c


def progress_report(plan, run, c):
    rows = read_csv(run / "JOB_REGISTER.csv")
    done = [r for r in rows if r["status"] in v2.TERMINAL_OK]
    fit_seconds = sum(float(r["fit_seconds"] or 0) for r in done)
    counts = Counter(r["status"] for r in rows)
    estimate = c["budget_report"]["planning_hours_with_buffer"]
    report = {"utc": v2.utc(), "counts": dict(counts), "logical_processed": len(done), "logical_expected": 384,
              "actual_completed_fits": counts["COMPLETE"], "structural_fallbacks": counts["FALLBACK_GLOBAL"],
              "actual_successful_fit_hours": fit_seconds / 3600, "frozen_planning_hours_with_buffer": estimate,
              "not_an_optimizer_continuation": True, "new_independent_holdout": False,
              "deadline_kst": "2026-12-09T23:59:59+09:00", "estimate_not_a_guarantee": True}
    v2.dump_json(plan / "PROGRESS.json", report)
    return report


def safe_collect(root, plan, cfg):
    """Read-only snapshots of source runs; ALL metric files included without cap."""
    state = read_json(plan / "PLAN_STATE.json")
    run = safe_child(root, state["run_relative"]) if state.get("run_relative") else None
    verification = {"status": "PREPARATION_OR_PARTIAL", "scientific_complete": False}
    if run and (run / "RUN_CONTRACT.json").is_file():
        try:
            verification = v2.verify_run(run)
        except Exception as exc:
            verification = {"status": "VERIFICATION_FAILED_PRESERVED", "error": str(exc), "scientific_complete": False}
    comparison_verification = {"status": "NOT_COMPLETED"}
    if (plan / "comparison/LATEST_COMPLETE.json").exists():
        try:
            from vea_s600_compare_v1 import verify_comparison
            checked = verify_comparison(plan / "comparison")
            comparison_verification = {k: v for k, v in checked.items() if k != "completion"}
        except Exception as exc:
            comparison_verification = {"status": "VERIFICATION_FAILED_PRESERVED", "error": str(exc)}
    files = []
    excluded = []
    for prefix, folder in (("s600_plan", plan), ("s600_main", run)):
        if folder is None:
            continue
        for p in sorted(folder.rglob("*")):
            if not p.is_file():
                continue
            name = p.relative_to(folder).as_posix()
            # These are full-resume artifacts; evidence remains separate from backups.
            if ("predictions" in p.relative_to(folder).parts or p.suffix in (".pt", ".ckpt", ".npy", ".zip")
                    or "__pycache__" in p.parts or ".tmp." in p.name):
                excluded.append({"path": prefix + "/" + name, "size": p.stat().st_size, "reason": "LOCAL_RESUME_OR_TEMP_ARTIFACT"})
            else:
                files.append((prefix + "/" + name, p))
    refs = safe_child(root, cfg["authority_reference"])
    for p in refs.rglob("*"):
        if p.is_file():
            files.append(("authority/" + p.relative_to(refs).as_posix(), p))
    for filename in list(NEW_FILES) + ["vea/code/" + name for name in cfg["original_source_hashes"]]:
        p = root / filename
        if p.is_file():
            files.append(("installed_source/" + filename, p))
    # Copy the known own console logs; never enumerate processes or unrelated roots.
    logs = {}
    for folder in (plan, run):
        if folder and (folder / "CONSOLE_LOG_REFERENCES.json").exists():
            for r in read_json(folder / "CONSOLE_LOG_REFERENCES.json"):
                p = Path(r["source_path"]).resolve()
                if p.is_relative_to((root / ".local/forecast_console").resolve()) and p.is_file():
                    logs[str(p)] = p
    current_log = os.environ.get("VEA_S600_CONSOLE_LOG")
    if current_log:
        p = Path(current_log).resolve()
        if p.is_relative_to((root / ".local/forecast_console").resolve()) and p.is_file():
            logs[str(p)] = p
    # Active wrapper log is copied first; its immutable snapshot is hashed/packed.
    snapshot_dir = new_dir(root / ".local/s600_collection_snapshots", "SNAPSHOT_")
    for p in logs.values():
        target = snapshot_dir / p.name
        shutil.copyfile(p, target)
        files.append(("console_logs/" + p.name, target))
    missing_required = []
    if run:
        for role, completed_name in (("DEV", "DEV_COMPLETE.json"), ("RESERVED", "RESERVED_COMPLETE.json")):
            if (run / completed_name).exists():
                for suffix in METRICS:
                    target = run / "metrics" / (role + "_" + suffix)
                    if not target.is_file():
                        missing_required.append(str(target))
    identity = [(name, p.stat().st_size, sha256(p)) for name, p in files]
    must(len({name.casefold() for name, _, _ in identity}) == len(identity), "Duplicate evidence archive names")
    outdir = root / "vea/results/s600_expansion_v1/evidence"
    outdir.mkdir(parents=True, exist_ok=True)
    basename = (run.name if run else plan.name) + "_REVIEW_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
    destination = outdir / (basename + ".zip")
    temp = destination.with_name(destination.name + ".tmp")
    manifest = {"schema": "JEET_VEA_S600_REVIEW_ARCHIVE_V1", "created_utc": v2.utc(), "plan_id": plan.name,
                "run_id": run.name if run else None, "verification": verification,
                "common_key_comparison_verification": comparison_verification,
                "files": [{"path": name, "size": size, "sha256": digest} for name, size, digest in identity],
                "excluded": excluded, "mandatory_metric_size_cap_bytes": None,
                "missing_required_metrics": missing_required, "partial_evidence_preserved": True,
                "status": "INCOMPLETE_REQUIRED_METRICS" if missing_required else "COMPLETE_COLLECTION",
                "full_execution_backup": False, "full_resume_requires": ["Population arrays", "entire S300 and S600 run directories including prediction caches and weights", "plan directory", "matching source and Python environment"],
                "console_log_footer_after_snapshot_may_be_absent": True}
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        for name, p in files:
            z.write(p, name)
        z.writestr("EVIDENCE_MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    with zipfile.ZipFile(temp) as z:
        must(z.testzip() is None, "Collected archive CRC failed")
        for record in manifest["files"]:
            h = hashlib.sha256()
            with z.open(record["path"]) as source:
                for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
                    h.update(chunk)
            must(h.hexdigest() == record["sha256"], "File changed while collecting: " + record["path"])
    os.replace(temp, destination)
    destination.with_suffix(".zip.sha256").write_text(sha256(destination) + "  " + destination.name + "\n", encoding="utf-8")
    print("UPLOAD THIS ZIP: " + str(destination), flush=True)
    print("UPLOAD SHA256: " + str(destination.with_suffix(".zip.sha256")), flush=True)
    return destination, manifest


def print_status(root, plan):
    marker = root / ".local/vea-active-run.json"
    print("Active marker: " + (json.dumps(read_json(marker), ensure_ascii=False) if marker.exists() else "absent"), flush=True)
    if plan:
        print("S600 plan: " + str(plan), flush=True)
        state = read_json(plan / "PLAN_STATE.json")
        print(json.dumps(state, ensure_ascii=False, indent=2), flush=True)
        if state.get("run_relative"):
            run = safe_child(root, state["run_relative"])
            print("S600 exact run: " + str(run), flush=True)
            if (run / "STATE.json").exists():
                print(json.dumps(read_json(run / "STATE.json"), ensure_ascii=False), flush=True)


def dispatch(args):
    action = args.action.lower()
    must(args.max_jobs is None or args.max_jobs > 0, "MaxJobs must be positive")
    root, cfg, refs, s300, popdir = context(args, strict=action not in ("status", "collect", "packtransfer", "unlock"))
    if action == "unlock":
        v2.unlock(root)
        return 0
    if action == "status":
        print_status(root, get_plan(root, args, required=False))
        return 0
    plan = get_plan(root, args, required=action not in ("prepare", "check"))
    with v2.workspace_lock(root, "s600_" + action, plan):
        if action == "check":
            c, base, cache = parent_check(cfg, refs, s300)
            print(json.dumps({"status": "PASS" if not cache["missing"] else "MISSING_CACHE", "s300_signature": c["experiment_signature"],
                              "cache_inventory": cache, "new_training": False, "s300_modified": False}, ensure_ascii=False, indent=2))
            must(not cache["missing"], "Restore the specifically listed S300 RESERVED prediction caches; monthly summaries cannot replace them")
            return 0
        if action == "prepare":
            plan = prepare(root, cfg, refs, s300, popdir, args)
            safe_collect(root, plan, cfg)
            return 0
        if action in ("collect", "packtransfer"):
            # PackTransfer is a complete review-evidence package, not a full weights backup.
            _, manifest = safe_collect(root, plan, cfg)
            return 2 if manifest["missing_required_metrics"] else 0
        verify_plan_code(root, plan, cfg)
        v2.record_console_reference(plan, root)
        if action == "probe":
            result = probe(plan, root, cfg, popdir, args)
            safe_collect(root, plan, cfg)
            return result
        if action == "budget":
            if read_json(plan / "PLAN_STATE.json").get("run_relative"):
                _, frozen = frozen_run(root, plan, cfg)
                print(json.dumps({"status": "FROZEN_BUDGET_REUSED", "budget": frozen["budget_report"]}, ensure_ascii=False, indent=2), flush=True)
                return 0
            report = budget(plan, root, cfg, refs)
            safe_collect(root, plan, cfg)
            return 0 if report["status"] == "PASS" else 3
        if action == "freeze":
            freeze(root, plan, cfg, refs, s300, popdir, args)
            safe_collect(root, plan, cfg)
            return 0
        run, c = frozen_run(root, plan, cfg, runtime=action in ("train", "calibrate", "final", "alldev"))
        v2.record_console_reference(run, root)
        if args.device:
            must(args.device == read_json(plan / "PLAN_CONTRACT.json")["device_policy"], "Device policy is frozen in this plan; no silent per-action override")
        if action == "verify":
            print(json.dumps(v2.verify_run(run, source=True), ensure_ascii=False, indent=2), flush=True)
            return 0
        if action == "compare":
            from vea_s600_compare_v1 import compare_runs
            result = compare_runs(root, s300, run, plan / "comparison")
            state_update(plan, comparison_complete=True)
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
            safe_collect(root, plan, cfg)
            return 0
        with v2.heartbeat("verify accepted Population for frozen S600 work"):
            pop = Population(popdir)
        must(pop.sample("S600")["ids"] == c["site_ids"], "Frozen S600 sample changed")
        forward = SimpleNamespace(models=None, seeds=None, max_jobs=args.max_jobs, retry_failed=args.retry_failed, device=None)
        if action in ("train", "alldev"):
            result = v2.execute_jobs(run, pop, c, forward)
            progress_report(plan, run, c)
            if result:
                safe_collect(root, plan, cfg)
                return result
            status = read_json(run / "STATE.json")
            if action == "train" or not status["all_training_and_dev_jobs_complete"]:
                safe_collect(root, plan, cfg)
                return 0
            v2.calibrate(run, pop, c)
            state_update(plan, phase="DEV_COMPLETE")
        elif action == "calibrate":
            v2.calibrate(run, pop, c)
            state_update(plan, phase="DEV_COMPLETE")
        elif action == "final":
            result = v2.final_evaluation(run, pop, c, forward)
            state_update(plan, phase=read_json(run / "STATE.json")["status"])
            progress_report(plan, run, c)
            safe_collect(root, plan, cfg)
            return result
        else:
            raise v2.ForecastError("Unhandled S600 action")
        progress_report(plan, run, c)
        print_status(root, plan)
        safe_collect(root, plan, cfg)
        return 0


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--action", required=True, type=str.lower, choices=ACTIONS)
    p.add_argument("--root", required=True)
    for option in ("config", "plan-dir", "run-dir", "population-dir", "s300-dir"):
        p.add_argument("--" + option)
    p.add_argument("--max-jobs", type=int)
    p.add_argument("--retry-failed", action="store_true")
    p.add_argument("--device", choices=("auto", "cpu", "cuda"))
    return p


def main():
    args = parser().parse_args()
    try:
        print("VEA fixed S600 extension " + VERSION + " | action=" + args.action + " | utc=" + v2.utc(), flush=True)
        return dispatch(args)
    except KeyboardInterrupt:
        print("Interrupted. Completed work is preserved. Use Status, then Unlock only if the recorded own process is dead. Retry incomplete fits with -RetryFailed.", flush=True)
        return 130
    except Exception as exc:
        print("ERROR: " + type(exc).__name__ + ": " + str(exc), flush=True)
        traceback.print_exc()
        print("Preserve this console log. Collect/PackTransfer recovers partial evidence; no S300 or scientific setting was overwritten.", flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
