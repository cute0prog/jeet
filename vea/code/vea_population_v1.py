#!/usr/bin/env python3
"""VEA manufacturing population, TRAIN W168, whole-population partitions and nested samples.

Python >=3.10; NumPy, SciPy, scikit-learn, threadpoolctl. No forecasting/GPU.
Inputs are immutable. A successful result is sealed by MANIFEST and COMPLETE.
Resume copies verified stage artifacts into a NEW result directory; old results are preserved.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import traceback
import uuid
import warnings
import zipfile

VERSION = "1.0.0"
OWNER = "vea_population_v1"
LOAD = "load_profiles_tabsep.csv"
MASTER = "master_data_tabsep.csv"
CODE_NAMES = ("vea_population_v1.py", "vea_cluster_reference_v1.py", "vea_sampling_reference_v1.py")
MISSING = frozenset(("", "nan", "+nan", "-nan", "na", "n/a", "null", "none"))
SPLIT_ORDER = ("TRAIN", "MONITOR", "DEV", "RESERVED")


class PopulationError(RuntimeError):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def console(message):
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(str(message).encode(encoding, "backslashreplace").decode(encoding), flush=True)


def ordinary(path):
    path = Path(path)
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise PopulationError(f"Linked/junction paths are not supported: {part}")
            if part != path and not part.is_dir():
                raise PopulationError(f"Parent is not a directory: {part}")


def stamp(path):
    info = Path(path).stat()
    return (info.st_size, info.st_mtime_ns)


def digest_file(path):
    sha, md5 = hashlib.sha256(), hashlib.md5()
    size = 0
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            sha.update(block)
            md5.update(block)
            size += len(block)
    return {"size": size, "sha256": sha.hexdigest(), "md5": md5.hexdigest()}


def signature(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def dump_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("xb") as stream:
        stream.write((json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))
    os.replace(temporary, path)


def write_csv(path, rows, fields=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fields is None:
        if not rows:
            raise PopulationError("CSV fields must be supplied for an empty table.")
        fields = list(rows[0])
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: (int(value) if isinstance(value, bool) else value) for key, value in row.items()})
    os.replace(temporary, path)


def read_csv(path):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def safe_member(folder, name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise PopulationError(f"Unsafe manifest path: {name!r}")
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or ":" in name:
        raise PopulationError(f"Unsafe manifest path: {name!r}")
    candidate = folder / relative
    if not candidate.resolve().is_relative_to(folder.resolve()):
        raise PopulationError(f"Manifest path escapes its result: {name}")
    ordinary(candidate)
    return candidate


def verify_entries(folder, entries):
    seen = set()
    for item in entries:
        name = item.get("path")
        key = name.casefold() if isinstance(name, str) else name
        if key in seen:
            raise PopulationError(f"Duplicate manifest entry: {name}")
        seen.add(key)
        path = safe_member(folder, name)
        if not path.is_file():
            raise PopulationError(f"Manifest artifact is missing: {path}")
        actual = digest_file(path)
        wanted_size = item.get("size", item.get("bytes"))
        if actual["size"] != wanted_size or actual["sha256"] != item.get("sha256"):
            raise PopulationError(f"Manifest artifact differs: {path}")
    return len(seen)


def verify_complete(folder, expected_action=None):
    folder = Path(folder).resolve()
    ordinary(folder)
    complete = read_json(folder / "COMPLETE.json")
    manifest = read_json(folder / "MANIFEST.json")
    summary = read_json(folder / "SUMMARY.json")
    if complete.get("manifest_sha256") != digest_file(folder / "MANIFEST.json")["sha256"]:
        raise PopulationError("Completion receipt does not match MANIFEST.json.")
    if summary.get("status") != "COMPLETE" or complete.get("run_id") != summary.get("run_id"):
        raise PopulationError("Result is not a matching completed run.")
    if manifest.get("run_id") != summary.get("run_id"):
        raise PopulationError("Manifest run ID does not match summary.")
    if expected_action and summary.get("action") != expected_action:
        raise PopulationError(f"Expected action={expected_action}, found {summary.get('action')}")
    verified = verify_entries(folder, manifest["files"])
    allowed = {item["path"].casefold() for item in manifest["files"]} | {"manifest.json", "complete.json"}
    actual = {p.relative_to(folder).as_posix().casefold() for p in folder.rglob("*") if p.is_file()}
    if actual != allowed:
        raise PopulationError("Completed result contains unlisted or missing files.")
    return {"folder": str(folder), "summary": summary, "complete": complete,
            "manifest_sha256": complete["manifest_sha256"], "verified_files": verified}


class HashedLines:
    def __init__(self, path):
        self.stream = Path(path).open("rb")
        self.sha, self.md5 = hashlib.sha256(), hashlib.md5()
        self.size = 0
        self.first = True
        self.complete = False

    def __iter__(self):
        return self

    def __next__(self):
        raw = self.stream.readline()
        if not raw:
            self.complete = True
            raise StopIteration
        self.sha.update(raw)
        self.md5.update(raw)
        self.size += len(raw)
        encoding = "utf-8-sig" if self.first else "utf-8"
        self.first = False
        return raw.decode(encoding, errors="strict")

    def digest(self):
        if not self.complete:
            raise PopulationError("A partial stream is not a complete-file hash.")
        return {"size": self.size, "sha256": self.sha.hexdigest(), "md5": self.md5.hexdigest()}

    def close(self):
        self.stream.close()


def parse_header(header, count):
    expected = ["id"] + [f"time{i}" for i in range(count)]
    if len(header) < len(expected) or header[0].lower() != "id" or header[1:len(expected)] != expected[1:]:
        raise PopulationError("Unsupported load header: expected id + ordered time0..time35135.")
    trailing = header[len(expected):]
    if any(cell != "" for cell in trailing):
        raise PopulationError("Only exact-empty header fields after the complete time axis are allowed.")
    return {"physical_columns": len(header), "logical_columns": len(expected),
            "logical_time_columns": count, "declared_empty_trailing_columns": len(trailing)}


def normalize_row(row, header, row_number):
    core = header["logical_columns"]
    trailing = header["declared_empty_trailing_columns"]
    if len(row) < core or len(row) > core + trailing:
        raise PopulationError(f"Invalid row width at row {row_number}: {len(row)}, core={core}.")
    if any(cell != "" for cell in row[core:]):
        raise PopulationError(f"Nonempty extra trailing value at row {row_number}.")
    return row[:core]


def longest_run(mask, np):
    padded = np.concatenate(([False], np.asarray(mask, dtype=bool), [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return int(np.max(edges[1::2] - edges[::2], initial=0))


def numeric_values(tokens, np):
    try:
        return np.asarray(tokens, dtype=np.float64)
    except ValueError:
        values = np.empty(len(tokens), dtype=np.float64)
        for i, token in enumerate(tokens):
            try:
                values[i] = float(token) if token.strip().lower() not in MISSING else np.nan
            except ValueError:
                values[i] = np.nan
        return values


class Population:
    def __init__(self, root, config, action, resume=None):
        self.root = Path(os.path.abspath(root))
        self.config_path = Path(config).resolve()
        self.cfg = read_json(self.config_path)
        self.action = action
        self.resume = Path(resume).resolve() if resume else None
        self.started = time.monotonic()
        self.run_id = "VEA_POPULATION_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
        self.inputs = self.root / self.cfg.get("input_relative_dir", "")
        self.base = self.root / self.cfg.get("output_relative_dir", "")
        self.folder = self.base / self.run_id
        self.marker = self.root / ".local/vea-active-run.json"
        self.token = uuid.uuid4().hex
        self.owns_marker = False
        self.log_stream = None
        self.log_lock = threading.Lock()
        self.stamps = {}
        self.hashes = {}
        self.review_items = []
        self.scan_checkpoint = None
        self.signature_value = None
        self.summary = {"schema_version": 1, "engine_version": VERSION, "run_id": self.run_id,
                        "action": action, "status": "RUNNING", "started_utc": utc_now(),
                        "workspace": str(self.root), "raw_inputs_modified": False,
                        "forecast_training": False, "forecast_evaluation": False,
                        "cohort_selection_scope": "TRAIN only", "unit": "kW",
                        "time_axis": "2016 nominal hourly index; timezone and DST unresolved",
                        "resume_source": str(self.resume) if self.resume else None,
                        "reused_cluster_jobs": [], "new_cluster_jobs": []}
        self.validate_config()

    def validate_config(self):
        if sys.version_info < (3, 10):
            raise PopulationError("Python 3.10 or newer is required.")
        for path in (self.root, self.config_path, self.inputs, self.base, self.marker):
            ordinary(path)
        if not self.root.is_dir() or not (self.root / "vea").is_dir():
            raise PopulationError("Root must contain the existing vea workspace.")
        if self.cfg.get("schema_version") != 1 or self.cfg.get("engine_version") != VERSION:
            raise PopulationError("Unsupported population configuration.")
        if self.cfg.get("input_relative_dir") != "vea/inputs/load-profile-data" or self.cfg.get("output_relative_dir") != "vea/results/population":
            raise PopulationError("Unexpected input/output locations in configuration.")
        if (self.cfg.get("year"), self.cfg.get("interval_minutes"), self.cfg.get("expected_time_columns")) != (2016, 15, 35136):
            raise PopulationError("This engine requires the nominal VEA 2016 quarterhour grid.")
        if self.cfg.get("manufacturer_sector") != "C":
            raise PopulationError("This engine prepares manufacturing sector C.")
        if self.cfg.get("splits") != {"TRAIN": ["2016-01-01", "2016-07-01"], "MONITOR": ["2016-07-01", "2016-08-01"], "DEV": ["2016-08-01", "2016-10-01"], "RESERVED": ["2016-10-01", "2017-01-01"]}:
            raise PopulationError("The V1 nominal TRAIN/MONITOR/DEV/RESERVED split must not be changed silently.")
        eligibility = self.cfg.get("eligibility", {})
        for key in ("require_all_train_values_finite", "require_all_train_values_nonnegative", "require_168_observed_slots", "require_positive_w168_denominator", "zero_is_observed"):
            if eligibility.get(key) is not True:
                raise PopulationError(f"V1 requires eligibility.{key}=true.")
        if eligibility.get("imputation") != "NONE" or eligibility.get("future_quality_changes_membership") is not False:
            raise PopulationError("V1 does not allow imputation or future-based membership changes.")
        if eligibility.get("constant_positive_w168") != "KEEP_WITH_REVIEW_FLAG_AND_ORIGINAL_METHOD_HANDLING":
            raise PopulationError("Constant positive W168 profiles must retain original method handling.")
        hourly = self.cfg.get("hourly", {})
        if hourly.get("aggregation") != "mean_of_four_quarterhour_kw_values" or hourly.get("unit") != "kW" or hourly.get("preserve_signed_values") is not True:
            raise PopulationError("V1 hourly aggregation is the signed mean of four raw kW values.")
        cluster = self.cfg["clustering"]
        methods = ["spectral_nn_k05", "z_kmeans_k05", "kmedoids_correlation_k05"]
        if cluster.get("methods") != methods or cluster.get("primary_method") != methods[0] or cluster.get("k") != 5:
            raise PopulationError("V1 requires the three specified K=5 methods and spectral primary partition.")
        seeds = cluster.get("seeds")
        if not isinstance(seeds, list) or len(seeds) < 2 or len(set(seeds)) != len(seeds) or any(type(s) is not int or not 0 <= s < 2**32 for s in seeds):
            raise PopulationError("Clustering seeds must be distinct valid integers (at least two for ARI selection).")
        if cluster.get("threads") != 1:
            raise PopulationError("V1 executes with one computational thread.")
        targets = self.cfg["sampling"]["targets"]
        if len(targets) != 2 or any(type(n) is not int for n in targets) or not 5 <= targets[0] < targets[1]:
            raise PopulationError("Two increasing sample sizes, both at least K=5, are required.")
        if type(self.cfg["sampling"]["seed"]) is not int or self.cfg["sampling"]["seed"] < 0:
            raise PopulationError("Sampling seed must be a nonnegative integer.")
        if self.cfg["sampling"].get("resample_after_performance") is not False:
            raise PopulationError("Performance-driven resampling is not supported.")
        if self.resume and self.action != "run":
            raise PopulationError("--resume is available only with action=run.")
        if self.resume:
            ordinary(self.resume)
            if not self.resume.is_dir() or not self.resume.resolve().is_relative_to(self.base.resolve()):
                raise PopulationError("Resume source must be a prior result directory under vea/results/population.")
            prior_summary = read_json(self.resume / "SUMMARY.json")
            if prior_summary.get("action") != "run" or prior_summary.get("engine_version") != VERSION:
                raise PopulationError("Resume source must be a population Run result of this engine version, not Preflight.")

    def log(self, message):
        line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%SZ')}] {message}"
        with self.log_lock:
            console(line)
            if self.log_stream:
                self.log_stream.write(line + "\n")
                self.log_stream.flush()

    @contextmanager
    def heartbeat(self, stage):
        stop = threading.Event()
        started = time.monotonic()
        def pulse():
            while not stop.wait(10):
                self.log(f"RUNNING {stage}; elapsed={time.monotonic() - started:.1f}s")
        thread = threading.Thread(target=pulse, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=2)

    def acquire(self):
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        if self.marker.exists():
            raise PopulationError(f"An active/unknown run marker exists; preserve it and inspect the task before retrying: {self.marker}")
        with self.marker.open("x", encoding="utf-8") as stream:
            json.dump({"owner": OWNER, "run_id": self.run_id, "token": self.token, "pid": os.getpid(),
                       "hostname": socket.gethostname(), "started_utc": utc_now(), "action": self.action,
                       "result_directory": str(self.folder)}, stream, indent=2)
        self.owns_marker = True
        self.folder.mkdir(parents=True, exist_ok=False)
        self.log_stream = (self.folder / "RUN_LOG.txt").open("x", encoding="utf-8", newline="\n")

    def release(self):
        if self.log_stream:
            self.log_stream.close()
            self.log_stream = None
        if self.owns_marker and self.marker.is_file():
            try:
                record = read_json(self.marker)
                if record.get("token") == self.token and record.get("owner") == OWNER:
                    self.marker.unlink()
            except (OSError, ValueError):
                console(f"Marker could not be released; preserve and inspect {self.marker}")

    def setup(self):
        for name in (LOAD, MASTER):
            path = self.inputs / name
            ordinary(path)
            if not path.is_file():
                raise PopulationError(f"Missing required input: {path}")
            self.stamps[path] = stamp(path)
        self.stamps[self.config_path] = stamp(self.config_path)
        for name in CODE_NAMES:
            path = Path(__file__).resolve().parent / name
            ordinary(path)
            if not path.is_file():
                raise PopulationError(f"Required module is missing: {path}")
            self.stamps[path] = stamp(path)
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
            os.environ[name] = "1"
        import numpy as np
        import scipy
        import sklearn
        import threadpoolctl
        import vea_cluster_reference_v1 as cluster
        import vea_sampling_reference_v1 as sampling
        self.np, self.cluster, self.sampling = np, cluster, sampling
        self.threadpoolctl = threadpoolctl
        self.environment = {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
                            "scikit-learn": sklearn.__version__, "threadpoolctl": threadpoolctl.__version__}
        preferred = self.cfg.get("preferred_environment", {})
        differences = {key: {"preferred": value, "actual": self.environment.get(key)} for key, value in preferred.items() if self.environment.get(key) != value}
        if differences:
            self.review_items.append({"code": "ENVIRONMENT_DIFFERS_FROM_PERSONAL_PC_BASELINE", "detail": differences})
        git = {}
        try:
            env = os.environ.copy()
            for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
                env.pop(key, None)
            def command(*args):
                result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=15)
                return result.stdout.strip() if result.returncode == 0 else None
            git["commit"] = command("rev-parse", "HEAD")
            status = command("status", "--porcelain=v1", "--untracked-files=all")
            git["dirty"] = None if status is None else bool(status)
            git["origin"] = command("remote", "get-url", "origin")
        except (OSError, subprocess.SubprocessError):
            git["available"] = False
        self.code_hashes = {name: digest_file(Path(__file__).resolve().parent / name)["sha256"] for name in CODE_NAMES}
        self.summary["provenance"] = {"environment": self.environment, "python_executable": sys.executable,
                                      "platform": platform.platform(), "hostname": socket.gethostname(),
                                      "git": git, "code_sha256": self.code_hashes,
                                      "config_sha256": digest_file(self.config_path)["sha256"]}
        dump_json(self.folder / "CONFIG_SNAPSHOT.json", self.cfg)
        self.make_grid()

    def make_grid(self):
        np = self.np
        self.origin = datetime(2016, 1, 1)
        self.n_quarters = 35136
        self.n_hours = self.n_quarters // 4
        self.hour_dates = [self.origin + timedelta(hours=i) for i in range(self.n_hours)]
        self.slots = np.asarray([d.weekday() * 24 + d.hour for d in self.hour_dates], dtype=np.int16)
        self.slices = {}
        self.hour_splits = []
        for key in SPLIT_ORDER:
            first, last = [datetime.fromisoformat(s) for s in self.cfg["splits"][key]]
            a = int((first - self.origin).total_seconds() // 3600)
            b = int((last - self.origin).total_seconds() // 3600)
            self.slices[key] = (a, b)
            self.hour_splits += [key] * (b - a)
        if len(self.hour_splits) != self.n_hours:
            raise PopulationError("Split grid does not cover the nominal year.")

    def prior_audit(self):
        directory = self.root / "vea/results/data_audit"
        ordinary(directory)
        candidates = []
        if directory.is_dir():
            for folder in directory.iterdir():
                if folder.is_dir() and folder.name.startswith("VEA_AUDIT_") and (folder / "COMPLETE.json").is_file():
                    meta = read_json(folder / "SUMMARY.json")
                    if meta.get("action") == "run" and meta.get("audit_version") == self.cfg["required_audit_version"]:
                        candidates.append(folder)
        if not candidates:
            raise PopulationError("No completed VEA raw-data Run v1.2.0 was found under vea/results/data_audit.")
        folder = sorted(candidates, key=lambda p: p.name)[-1]
        with self.heartbeat("verify prior raw-data audit"):
            verified = verify_complete(folder, "run")
        prior = verified["summary"]
        if prior.get("primary", {}).get("rows") != self.cfg["expected_site_rows"]:
            raise PopulationError("Prior audit row count differs from the population contract.")
        if prior.get("unit", {}).get("raw_load_unit") != "kW":
            raise PopulationError("Prior audit has not established the raw load unit as kW.")
        self.audit = verified
        self.summary["prior_audit"] = {"run_id": prior["run_id"], "manifest_sha256": verified["manifest_sha256"],
                                       "directory": str(folder), "verified_files": verified["verified_files"]}
        dump_json(self.folder / "PRIOR_AUDIT_RECEIPT.json", self.summary["prior_audit"])
        self.log(f"Prior raw audit verified: {prior['run_id']}")

    def compare_input_hash(self, name, actual):
        if actual["md5"] != self.cfg["official_md5"][name]:
            raise PopulationError(f"Raw input differs from configured official MD5: {name}")
        previous = self.audit["summary"].get("file_hashes", {})
        prior_digest = None
        if isinstance(previous, dict):
            for key, value in previous.items():
                if Path(key).name == name:
                    prior_digest = value
        elif isinstance(previous, list):
            for value in previous:
                if Path(value.get("path", value.get("relative_path", ""))).name == name:
                    prior_digest = value
        if prior_digest is None:
            # FILE_INVENTORY is also manifest-verified and has a stable public schema.
            for row in read_csv(Path(self.audit["folder"]) / "FILE_INVENTORY.csv"):
                if Path(row["relative_path"]).name == name:
                    prior_digest = row
                    break
        if prior_digest is None or prior_digest.get("sha256") != actual["sha256"]:
            raise PopulationError(f"Raw input does not match the verified prior audit SHA256: {name}")
        self.hashes[name] = actual

    def master(self):
        stream = HashedLines(self.inputs / MASTER)
        result = {}
        try:
            reader = csv.reader(stream, delimiter="\t")
            header = next(reader)
            keys = [key.strip().lower() for key in header]
            if len(set(keys)) != len(keys) or "id" not in keys or "sector_group_id" not in keys:
                raise PopulationError("Master data requires unique id and sector_group_id columns.")
            for lineno, row in enumerate(reader, 2):
                if len(row) != len(keys):
                    raise PopulationError(f"Master row width differs at row {lineno}.")
                rec = dict(zip(keys, row))
                sid = rec["id"].strip()
                if not sid or sid in result:
                    raise PopulationError(f"Master ID is empty or duplicated: {sid!r}")
                rec["id"] = sid
                rec["sector_group_id"] = rec["sector_group_id"].strip()
                result[sid] = rec
            actual = stream.digest()
        finally:
            stream.close()
        self.compare_input_hash(MASTER, actual)
        if len(result) != self.cfg["expected_site_rows"]:
            raise PopulationError(f"Unexpected master row count: {len(result)}")
        self.master_rows = result
        self.c_ids = sorted(sid for sid, row in result.items() if row["sector_group_id"] == "C")
        if len(self.c_ids) != self.cfg["expected_manufacturing_rows"]:
            raise PopulationError(f"Unexpected manufacturing count: {len(self.c_ids)}")
        self.c_index = {sid: i for i, sid in enumerate(self.c_ids)}
        self.summary["source_population"] = {"all_master_ids": len(result), "manufacturing_C_ids": len(self.c_ids)}
        self.log(f"Master verified: all={len(result)}, manufacturing C={len(self.c_ids)}")

    def sample(self):
        stream = HashedLines(self.inputs / LOAD)
        rows = []
        try:
            reader = csv.reader(stream, delimiter="\t")
            header = parse_header(next(reader), self.n_quarters)
            for line in range(2, 5):
                raw = next(reader, None)
                if raw is None:
                    break
                row = normalize_row(raw, header, line)
                sid = row[0].strip()
                if sid not in self.master_rows:
                    raise PopulationError(f"Sample ID {sid} is not in master.")
                values = numeric_values(row[1:], self.np)
                rows.append({"site_id": sid, "values": len(values), "finite_values": int(self.np.isfinite(values).sum())})
            self.summary["header"] = header
        finally:
            stream.close()
        self.summary["preflight_sample"] = rows
        self.summary["load_full_hash"] = "NOT_RUN_IN_PREFLIGHT"
        self.summary["next_action"] = "Run"
        self.summary["eligible_population"] = "NOT_EVALUATED_IN_PREFLIGHT"

    def establish_signature(self, rehash_load=True):
        if rehash_load:
            self.log("Hashing complete raw load file before resume...")
            with self.heartbeat("raw input hash"):
                self.compare_input_hash(LOAD, digest_file(self.inputs / LOAD))
        self.signature_data = {"contract": self.cfg, "config_sha256": self.summary["provenance"]["config_sha256"],
                               "code_sha256": self.code_hashes, "environment": self.environment,
                               "inputs": self.hashes}
        self.signature_value = signature(self.signature_data)
        self.summary["scientific_signature"] = self.signature_value
        dump_json(self.folder / "SCIENTIFIC_SIGNATURE.json", {"sha256": self.signature_value, "components": self.signature_data})
        if self.resume:
            previous = read_json(self.resume / "SCIENTIFIC_SIGNATURE.json")
            if previous.get("sha256") != self.signature_value or signature(previous.get("components")) != self.signature_value:
                raise PopulationError("Resume scientific signature mismatch (input/config/code/environment). Start a new run without --resume.")

    def checkpoint(self, name, paths, extra=None):
        entries = []
        for relative in paths:
            path = safe_member(self.folder, relative)
            h = digest_file(path)
            entries.append({"path": relative, "size": h["size"], "sha256": h["sha256"]})
        record = {"schema_version": 1, "stage": name, "scientific_signature": self.signature_value,
                  "completed_utc": utc_now(), "files": entries, "extra": extra or {}}
        dump_json(self.folder / "checkpoints" / (name + ".json"), record)
        return record

    def reuse_checkpoint(self, name):
        if not self.resume:
            return None
        marker = self.resume / "checkpoints" / (name + ".json")
        if not marker.is_file():
            return None
        record = read_json(marker)
        if record.get("stage") != name or record.get("scientific_signature") != self.signature_value:
            raise PopulationError(f"Resume checkpoint identity differs: {name}")
        with self.heartbeat("verify/copy checkpoint " + name):
            verify_entries(self.resume, record["files"])
            for item in record["files"]:
                source = safe_member(self.resume, item["path"])
                target = safe_member(self.folder, item["path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    actual = digest_file(target)
                    if actual["sha256"] != item["sha256"]:
                        raise PopulationError(f"Checkpoint destination differs: {target}")
                else:
                    shutil.copy2(source, target)
            verify_entries(self.folder, record["files"])
            dump_json(self.folder / "checkpoints" / (name + ".json"), record)
        self.log(f"Reused verified checkpoint: {name}")
        return record

    def quality(self, values, hours, sid, split):
        np = self.np
        finite = np.isfinite(values)
        good = values[finite]
        finite_hours = hours[np.isfinite(hours)]
        mean = float(np.mean(finite_hours)) if finite_hours.size else None
        sd = float(np.std(finite_hours, ddof=0)) if finite_hours.size else None
        return {"site_id": sid, "split": split, "raw_quarterhours": len(values),
                "finite_raw_values": int(finite.sum()), "nonfinite_raw_values": int((~finite).sum()),
                "negative_raw_values": int(((values < 0) & finite).sum()),
                "zero_raw_values": int(((values == 0) & finite).sum()),
                "zero_fraction_raw": float(((values == 0) & finite).sum() / len(values)),
                "longest_zero_hours_nominal": longest_run((values == 0) & finite, np) * 0.25,
                "minimum_kw": float(good.min()) if good.size else None,
                "maximum_raw_quarterhour_kw": float(good.max()) if good.size else None,
                "hourly_mean_kw": mean,
                "hourly_peak_kw": float(finite_hours.max()) if finite_hours.size else None,
                "hourly_std_kw": sd,
                "hourly_cv": sd / mean if mean is not None and mean > 0 else None,
                "finite_hourly_values": int(finite_hours.size)}

    def scan(self):
        np = self.np
        arrays = self.folder / "arrays"
        arrays.mkdir(exist_ok=True)
        hourly = np.lib.format.open_memmap(arrays / "hourly_kw.npy", mode="w+", dtype=np.float64, shape=(len(self.c_ids), self.n_hours))
        observed_hourly = np.lib.format.open_memmap(arrays / "hourly_observed.npy", mode="w+", dtype=np.bool_, shape=(len(self.c_ids), self.n_hours))
        valid = np.lib.format.open_memmap(arrays / "hourly_valid_nonnegative.npy", mode="w+", dtype=np.bool_, shape=(len(self.c_ids), self.n_hours))
        w168_map = {}
        population = []
        quality_rows = []
        events = []
        observed = set()
        header = None
        flat_ids = []
        train_a, train_b = self.slices["TRAIN"]
        slot_index = [np.flatnonzero(self.slots[train_a:train_b] == slot) for slot in range(168)]
        if any(len(index) == 0 for index in slot_index):
            raise PopulationError("TRAIN nominal grid lacks a weekday-hour slot.")
        stream = HashedLines(self.inputs / LOAD)
        last_message = time.monotonic()
        try:
            reader = csv.reader(stream, delimiter="\t")
            header = parse_header(next(reader), self.n_quarters)
            for row_number, raw in enumerate(reader, 2):
                row = normalize_row(raw, header, row_number)
                sid = row[0].strip()
                if not sid or sid in observed or sid not in self.master_rows:
                    raise PopulationError(f"Load ID missing, repeated or not in master at row {row_number}: {sid!r}")
                observed.add(sid)
                if sid in self.c_index:
                    values = numeric_values(row[1:], np)
                    hour_values = values.reshape(-1, 4).mean(axis=1)
                    hour_observed = np.all(np.isfinite(values.reshape(-1, 4)), axis=1)
                    hour_valid = np.all(np.isfinite(values.reshape(-1, 4)) & (values.reshape(-1, 4) >= 0), axis=1)
                    idx = self.c_index[sid]
                    hourly[idx] = hour_values
                    observed_hourly[idx] = hour_observed
                    valid[idx] = hour_valid
                    by_split = {}
                    for split in SPLIT_ORDER:
                        a, b = self.slices[split]
                        qr = self.quality(values[a * 4:b * 4], hour_values[a:b], sid, split)
                        by_split[split] = qr
                        quality_rows.append(qr)
                    train = by_split["TRAIN"]
                    train_hourly = hour_values[train_a:train_b]
                    reasons = []
                    if train["nonfinite_raw_values"]:
                        reasons.append("TRAIN_NONFINITE_RAW")
                    if train["negative_raw_values"]:
                        reasons.append("TRAIN_NEGATIVE_RAW")
                    slot_means = np.asarray([train_hourly[index].mean() for index in slot_index], dtype=np.float64)
                    denominator = float(slot_means.mean())
                    valid_slots = int(np.isfinite(slot_means).sum())
                    if valid_slots != 168:
                        reasons.append("W168_INCOMPLETE_NONFINITE")
                    if not math.isfinite(denominator) or denominator <= 0:
                        reasons.append("W168_NONPOSITIVE_OR_NONFINITE_DENOMINATOR")
                    w168 = slot_means / denominator if math.isfinite(denominator) and denominator > 0 else np.full(168, np.nan)
                    flat = bool(np.isfinite(w168).all() and np.std(w168, ddof=0) < 1e-12)
                    eligible = not reasons
                    if eligible:
                        w168_map[sid] = w168
                        if flat:
                            flat_ids.append(sid)
                    rec = {"site_id": sid, "sector_group_id": "C", "eligible": eligible,
                           "reason_codes": "|".join(reasons), "train_raw_values": train["raw_quarterhours"],
                           "train_finite_raw_values": train["finite_raw_values"], "train_negative_raw_values": train["negative_raw_values"],
                           "train_zero_fraction": train["zero_fraction_raw"], "train_longest_zero_hours": train["longest_zero_hours_nominal"],
                           "train_hourly_mean_kw": train["hourly_mean_kw"], "train_hourly_peak_kw": train["hourly_peak_kw"],
                           "train_hourly_std_kw": train["hourly_std_kw"], "train_hourly_cv": train["hourly_cv"],
                           "w168_valid_slots": valid_slots,
                           "w168_denominator_kw": denominator if math.isfinite(denominator) else None,
                           "w168_flat_shape_flag": flat,
                           "future_negative_raw_values": sum(by_split[key]["negative_raw_values"] for key in SPLIT_ORDER[1:]),
                           "future_nonfinite_raw_values": sum(by_split[key]["nonfinite_raw_values"] for key in SPLIT_ORDER[1:]),
                           "future_statistics_role": "DIAGNOSTIC_ONLY_NO_MEMBERSHIP_EFFECT"}
                    population.append(rec)
                    bad = np.flatnonzero(~np.isfinite(values) | (values < 0))
                    for q in bad:
                        q = int(q)
                        value = float(values[q])
                        events.append({"site_id": sid, "quarterhour_index": q,
                                       "nominal_interval_start": (self.origin + timedelta(minutes=q * 15)).isoformat(),
                                       "split": self.hour_splits[q // 4],
                                       "event": "NEGATIVE_RAW" if math.isfinite(value) else "NONFINITE_RAW",
                                       "value_kw": value if math.isfinite(value) else None,
                                       "changes_eligibility": self.hour_splits[q // 4] == "TRAIN"})
                if time.monotonic() - last_message > 10 or len(observed) % 500 == 0:
                    self.log(f"Read {len(observed)}/{self.cfg['expected_site_rows']} load profiles; manufacturing processed={len(population)}")
                    last_message = time.monotonic()
            actual = stream.digest()
            self.compare_input_hash(LOAD, actual)
            if observed != set(self.master_rows):
                raise PopulationError("Load IDs and master IDs are not one-to-one complete sets.")
            if len(population) != len(self.c_ids):
                raise PopulationError("Not every manufacturing profile was processed.")
            hourly.flush()
            observed_hourly.flush()
            valid.flush()
        finally:
            stream.close()
            del hourly, observed_hourly, valid
        self.establish_signature(rehash_load=False)
        ids = sorted(w168_map)
        matrix = np.asarray([w168_map[sid] for sid in ids], dtype=np.float64)
        if len(ids) == 0:
            matrix = np.empty((0, 168), dtype=np.float64)
        np.save(arrays / "w168_train.npy", matrix, allow_pickle=False)
        population.sort(key=lambda row: row["site_id"])
        quality_rows.sort(key=lambda row: (row["site_id"], SPLIT_ORDER.index(row["split"])))
        write_csv(self.folder / "POPULATION_AUDIT.csv", population)
        write_csv(self.folder / "SPLIT_QUALITY.csv", quality_rows)
        write_csv(self.folder / "QUALITY_EVENTS.csv", events,
                  ["site_id", "quarterhour_index", "nominal_interval_start", "split", "event", "value_kw", "changes_eligibility"])
        write_csv(self.folder / "HOURLY_SITE_IDS.csv", [{"row_index": i, "site_id": sid} for i, sid in enumerate(self.c_ids)])
        write_csv(self.folder / "HOURLY_TIME_AXIS.csv", [{"hour_index": i, "nominal_start": d.isoformat(), "split": self.hour_splits[i], "weekday_hour_slot": int(self.slots[i])} for i, d in enumerate(self.hour_dates)])
        fields = ["site_id"] + [f"w{slot:03d}" for slot in range(168)]
        write_csv(self.folder / "W168_TRAIN.csv", [dict(zip(fields, [sid] + matrix[i].tolist())) for i, sid in enumerate(ids)], fields)
        write_csv(self.folder / "ELIGIBLE_IDS.csv", [{"w168_row_index": i, "site_id": sid} for i, sid in enumerate(ids)], ["w168_row_index", "site_id"])
        self.summary["header"] = header
        facts = {"manufacturing_candidates": len(self.c_ids), "eligible": len(ids),
                 "excluded": len(self.c_ids) - len(ids), "excluded_reason_counts": dict(Counter(code for row in population for code in row["reason_codes"].split("|") if code)),
                 "eligible_positive_flat_w168_ids": flat_ids, "quality_events": len(events),
                 "negative_train_profiles": sum(row["train_negative_raw_values"] > 0 for row in population),
                 "future_negative_profiles_retained_if_train_eligible": sum(row["eligible"] and row["future_negative_raw_values"] > 0 for row in population),
                 "raw_hashes": self.hashes, "header": header}
        if flat_ids:
            self.review_items.append({"code": "POSITIVE_FLAT_W168_ORIGINAL_HANDLING", "ids": flat_ids})
        paths = ["arrays/hourly_kw.npy", "arrays/hourly_observed.npy", "arrays/hourly_valid_nonnegative.npy", "arrays/w168_train.npy",
                 "POPULATION_AUDIT.csv", "SPLIT_QUALITY.csv", "QUALITY_EVENTS.csv", "HOURLY_SITE_IDS.csv", "HOURLY_TIME_AXIS.csv",
                 "W168_TRAIN.csv", "ELIGIBLE_IDS.csv"]
        self.scan_checkpoint = self.checkpoint("scan", paths, facts)
        self.summary["population"] = facts
        self.log(f"TRAIN population: candidates={len(self.c_ids)}, eligible={len(ids)}, excluded={len(self.c_ids)-len(ids)}")

    def prepare_population(self):
        if self.resume:
            self.establish_signature(rehash_load=True)
            cached = self.reuse_checkpoint("scan")
            if cached:
                self.scan_checkpoint = cached
                self.summary["population"] = cached["extra"]
                self.summary["header"] = cached["extra"]["header"]
                flat = cached["extra"].get("eligible_positive_flat_w168_ids", [])
                if flat:
                    self.review_items.append({"code": "POSITIVE_FLAT_W168_ORIGINAL_HANDLING", "ids": flat})
            else:
                self.scan()
        else:
            self.scan()
        self.eligible_ids = [row["site_id"] for row in read_csv(self.folder / "ELIGIBLE_IDS.csv")]
        self.matrix = self.np.load(self.folder / "arrays/w168_train.npy", allow_pickle=False)
        if self.matrix.shape != (len(self.eligible_ids), 168) or not self.np.isfinite(self.matrix).all():
            raise PopulationError("W168 matrix shape/finiteness does not match its ID table.")
        if len(self.eligible_ids) < max(self.cfg["sampling"]["targets"]):
            raise PopulationError(f"Eligible population {len(self.eligible_ids)} is smaller than requested sample {max(self.cfg['sampling']['targets'])}; no silent truncation.")

    def partitions(self):
        np = self.np
        self.labels = {}
        stability_rows, all_assignment_rows, summaries = [], [], {}
        cluster_dir = self.folder / "clusters"
        cluster_dir.mkdir(exist_ok=True)
        for method in self.cfg["clustering"]["methods"]:
            by_seed = {}
            for seed in self.cfg["clustering"]["seeds"]:
                job = f"cluster_{method}_seed{seed}"
                relative = f"clusters/{method}_seed{seed}.csv"
                detail = f"clusters/{method}_seed{seed}.json"
                cached = self.reuse_checkpoint(job)
                if cached:
                    rows = read_csv(self.folder / relative)
                    if [row["site_id"] for row in rows] != self.eligible_ids:
                        raise PopulationError(f"Cached label IDs differ for {job}")
                    labels = np.asarray([int(row["cluster"]) for row in rows], dtype=np.int64)
                    self.summary["reused_cluster_jobs"].append(job)
                else:
                    self.log(f"Clustering {method}, seed={seed}, n={len(self.eligible_ids)}, K=5")
                    with self.heartbeat(job), self.threadpoolctl.threadpool_limits(limits=1), warnings.catch_warnings(record=True) as captured:
                        warnings.simplefilter("always")
                        fitted = self.cluster.fit_partition(method, self.matrix, seed, k=5)
                    labels = np.asarray(fitted["labels"], dtype=np.int64)
                    if labels.shape != (len(self.eligible_ids),) or not set(labels.tolist()) <= set(range(5)):
                        raise PopulationError(f"{job} produced invalid canonical group labels.")
                    write_csv(self.folder / relative, [{"site_id": sid, "cluster": int(labels[i])} for i, sid in enumerate(self.eligible_ids)])
                    dump_json(self.folder / detail, {"method": method, "seed": seed, "fit_seconds": fitted["fit_seconds"],
                                                     "mapping": fitted["mapping"], "extras": fitted["extras"],
                                                     "requested_clusters": 5, "active_clusters": len(set(labels.tolist())),
                                                     "warnings": [{"category": item.category.__name__, "message": str(item.message)} for item in captured],
                                                     "scientific_signature": self.signature_value})
                    self.checkpoint(job, [relative, detail], {"method": method, "seed": seed})
                    self.summary["new_cluster_jobs"].append(job)
                if labels.shape != (len(self.eligible_ids),) or not set(labels.tolist()) <= set(range(5)):
                    raise PopulationError(f"Invalid cached group structure: {job}")
                active = len(set(labels.tolist()))
                if active != 5:
                    self.review_items.append({"code": "REQUESTED_K_HAS_FEWER_ACTIVE_GROUPS", "method": method,
                                              "seed": seed, "requested_k": 5, "active_k": active})
                by_seed[int(seed)] = labels
                all_assignment_rows.extend({"site_id": sid, "method": method, "seed": seed, "cluster": int(labels[i])} for i, sid in enumerate(self.eligible_ids))
            stability = self.cluster.seed_pairwise_stability(by_seed)
            chosen = int(stability["representative_seed"])
            self.labels[method] = by_seed[chosen]
            summaries[method] = stability
            stability_rows.extend({"method": method, **row} for row in stability["pairwise"])
            self.log(f"Selected representative {method}: seed={chosen}, mean ARI={stability['representative_mean_ari']:.6f}")
        write_csv(self.folder / "CLUSTER_ASSIGNMENTS_ALL_SEEDS.csv", all_assignment_rows)
        write_csv(self.folder / "CLUSTER_ASSIGNMENTS.csv", [{"site_id": sid, **{method: int(labels[i]) for method, labels in self.labels.items()}} for i, sid in enumerate(self.eligible_ids)])
        write_csv(self.folder / "CLUSTER_SEED_ARI.csv", stability_rows)
        dump_json(self.folder / "CLUSTER_REPRESENTATIVES.json", summaries)
        self.summary["clustering"] = {"methods": self.cfg["clustering"]["methods"], "k": 5,
                                      "seeds": self.cfg["clustering"]["seeds"],
                                      "primary_method": self.cfg["clustering"]["primary_method"],
                                      "active_clusters_representative": {method: len(set(labels.tolist())) for method, labels in self.labels.items()},
                                      "representative_seeds": {method: int(item["representative_seed"]) for method, item in summaries.items()},
                                      "forecast_training": False}

    def select_samples(self):
        np = self.np
        targets = self.cfg["sampling"]["targets"]
        primary = self.cfg["clustering"]["primary_method"]
        result = self.sampling.sample_nested(self.eligible_ids, self.labels[primary], targets=tuple(targets), sampling_seed=self.cfg["sampling"]["seed"])
        rows = result["rows"]
        by_id = {row["site_id"]: row for row in rows}
        if set(by_id) != set(self.eligible_ids) or len(by_id) != len(rows):
            raise PopulationError("Sample membership ID set differs from eligible population.")
        memberships = {}
        for target in targets:
            selected = {row["site_id"] for row in rows if row[f"in_S{target}"]}
            if len(selected) != target:
                raise PopulationError(f"S{target} size differs from request.")
            memberships[target] = selected
            write_csv(self.folder / f"S{target}_IDS.csv", [{"site_id": sid} for sid in sorted(selected)])
        if not memberships[targets[0]] <= memberships[targets[1]]:
            raise PopulationError("Nested sample relationship failed.")
        write_csv(self.folder / "SAMPLE_MEMBERSHIP.csv", rows)
        dump_json(self.folder / "SAMPLING_DESIGN.json", result["manifest"])
        quota_rows = []
        for target, counts in result["quotas"].items():
            for label, count in sorted(counts.items()):
                size = result["strata_sizes"][label]
                quota_rows.append({"sample": f"S{target}", "primary_cluster": int(label), "N_h": int(size), "n_h": int(count),
                                   "inclusion_probability": count / size, "design_weight": size / count})
        write_csv(self.folder / "SAMPLING_QUOTAS.csv", quota_rows)
        coverage = []
        for method, labels in self.labels.items():
            for target in targets:
                selected = memberships[target]
                for label in range(5):
                    total = int((labels == label).sum())
                    count = sum(sid in selected and int(labels[i]) == label for i, sid in enumerate(self.eligible_ids))
                    weighted = sum(by_id[sid][f"weight_S{target}"] for i, sid in enumerate(self.eligible_ids) if sid in selected and int(labels[i]) == label)
                    coverage.append({"method": method, "cluster": label, "sample": f"S{target}", "population_n": total,
                                     "sample_n": count, "population_share": total / len(labels), "sample_share": count / target,
                                     "share_difference_percentage_points": 100 * (count / target - total / len(labels)),
                                     "weighted_sample_share": weighted / len(labels), "population_cluster_active": total > 0,
                                     "empty_sample_cluster": total > 0 and count == 0})
                    if total > 0 and count == 0:
                        self.review_items.append({"code": "SAMPLE_HAS_EMPTY_ALTERNATIVE_CLUSTER", "method": method, "sample": target, "cluster": label})
        write_csv(self.folder / "SAMPLE_CLUSTER_COVERAGE.csv", coverage)
        pop = {row["site_id"]: row for row in read_csv(self.folder / "POPULATION_AUDIT.csv")}
        features = ["train_hourly_mean_kw", "train_hourly_peak_kw", "train_hourly_cv", "train_zero_fraction", "train_longest_zero_hours"]
        distribution = []
        for feature in features:
            full = np.asarray([float(pop[sid][feature]) for sid in self.eligible_ids], dtype=np.float64)
            subsets = [("POPULATION", self.eligible_ids)] + [(f"S{target}", sorted(memberships[target])) for target in targets]
            for label, ids in subsets:
                values = np.asarray([float(pop[sid][feature]) for sid in ids], dtype=np.float64)
                qs = np.quantile(values, [0, .05, .25, .5, .75, .95, 1])
                if label == "POPULATION":
                    weights = np.ones(len(ids), dtype=np.float64)
                else:
                    weights = np.asarray([by_id[sid][f"weight_{label}"] for sid in ids], dtype=np.float64)
                weighted_mean = float(np.average(values, weights=weights))
                row = {"feature": feature, "group": label, "n": len(values), "mean": float(values.mean()),
                       "design_weighted_mean": weighted_mean, "sum_design_weights": float(weights.sum()),
                       **{key: float(val) for key, val in zip(["min", "p05", "p25", "median", "p75", "p95", "max"], qs)},
                       "standardized_mean_difference_from_population": float((values.mean() - full.mean()) / full.std(ddof=0)) if full.std(ddof=0) > 0 else 0.0,
                       "weighted_standardized_mean_difference_from_population": float((weighted_mean - full.mean()) / full.std(ddof=0)) if full.std(ddof=0) > 0 else 0.0}
                distribution.append(row)
        write_csv(self.folder / "SAMPLE_TRAIN_DISTRIBUTIONS.csv", distribution)
        w168_rows = []
        full_mean = self.matrix.mean(axis=0)
        for target in targets:
            mask = np.asarray([sid in memberships[target] for sid in self.eligible_ids])
            weights = np.asarray([by_id[sid][f"weight_S{target}"] for sid in self.eligible_ids if sid in memberships[target]], dtype=np.float64)
            simple = self.matrix[mask].mean(axis=0)
            weighted = np.average(self.matrix[mask], axis=0, weights=weights)
            for slot in range(168):
                w168_rows.append({"sample": f"S{target}", "slot": slot, "weekday_monday0": slot // 24, "hour": slot % 24,
                                  "population_mean": float(full_mean[slot]), "sample_mean": float(simple[slot]),
                                  "weighted_sample_mean": float(weighted[slot]),
                                  "sample_minus_population": float(simple[slot] - full_mean[slot])})
        write_csv(self.folder / "SAMPLE_W168_MEANS.csv", w168_rows)
        self.summary["samples"] = {"targets": targets, "sizes": {f"S{t}": len(memberships[t]) for t in targets},
                                   "nested": True, "sampling_seed": self.cfg["sampling"]["seed"],
                                   "primary_method": primary, "same_ids_across_methods": True,
                                   "no_forecast_results_used": True,
                                   "membership_sha256": digest_file(self.folder / "SAMPLE_MEMBERSHIP.csv")["sha256"]}

    def assert_unchanged(self):
        for path, before in self.stamps.items():
            if stamp(path) != before:
                raise PopulationError(f"Input/config/code changed during execution: {path}")

    def human_report(self):
        s = self.summary
        pop = s.get("population", {})
        lines = ["VEA TRAIN 모집단·전수 군집·중첩 표본 결과", "",
                 f"실행 ID: {self.run_id}", f"작업: {self.action}", f"실행 상태: {s['status']}",
                 f"검토 상태: {s['data_review']}", f"소요 시간: {s['elapsed_seconds']}초", "",
                 f"제조업 원천 후보 수: {pop.get('manufacturing_candidates', 'Run 전')}",
                 f"TRAIN 적격 수: {pop.get('eligible', 'Run 전')}",
                 f"TRAIN 기준 제외 수: {pop.get('excluded', 'Run 전')}",
                 "학습기간: 2016-01-01 이상, 2016-07-01 미만. 미래 품질 통계는 선정에 사용하지 않습니다.",
                 "원자료 15분 kW 네 개를 평균하여 1시간 kW를 만듭니다. 0과 부호는 보존하며 보간하지 않습니다.",
                 "음수는 시간 평균 전 원래 15분값에서 검사합니다. 서로 상쇄되어도 TRAIN 적격으로 처리하지 않습니다.",
                 "W168은 TRAIN의 요일×시간 평균 168개를 그 평균으로 나눈 mean-ratio 표현입니다.",
                 "양의 상수 W168은 원논문 구현의 처리 규칙을 유지하고 검토 플래그를 남깁니다.",
                 "군집화: 세 방법, K=5; 기본 seed 42/123/777. 원논문 5개 seed에서 비용을 줄인 VEA 설정입니다.",
                 "대표 seed는 평균 pairwise ARI 최대, 동률이면 작은 seed입니다.",
                 "고정 표본은 주 spectral 군집의 확률 추출이며 작은 표본이 큰 표본에 포함됩니다.",
                 "대표성 진단은 정의된 TRAIN 적격 VEA 집단과의 비교이며 독일 전체 기업 대표성을 보장하지 않습니다.",
                 "모델 예측 학습·튜닝·RESERVED 오차 계산은 수행하지 않았습니다.", "",
                 "주요 파일:", "POPULATION_AUDIT.csv: 모든 제조업 ID의 TRAIN 적격 여부·사유.",
                 "SPLIT_QUALITY.csv / QUALITY_EVENTS.csv: 구간별 품질 및 음수/비유한 원값 시점.",
                 "W168_TRAIN.csv / CLUSTER_ASSIGNMENTS.csv: 적격 전수 표현과 대표 군집 라벨.",
                 "SAMPLE_MEMBERSHIP.csv / SAMPLING_QUOTAS.csv: 같은 ID의 중첩 표본·확률·가중치.",
                 "SAMPLE_CLUSTER_COVERAGE.csv / SAMPLE_TRAIN_DISTRIBUTIONS.csv / SAMPLE_W168_MEANS.csv: 표본 진단.",
                 "arrays/hourly_kw.npy: C 전체의 원 부호 보존 1시간 kW. HOURLY_SITE_IDS/TIME_AXIS와 함께 사용.",
                 "arrays/hourly_observed.npy: 네 원값이 모두 유한한 시간의 관측 마스크; 음수 관측도 포함합니다.",
                 "arrays/hourly_valid_nonnegative.npy: 네 원값 모두 유한·비음수인 시간의 마스크.",
                 "배열 파일은 전체 MANIFEST에는 포함되며, 업로드용 evidence ZIP에는 제외됩니다.",
                 "다른 PC로 이어갈 때는 결과 폴더 전체를 정상 Export/Import 해야 배열과 체크포인트가 보존됩니다.",
                 "Resume는 코드·설정·입력·환경 일치 및 stage 해시 검증 뒤 새 결과 폴더에서 재사용합니다.",
                 "이 기능은 전처리·군집 작업의 재사용이며 향후 예측 학습 checkpoint 재개의 검증이 아닙니다."]
        if s.get("error"):
            lines += ["", "실패 내용: " + s["error"]]
        lines += ["", "검토 항목: " + json.dumps(self.review_items, ensure_ascii=False)]
        (self.folder / "README_RESULT_KO.txt").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")

    def finalize(self, success):
        self.summary["status"] = "COMPLETE" if success else "FAILED"
        self.summary["data_review"] = ("REVIEW_REQUIRED" if self.review_items else "PASS") if success else "NOT_COMPLETED"
        self.summary["review_items"] = self.review_items
        self.summary["finished_utc"] = utc_now()
        self.summary["elapsed_seconds"] = round(time.monotonic() - self.started, 3)
        self.summary["input_hashes"] = self.hashes
        self.log(f"Population {'completed' if success else 'failed'}; review={self.summary['data_review']}")
        if self.log_stream:
            self.log_stream.close()
            self.log_stream = None
        dump_json(self.folder / "SUMMARY.json", self.summary)
        self.human_report()
        if not success:
            dump_json(self.folder / "FAILED.json", {"run_id": self.run_id, "error": self.summary.get("error"), "finished_utc": utc_now()})
        entries = []
        for path in sorted(self.folder.rglob("*")):
            if path.is_file() and path.name not in {"MANIFEST.json", "COMPLETE.json"}:
                h = digest_file(path)
                entries.append({"path": path.relative_to(self.folder).as_posix(), "size": h["size"], "sha256": h["sha256"]})
        dump_json(self.folder / "MANIFEST.json", {"schema_version": 1, "run_id": self.run_id, "scientific_signature": self.signature_value, "files": entries})
        if success:
            dump_json(self.folder / "COMPLETE.json", {"schema_version": 1, "run_id": self.run_id, "action": self.action,
                                                       "scientific_signature": self.signature_value, "manifest_sha256": digest_file(self.folder / "MANIFEST.json")["sha256"]})
        archive = self.folder.with_name(self.folder.name + "_EVIDENCE.zip")
        temporary = archive.with_name(archive.name + "." + uuid.uuid4().hex + ".tmp")
        included = []
        omitted = []
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED) as z:
            for path in sorted(self.folder.rglob("*")):
                if not path.is_file():
                    continue
                relative = path.relative_to(self.folder).as_posix()
                if relative.startswith("arrays/"):
                    h = digest_file(path)
                    omitted.append({"path": relative, "size": h["size"], "sha256": h["sha256"]})
                    continue
                z.write(path, arcname=relative)
                h = digest_file(path)
                included.append({"path": relative, "size": h["size"], "sha256": h["sha256"]})
            z.writestr("EVIDENCE_MANIFEST.json", json.dumps({"schema_version": 1, "run_id": self.run_id,
                "scope": "Compact reports only; not a complete resume/transfer bundle.", "files": included, "omitted_arrays": omitted}, ensure_ascii=False, indent=2) + "\n")
        with zipfile.ZipFile(temporary) as z:
            if z.testzip() is not None:
                raise PopulationError("Evidence ZIP CRC validation failed.")
        os.replace(temporary, archive)
        console(f"RESULT DIRECTORY: {self.folder}")
        console(f"UPLOAD THIS ZIP: {archive}")
        console(f"POPULATION {'COMPLETE' if success else 'FAILED'} | action={self.action} | data_review={self.summary['data_review']}")

    def execute(self):
        try:
            self.acquire()
        except (Exception, KeyboardInterrupt):
            self.release()
            raise
        try:
            self.log(f"VEA population v{VERSION} | action={self.action} | workspace={self.root}")
            self.setup()
            self.prior_audit()
            self.master()
            if self.action == "preflight":
                self.sample()
            else:
                self.prepare_population()
                self.partitions()
                self.select_samples()
            self.assert_unchanged()
            self.finalize(True)
            return 0
        except (Exception, KeyboardInterrupt) as exc:
            self.summary["error"] = f"{type(exc).__name__}: {exc}"
            self.log("ERROR: " + self.summary["error"])
            (self.folder / "ERROR_TRACEBACK.txt").write_text(traceback.format_exc(), encoding="utf-8")
            completed = self.folder / "COMPLETE.json"
            if completed.is_file():
                completed.unlink()
            try:
                self.finalize(False)
            except Exception as report_error:
                console(f"Failure report packaging could not complete: {report_error}; preserve {self.folder}")
            return 2
        finally:
            self.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--action", required=True, choices=("preflight", "run", "verify"))
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--run-dir", type=Path)
    args = parser.parse_args()
    try:
        csv.field_size_limit(10 * 1024 * 1024)
        if args.action == "verify":
            if args.resume:
                raise PopulationError("Verify does not accept --resume.")
            base = args.root.resolve() / "vea/results/population"
            if args.run_dir:
                folder = args.run_dir.resolve()
            else:
                candidates = sorted(p for p in base.glob("VEA_POPULATION_*") if p.is_dir() and (p / "COMPLETE.json").is_file() and read_json(p / "SUMMARY.json").get("action") == "run")
                if not candidates:
                    raise PopulationError("No completed population Run result is available to verify.")
                folder = candidates[-1]
            if not folder.is_relative_to(base.resolve()):
                raise PopulationError("Verify result must be inside vea/results/population.")
            result = verify_complete(folder, "run")
            console(f"VERIFY PASS: {folder}; files={result['verified_files']}; scientific_signature={result['summary'].get('scientific_signature')}")
            return 0
        if args.run_dir:
            raise PopulationError("--run-dir is only used by Verify; use --resume for Run stage reuse.")
        return Population(args.root, args.config, args.action, args.resume).execute()
    except (Exception, KeyboardInterrupt) as exc:
        console(f"POPULATION COULD NOT START: {type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
