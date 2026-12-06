"""Read-only, standard-library collector for completed VEA experiments.

The caller supplies a byte-preserving, stable-read copier with size limits.
No original experiment module is imported and no Collect/Refresh action runs.
All semantic checks use captured files in the new archive destination.
"""
from __future__ import annotations

from collections import Counter
import csv
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat


VERSION = "1.0.0"


class SnapshotError(RuntimeError):
    pass


def _must(condition, message):
    if not condition:
        raise SnapshotError(message)


def _relative(value):
    _must(isinstance(value, str) and value and "\\" not in value,
          "Use a portable, nonempty relative path.")
    p = PurePosixPath(value)
    _must(not p.is_absolute() and str(p) == value and all(x not in ("", ".", "..") for x in p.parts),
          "Unsafe relative path: " + value)
    _must(not any(ord(c) < 32 or c in '<>:"|?*' for c in value), "Nonportable path: " + value)
    _must(all(x.rstrip(" .") == x for x in p.parts), "Nonportable trailing path characters: " + value)
    return value


def _path(base, relative):
    result = Path(base).joinpath(*_relative(relative).split("/"))
    for candidate in (result, *result.parents):
        if candidate.exists() or candidate.is_symlink():
            information = candidate.lstat()
            _must(not stat.S_ISLNK(information.st_mode)
                  and not bool(getattr(information, "st_file_attributes", 0) & 0x400),
                  "Linked/reparse source or destination is not supported: " + str(candidate))
    return result


def _read_json(path):
    with Path(path).open("r", encoding="utf-8-sig") as stream:
        return json.load(stream)


def _object_sha(value):
    content = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def _record(value):
    """Normalize declared records without inventing a missing size/hash/path."""
    _must(isinstance(value, dict), "Manifest entry must be an object.")
    paths = [value[k] for k in ("path", "relative_path") if k in value]
    sizes = [value[k] for k in ("size", "bytes", "size_bytes") if k in value]
    _must(paths and len(set(paths)) == 1, "Missing/ambiguous manifest relative path.")
    _must(sizes and len(set(sizes)) == 1 and isinstance(sizes[0], int) and not isinstance(sizes[0], bool)
          and sizes[0] >= 0, "Missing/ambiguous manifest byte size.")
    digest = value.get("sha256")
    _must(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None,
          "Missing/invalid manifest SHA256.")
    return {"path": _relative(paths[0]), "size": sizes[0], "sha256": digest}


def _record_map(values):
    _must(isinstance(values, list), "Manifest records must be a list.")
    output = {}
    folded = set()
    for value in values:
        record = _record(value)
        key = record["path"]
        _must(key not in output and key.casefold() not in folded,
              "Duplicate manifest path: " + key)
        output[key] = record
        folded.add(key.casefold())
    return output


class _Capture:
    def __init__(self, root, destination, copier):
        self.root = Path(root)
        self.destination = Path(destination)
        self.copier = copier
        self.files = {}

    def put(self, source, relative, category, expected=None, provenance=None):
        relative = _relative(relative)
        _must(relative not in self.files, "Duplicate archive destination: " + relative)
        source = _path(Path(source).parent, Path(source).name)
        _must(source.is_file(), "Required completed file is missing: " + str(source))
        result = self.copier(source, relative, category, expected=expected, provenance=provenance)
        _must(isinstance(result, dict) and isinstance(result.get("size"), int)
              and isinstance(result.get("sha256"), str), "Copier must return size and sha256.")
        final = _path(self.destination, relative)
        _must(final.is_file() and final.stat().st_size == result["size"], "Copier did not produce the declared file: " + relative)
        if expected:
            if "size" in expected:
                _must(result["size"] == expected["size"], "Copied size differs: " + relative)
            if "sha256" in expected:
                _must(result["sha256"] == expected["sha256"], "Copied SHA256 differs: " + relative)
        self.files[relative] = {"path": relative, "size": result["size"], "sha256": result["sha256"]}
        return self.files[relative]

    def read(self, relative):
        _must(relative in self.files, "Read must use a captured file: " + relative)
        return _read_json(_path(self.destination, relative))

    def verify_declared(self, prefix, record):
        record = _record(record)
        relative = prefix + record["path"]
        _must(relative in self.files, "Declared result was not captured: " + relative)
        actual = self.files[relative]
        _must(actual["size"] == record["size"] and actual["sha256"] == record["sha256"],
              "Captured result differs from its completion seal: " + relative)


def _omittable_model_artifact(path):
    return path.startswith("predictions/") or PurePosixPath(path).suffix.lower() in (".pt", ".ckpt", ".npy")


def _collect_s300(capture, package, scope):
    settings = scope["s300"]
    source = _path(capture.root, settings["run_relative"])
    prefix = "results/s300/"
    selected = _record_map(_read_json(_path(package, "references/S300_SELECTED_FILES.json")))
    _must(len(selected) == settings["counts"]["selected_files"], "S300 selection count differs from the package scope.")
    for name, record in selected.items():
        _must(not _omittable_model_artifact(name), "Weight/prediction artifact cannot be selected: " + name)
        current_operational = name in ("STATE.json", "JOB_REGISTER.csv")
        capture.put(_path(source, name), prefix + name, "S300_COMPLETED_RESULT",
                    expected=None if current_operational else record,
                    provenance={"run_id": PurePosixPath(settings["run_relative"]).name,
                                "pin": "CURRENT_OPERATIONAL_STATE_SEMANTICS" if current_operational else "KNOWN_COMPLETED_RESULT_SHA256"})

    contract = capture.read(prefix + "RUN_CONTRACT.json")
    identity = capture.read(prefix + "RUN_CONTRACT_IDENTITY.json")
    signature = settings["experiment_signature"]
    _must(contract.get("experiment_signature") == signature
          and _object_sha({k: v for k, v in contract.items() if k != "experiment_signature"}) == signature,
          "S300 experiment signature differs.")
    _must(capture.files[prefix + "RUN_CONTRACT.json"]["sha256"] == settings["contract_sha256"] == identity.get("sha256")
          and identity.get("experiment_signature") == signature, "S300 contract identity differs.")
    _must(contract.get("sample") == "S300" and contract.get("stage") == "main" and contract.get("unit") == "kW",
          "The selected completed experiment is not the accepted S300 main.")
    _must(capture.files[prefix + "DEV_COMPLETE.json"]["sha256"] == settings["dev_seal_sha256"]
          and capture.files[prefix + "RESERVED_COMPLETE.json"]["sha256"] == settings["reserved_seal_sha256"],
          "S300 completion seals differ.")
    input_manifest = capture.read(prefix + "INPUT_AND_KEYS_MANIFEST.json")
    _must(capture.files[prefix + "INPUT_AND_KEYS_MANIFEST.json"]["sha256"]
          == identity.get("input_and_keys_manifest_sha256"), "S300 input/key manifest differs.")
    for record in input_manifest["files"]:
        capture.verify_declared(prefix, record)

    dev = capture.read(prefix + "DEV_COMPLETE.json")
    reserved = capture.read(prefix + "RESERVED_COMPLETE.json")
    _must(dev.get("experiment_signature") == reserved.get("experiment_signature") == signature,
          "Completion receipt belongs to a different experiment.")
    _must(dev.get("all_declared_jobs_included") is True and dev.get("summary_status") == "COMPLETE"
          and dev.get("reserved_predictions_or_errors_used") is False and reserved.get("no_model_refit") is True,
          "S300 completion scope is inconsistent.")
    for seal in (dev, reserved):
        for record in seal["artifacts"]:
            capture.verify_declared(prefix, record)
        _must(seal.get("calibration_sha256") == capture.files[prefix + "CALIBRATION.json"]["sha256"],
              "Completion calibration hash differs.")

    jobs = contract["jobs"]
    expected_states = settings["expected_states"]
    _must(len(jobs) == expected_states and len({j["job_id"] for j in jobs}) == expected_states,
          "S300 declared job matrix differs.")
    done_counts = Counter()
    omitted = []
    for job in jobs:
        job_id = job["job_id"]
        _relative(job_id)
        _must("/" not in job_id, "Invalid job identifier.")
        name = "jobs/" + job_id + "/DONE.json"
        done = capture.read(prefix + name)
        _must(done.get("job") == job and done.get("experiment_signature") == signature
              and done.get("status") in ("COMPLETE", "FALLBACK_GLOBAL"), "S300 completed job differs: " + job_id)
        done_counts[done["status"]] += 1
        for value in done["artifacts"]:
            record = _record(value)
            if _omittable_model_artifact(record["path"]):
                omitted.append({**record, "declared_by": name, "reason": "WEIGHTS_OR_PREDICTION_TENSOR_NOT_READ_OR_ARCHIVED"})
            else:
                capture.verify_declared(prefix, record)
        final_name = "reserved_jobs/" + job_id + ".json"
        final = capture.read(prefix + final_name)
        _must(final.get("job") == job and final.get("experiment_signature") == signature
              and final.get("status") == "COMPLETE", "S300 RESERVED receipt differs: " + job_id)
        for value in final["artifacts"]:
            record = _record(value)
            _must(_omittable_model_artifact(record["path"]), "Unexpected RESERVED receipt artifact: " + record["path"])
            omitted.append({**record, "declared_by": final_name, "reason": "PREDICTION_TENSOR_NOT_READ_OR_ARCHIVED"})
    _must(dict(done_counts) == settings["status_counts"], "S300 actual fit/fallback counts differ.")
    state = capture.read(prefix + "STATE.json")
    _must(state.get("run_id") == PurePosixPath(settings["run_relative"]).name
          and state.get("experiment_signature") == signature and state.get("sample") == "S300"
          and state.get("status") == "RESERVED_COMPLETE" and state.get("counts") == dict(done_counts)
          and state.get("expected_states") == expected_states
          and all(state.get(k) is True for k in ("all_training_and_dev_jobs_complete", "dev_calibration_complete", "reserved_complete")),
          "Captured S300 STATE is not the declared completed state.")
    with _path(capture.destination, prefix + "JOB_REGISTER.csv").open("r", encoding="utf-8-sig", newline="") as stream:
        register = list(csv.DictReader(stream))
    register_by_id = {row["job_id"]: row for row in register}
    _must(len(register) == len(register_by_id) == expected_states
          and Counter(row["status"] for row in register) == done_counts, "S300 job register count/status differs.")
    for job in jobs:
        row = register_by_id.get(job["job_id"])
        _must(row is not None, "S300 job register misses a declared job.")
        for key in ("model", "seed", "method", "cluster", "n_training_sites"):
            expected = "" if job[key] is None else str(job[key])
            _must(row.get(key) == expected, "S300 register job identity differs: " + job["job_id"])
        _must(row["status"] == capture.read(prefix + "jobs/" + job["job_id"] + "/DONE.json")["status"],
              "S300 register and job completion disagree.")
    metrics = _record_map(settings["metric_files"])
    _must(len(metrics) == 8, "All eight sealed DEV/RESERVED metric files are required.")
    for record in metrics.values():
        capture.verify_declared(prefix, record)
    return {"status": "PASS", "run_relative": settings["run_relative"], "experiment_signature": signature,
            "selected_files": len(selected), "actual_fit_and_fallback_counts": dict(done_counts),
            "metric_files": list(metrics.values()), "omitted_artifacts": omitted,
            "weights_or_prediction_contents_verified": False, "contract": contract}


def _collect_population(capture, package, scope):
    settings = scope["population"]
    source = _path(capture.root, settings["run_relative"])
    prefix = "results/population/"
    capture.put(_path(source, "MANIFEST.json"), prefix + "MANIFEST.json", "POPULATION_MANIFEST",
                expected={"sha256": settings["manifest_sha256"]})
    manifest = capture.read(prefix + "MANIFEST.json")
    records = _record_map(manifest["files"])
    selected = _record_map(_read_json(_path(package, "references/POPULATION_SELECTED_FILES.json")))
    _must(len(records) == settings["full_manifest_count"]
          and manifest.get("run_id") == PurePosixPath(settings["run_relative"]).name
          and manifest.get("scientific_signature") == settings["scientific_signature"],
          "Population manifest identity/count differs.")
    expected_excluded = _record_map(settings["excluded_from_manifest"])
    _must(set(records) == set(selected) | set(expected_excluded) and not set(selected) & set(expected_excluded),
          "Population selected/excluded inventory differs.")
    for name, record in selected.items():
        _must(records.get(name) == record, "Population selected file is not exactly in the original manifest: " + name)
        _must(not name.startswith("arrays/"), "Population raw arrays cannot be selected.")
        capture.put(_path(source, name), prefix + name, "POPULATION_COMPLETED_METADATA", expected=record)
    for name, record in expected_excluded.items():
        _must(records[name] == record and name.startswith("arrays/"), "Population omitted array declaration differs.")
    capture.put(_path(source, "COMPLETE.json"), prefix + "COMPLETE.json", "POPULATION_COMPLETION")
    complete = capture.read(prefix + "COMPLETE.json")
    _must(complete.get("run_id") == manifest["run_id"] and complete.get("action") == "run"
          and complete.get("manifest_sha256") == settings["manifest_sha256"]
          and complete.get("scientific_signature") == settings["scientific_signature"],
          "Population completion marker differs.")
    signature = capture.read(prefix + "SCIENTIFIC_SIGNATURE.json")
    _must(signature.get("sha256") == settings["scientific_signature"]
          and _object_sha(signature["components"]) == settings["scientific_signature"],
          "Population scientific signature differs.")
    summary = capture.read(prefix + "SUMMARY.json")
    _must(summary.get("status") == "COMPLETE" and summary.get("run_id") == manifest["run_id"]
          and summary.get("scientific_signature") == settings["scientific_signature"],
          "Population summary is not the completed accepted run.")
    audit = summary.get("prior_audit", {})
    _must(audit.get("run_id") == PurePosixPath(scope["raw_audit"]["run_relative"]).name
          and audit.get("manifest_sha256") == scope["raw_audit"]["manifest_sha256"],
          "Population prior-audit reference differs from the selected audit.")
    return {"status": "PASS", "run_relative": settings["run_relative"],
            "scientific_signature": settings["scientific_signature"], "selected_manifest_files": len(selected),
            "omitted_arrays": [{**r, "contents_read_or_verified": False} for r in expected_excluded.values()],
            "historical_s600_membership_in_population_included": "S600_IDS.csv" in selected,
            "source_hashes": signature["components"]["code_sha256"]}


def _collect_audit(capture, scope):
    settings = scope["raw_audit"]
    source = _path(capture.root, settings["run_relative"])
    if not source.exists():
        return {"status": "OPTIONAL_MISSING", "run_relative": settings["run_relative"],
                "reason": "Exact historical audit folder was not present; no alternative/latest folder selected."}
    _must(source.is_dir(), "Audit source path must be a directory.")
    prefix = "results/data_audit/"
    capture.put(_path(source, "MANIFEST.json"), prefix + "MANIFEST.json", "RAW_AUDIT_MANIFEST",
                expected={"sha256": settings["manifest_sha256"]})
    manifest = capture.read(prefix + "MANIFEST.json")
    values = manifest.get("files", manifest.get("artifacts"))
    records = _record_map(values)
    _must(len(records) == settings["full_manifest_count"]
          and set(records) == set(settings["expected_manifest_names"]), "Raw-audit manifest inventory differs.")
    for name, record in records.items():
        capture.put(_path(source, name), prefix + name, "RAW_AUDIT_COMPLETED_RESULT", expected=record)
    capture.put(_path(source, "COMPLETE.json"), prefix + "COMPLETE.json", "RAW_AUDIT_COMPLETION")
    complete = capture.read(prefix + "COMPLETE.json")
    summary = capture.read(prefix + "SUMMARY.json")
    run_id = PurePosixPath(settings["run_relative"]).name
    _must(complete.get("run_id") == run_id and complete.get("action") == settings["completed_action"]
          and complete.get("manifest_sha256") == settings["manifest_sha256"], "Audit completion marker differs.")
    _must(summary.get("run_id") == run_id and summary.get("status") == settings["summary_status"],
          "Audit summary is not the completed accepted run.")
    return {"status": "PASS", "run_relative": settings["run_relative"], "manifest_files": len(records),
            "manifest_sha256": settings["manifest_sha256"], "summary": summary}


def _find_named_hashes(value, filename):
    found = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key == filename:
                candidate = child.get("sha256") if isinstance(child, dict) else child
                if isinstance(candidate, str) and re.fullmatch(r"[0-9a-f]{64}", candidate):
                    found.add(candidate)
            found.update(_find_named_hashes(child, filename))
    elif isinstance(value, list):
        for child in value:
            found.update(_find_named_hashes(child, filename))
    return found


def _collect_sources(capture, scope, s300, population, audit):
    required = scope["critical_source_pins"]
    _must(len(required) == 7, "The seven accepted scientific source files are required.")
    sources = []
    missing = []
    for expected in required:
        relative = _relative(expected["path"])
        name = PurePosixPath(relative).name
        authority_hash = s300["contract"]["source_hashes"].get(name) or population["source_hashes"].get(name)
        _must(authority_hash == expected["sha256"], "Scientific source pin differs from its archived run authority: " + relative)
        sources.append(capture.put(_path(capture.root, relative), "source/" + relative, "EXECUTED_SCIENTIFIC_SOURCE",
                                   expected=expected, provenance={"original_relative_path": relative, "authority": expected["authority"]}))
    required_paths = {x["path"] for x in required}
    audit_hashes = _find_named_hashes(audit.get("summary", {}), "vea_data_audit_v1.py")
    _must(len(audit_hashes) <= 1, "Raw-audit source hash is ambiguous in its completed summary.")
    for relative in scope["support_source_allowlist"]:
        relative = _relative(relative)
        _must(relative not in required_paths and "s600" not in relative.casefold()
              and not any(part.casefold() in ("inputs", "cache", "results", ".local", "eweld", "reference_source")
                          for part in PurePosixPath(relative).parts), "Excluded/duplicate source scope: " + relative)
        path = _path(capture.root, relative)
        if not path.exists():
            missing.append({"path": relative, "status": "OPTIONAL_MISSING"})
            continue
        _must(path.is_file(), "Support source is not a regular file: " + relative)
        renamed = {".gitattributes": "repository_metadata/ROOT_GITATTRIBUTES.txt",
                   ".gitignore": "repository_metadata/ROOT_GITIGNORE.txt"}
        target = renamed.get(relative, "source/" + relative)
        expected = None
        authority = "CURRENT_SOURCE_SNAPSHOT_NOT_ASSERTED_AS_EXECUTION_TIME_BYTES"
        if relative == "vea/code/vea_data_audit_v1.py" and audit_hashes:
            expected = {"sha256": next(iter(audit_hashes))}
            authority = "ARCHIVED_RAW_AUDIT_SUMMARY_SOURCE_HASH"
        sources.append(capture.put(path, target, "SUPPORT_SOURCE_SNAPSHOT", expected=expected,
                                   provenance={"original_relative_path": relative, "authority": authority}))
    return {"status": "PASS", "critical_sources": len(required), "captured_files": len(sources),
            "optional_missing": missing, "audit_source_hash_bound": bool(audit_hashes)}


def collect_completed(root: Path, destination: Path, package: Path, scope: dict, copier):
    """Capture only the explicitly completed VEA lineage and return its audit.

    copier(source_path, archive_relative_path, category, expected=None,
           provenance=None) must preserve bytes and return {size, sha256, ...}.
    Caller owns destination creation, global source immutability checks, Git,
    final report/manifest writes and bundled-review copies.
    """
    capture = _Capture(root, destination, copier)
    s300 = _collect_s300(capture, Path(package), scope)
    population = _collect_population(capture, Path(package), scope)
    provenance = capture.read("results/s300/DATA_PROVENANCE.json")
    _must(provenance.get("run_id") == PurePosixPath(scope["population"]["run_relative"]).name
          and provenance.get("scientific_signature") == scope["population"]["scientific_signature"]
          and provenance.get("manifest_sha256") == scope["population"]["manifest_sha256"],
          "S300 population provenance differs from the selected completed Population.")
    audit = _collect_audit(capture, scope)
    sources = _collect_sources(capture, scope, s300, population, audit)
    s300.pop("contract", None)
    population.pop("source_hashes", None)
    audit.pop("summary", None)
    return {"schema": "JEET_VEA_COMPLETED_SNAPSHOT_REVIEW_V1", "collector_version": VERSION,
            "status": "PASS", "scope": "COMPLETED_AUDIT_POPULATION_S300_ONLY",
            "s300": s300, "population": population, "raw_audit": audit, "source": sources,
            "captured_files": len(capture.files), "captured_bytes": sum(r["size"] for r in capture.files.values()),
            "current_s600_run_read_or_modified": False, "original_experiment_actions_invoked": False,
            "gpu_or_foreign_process_queries": False, "model_weights_or_prediction_contents_read": False,
            "full_execution_backup": False}
