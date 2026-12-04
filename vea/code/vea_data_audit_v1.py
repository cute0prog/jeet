#!/usr/bin/env python3
"""VEA raw-file audit. Python 3.10+, NumPy; no training or input writes.

Explicitly reads the site-by-time TSV, never globs split CSVs into observations.
All time labels are nominal intervals; no UTC/DST interpretation is asserted.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback
import uuid
import zipfile

VERSION = "1.2.0"
LOAD = "load_profiles_tabsep.csv"
MASTER = "master_data_tabsep.csv"
HLT = "hlt_profiles_tabsep.csv"
DOCUMENTS = ("Readme.md", "master_data.metadata.json", "License.txt")
INPUT_NAMES = (LOAD, MASTER, HLT, *DOCUMENTS)
MISSING = frozenset(("", "nan", "+nan", "-nan", "na", "n/a", "null", "none"))
PROFILE_FIELDS = (
    "row_number", "site_id", "sector_group_id", "sector_group", "master_matches",
    "load_id_occurrences", "provided_values", "expected_values", "absent_values", "extra_values", "finite_values",
    "missing_values", "invalid_values", "infinite_values", "negative_values", "zero_values",
    "nonfinite_ratio", "min_value", "max_value", "mean_value", "std_value",
    "observed_energy_kwh", "complete_period_energy_kwh", "longest_nonfinite_intervals",
    "longest_zero_intervals", "constant_finite_profile", "full_grid_finite",
    "nonnegative_nonconstant_full_grid", "duplicate_profile_group", "flags",
)
MONTH_FIELDS = ("row_number", "site_id", "year", "month", "provided_intervals",
                "calendar_month_intervals", "finite_intervals", "mean_value", "max_value",
                "observed_energy_kwh", "complete_month_energy_kwh")


class AuditError(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def console(message: str) -> None:
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding), flush=True)


def ordinary(path: Path) -> None:
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise AuditError(f"Linked/junction paths are not supported: {item}")
            if item != path and not item.is_dir():
                raise AuditError(f"Parent is not a directory: {item}")


def stamp(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def dump_json(path: Path, value) -> None:
    raw = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("xb") as stream:
        stream.write(raw)
    os.replace(temporary, path)


def hash_file(path: Path) -> dict:
    sha, md5 = hashlib.sha256(), hashlib.md5()
    count = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            sha.update(block)
            md5.update(block)
            count += len(block)
    return {"size": count, "sha256": sha.hexdigest(), "md5": md5.hexdigest()}


def finite_number(value):
    import math
    value = float(value)
    return value if math.isfinite(value) else None


def write_csv(path: Path, fields, records) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)


class HashedLines:
    """csv.reader-compatible physical lines with hashes of original bytes."""
    def __init__(self, path: Path, encoding="utf-8-sig"):
        self.path, self.encoding = path, encoding
        self.stream = path.open("rb")
        self.sha, self.md5 = hashlib.sha256(), hashlib.md5()
        self.bytes_read = 0
        self.complete = False
        self.first = True

    def __iter__(self):
        return self

    def __next__(self):
        line = self.stream.readline()
        if not line:
            self.complete = True
            raise StopIteration
        self.bytes_read += len(line)
        self.sha.update(line)
        self.md5.update(line)
        # A UTF-8 BOM is stripped only at the beginning of the file.
        encoding = self.encoding if self.first else self.encoding.replace("-sig", "")
        self.first = False
        return line.decode(encoding, errors="strict")

    def close(self):
        self.stream.close()

    def digest(self):
        if not self.complete:
            raise AuditError("A partial read cannot establish a whole-file digest.")
        return {"size": self.bytes_read, "sha256": self.sha.hexdigest(), "md5": self.md5.hexdigest()}


class Audit:
    def __init__(self, root: Path, action: str, config_path: Path, include_hlt: bool):
        self.root = Path(os.path.abspath(root))
        ordinary(self.root)
        if not self.root.is_dir() or not (self.root / "vea").is_dir():
            raise AuditError("Root must be the existing VEA workspace containing vea/.")
        ordinary(config_path)
        self.config_path = config_path
        self.cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))
        if self.cfg.get("schema_version") != 1:
            raise AuditError("Unsupported audit configuration schema.")
        if self.cfg.get("input_relative_dir") != "vea/inputs/load-profile-data":
            raise AuditError("This audit only reads vea/inputs/load-profile-data.")
        self.n = int(self.cfg["expected_time_columns"])
        self.year = int(self.cfg["year"])
        self.minutes = int(self.cfg["interval_minutes"])
        if not 1 <= self.n <= 100000 or self.minutes != 15 or not 1900 <= self.year <= 2100:
            raise AuditError("Invalid time-grid configuration.")
        self.action, self.include_hlt = action, include_hlt
        self.inputs = self.root / "vea/inputs/load-profile-data"
        self.base = self.root / "vea/results/data_audit"
        ordinary(self.inputs)
        ordinary(self.base)
        self.run_id = "VEA_AUDIT_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
        self.folder = self.base / self.run_id
        self.marker = self.root / ".local/vea-active-run.json"
        ordinary(self.marker)
        self.start_time = time.monotonic()
        self.log_stream = None
        self.owns_marker = False
        self.input_stamps = {}
        self.hashes = {}
        self.issue_counts = Counter()
        self.issue_examples = []
        self.review_count = 0
        self.headers = {}
        self.master = defaultdict(list)
        self.master_rows = []
        self.unit = {}
        self.profiles = []
        self.load_ids = Counter()
        self.hlt_ids = Counter()
        self.summary = {
            "schema_version": 1, "audit_version": VERSION, "run_id": self.run_id,
            "started_utc": utc_now(), "action": action, "status": "RUNNING",
            "workspace": str(self.root), "input_directory": str(self.inputs),
            "primary_filename": LOAD, "source_references": self.cfg.get("source_references", {}),
            "raw_input_modified_by_audit": False, "cohort_eligibility": "NOT_EVALUATED",
            "statistics_scope": "full available raw period; not a train-only cohort selection rule",
            "forecasting_or_clustering": False,
            "time_axis": {
                "representation": "nominal interval index", "year": self.year,
                "expected_intervals": self.n, "interval_minutes": self.minutes,
                "nominal_start": datetime(self.year, 1, 1).isoformat(),
                "nominal_end_exclusive": (datetime(self.year, 1, 1) + timedelta(minutes=self.n * self.minutes)).isoformat(),
                "timezone": "UNRESOLVED", "dst_interpretation": "NOT_ASSUMED",
                "timestamp_columns_present": False,
            },
        }

    def log(self, message: str):
        line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%SZ')}] {message}"
        console(line)
        if self.log_stream:
            self.log_stream.write(line + "\n")
            self.log_stream.flush()

    def issue(self, code: str, detail: str, *, filename="", row=0, site_id="", severity="REVIEW"):
        self.issue_counts[code] += 1
        if severity != "INFO":
            self.review_count += 1
        if len(self.issue_examples) < int(self.cfg.get("max_issue_examples", 2000)):
            self.issue_examples.append({"severity": severity, "code": code, "file": filename,
                                        "row_number": row, "site_id": site_id, "detail": detail})

    def acquire(self):
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.marker.open("x", encoding="utf-8") as stream:
                self.owns_marker = True
                json.dump({"owner": "vea_data_audit_v1", "run_id": self.run_id,
                           "pid": os.getpid(), "started_utc": utc_now(), "action": self.action,
                           "result_directory": str(self.folder)}, stream, indent=2)
        except FileExistsError as exc:
            raise AuditError(f"An active-run marker already exists. Preserve it and check the running task: {self.marker}") from exc
        self.folder.mkdir(parents=True, exist_ok=False)
        self.log_stream = (self.folder / "RUN_LOG.txt").open("w", encoding="utf-8", newline="\n")

    def release(self):
        if self.log_stream:
            self.log_stream.close()
            self.log_stream = None
        if self.owns_marker and self.marker.is_file():
            try:
                record = json.loads(self.marker.read_text(encoding="utf-8"))
                if record.get("run_id") == self.run_id and record.get("owner") == "vea_data_audit_v1":
                    self.marker.unlink()
            except (OSError, ValueError):
                console(f"Marker could not be released; preserve and inspect: {self.marker}")

    def register_inputs(self):
        if not self.inputs.is_dir():
            raise AuditError(f"Input directory not found: {self.inputs}")
        for name in INPUT_NAMES:
            path = self.inputs / name
            ordinary(path)
            if not path.is_file():
                raise AuditError(f"Required input file is missing: {path}")
            self.input_stamps[path] = stamp(path)
        # The official archive is optional and distinct from load_profiles_tabsep_split.zip.
        self.archive_paths = []
        for path in (self.inputs.parent / "load-profile-data.zip", self.inputs / "load-profile-data.zip"):
            if path.exists():
                ordinary(path)
                if not path.is_file():
                    raise AuditError(f"Archive path is not a file: {path}")
                self.archive_paths.append(path)
                self.input_stamps[path] = stamp(path)
        self.summary["provenance"] = {
            "python": sys.version, "python_executable": sys.executable,
            "engine_sha256": hash_file(Path(__file__))["sha256"],
            "config_sha256": hash_file(self.config_path)["sha256"],
            "config": self.cfg,
        }
        try:
            env = os.environ.copy()
            for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
                env.pop(key, None)
            def git(*args):
                p = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", env=env, timeout=15)
                return p.stdout.strip() if p.returncode == 0 else None
            self.summary["provenance"]["git_commit"] = git("rev-parse", "HEAD")
            status = git("status", "--porcelain=v1", "--untracked-files=all")
            self.summary["provenance"]["git_dirty"] = bool(status) if status is not None else None
        except (OSError, subprocess.TimeoutExpired):
            self.summary["provenance"]["git_commit"] = None

    def record_digest(self, path: Path, digest: dict):
        if path in self.input_stamps and stamp(path) != self.input_stamps[path]:
            raise AuditError(f"Input changed while reading: {path}")
        expected = self.cfg.get("official_v1_0_md5", {}).get(path.name)
        reference = "Zenodo v1.0 individual file"
        if path.name == "load-profile-data.zip":
            expected = self.cfg.get("official_v1_0_1_zip_md5")
            reference = "Zenodo v1.0.1 integrated archive"
        key = path.relative_to(self.root).as_posix()
        status = "MATCH" if expected and digest["md5"] == expected else "MISMATCH" if expected else "NO_REFERENCE"
        self.hashes[key] = {**digest, "reference": reference, "expected_md5": expected, "reference_match": status}
        if status == "MISMATCH":
            self.issue("OFFICIAL_MD5_MISMATCH", f"Observed {digest['md5']}; expected {expected}. No automatic repair.", filename=path.name)

    def small_text(self, name: str):
        path = self.inputs / name
        if path.stat().st_size > 8 * 1024 * 1024:
            raise AuditError(f"Unexpectedly large metadata/document file: {path}")
        raw = path.read_bytes()
        self.record_digest(path, {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                                  "md5": hashlib.md5(raw).hexdigest()})
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            self.issue("DOCUMENT_CP1252", "Decoded with cp1252 after UTF-8 failed.", filename=name, severity="INFO")
            return raw.decode("cp1252"), "cp1252"

    def documents(self):
        docs = self.folder / "documentation"
        docs.mkdir()
        text_by_name = {}
        for name in DOCUMENTS:
            text, encoding = self.small_text(name)
            text_by_name[name] = text
            shutil.copyfile(self.inputs / name, docs / name)
        try:
            meta = json.loads(text_by_name["master_data.metadata.json"])
        except ValueError as exc:
            raise AuditError("master_data.metadata.json is not valid JSON.") from exc
        readme = text_by_name["Readme.md"]
        section = re.search(r"(?ims)^###\s+Load profiles\s*\r?\n(.*?)(?=^#{1,3}\s|\Z)", readme)
        load_text = section.group(1).strip() if section else ""
        unit_kw = bool(re.search(r"kilowatt\s*\(\s*kW\s*\)", load_text, re.I))
        conflict = bool(re.search(r"kilowatt\s*[- ]?hours?|\bkWh\b", load_text, re.I))
        self.unit = {
            "raw_load_unit": "kW" if unit_kw and not conflict else "UNRESOLVED",
            "status": "LOCAL_README_DECLARATION_CONFIRMED" if unit_kw and not conflict else "REVIEW_REQUIRED",
            "load_section_evidence": load_text, "source_file": "documentation/Readme.md",
            "metadata_tariff_units_are_not_load_units": True,
            "interval_minutes": self.minutes, "derived_energy_formula": "sum(interval kW) * 0.25 h",
            "power_conversion_applied_to_input": False,
            "timezone": "UNRESOLVED", "spatial_resolution_reference": meta.get("spatial", {}).get("resolution"),
            "source_references": self.cfg.get("source_references", {}),
        }
        if self.unit["raw_load_unit"] != "kW":
            self.issue("LOAD_UNIT_UNRESOLVED", "Local Load profiles section does not unambiguously declare kW; derived kWh fields remain empty.", filename="Readme.md")
        self.summary["unit"] = self.unit
        dump_json(self.folder / "UNIT_EVIDENCE.json", self.unit)

    def read_master(self):
        text, encoding = self.small_text(MASTER)
        reader = csv.reader(io.StringIO(text), delimiter="\t", strict=True)
        header = next(reader, [])
        normalized = [name.strip().casefold() for name in header]
        required = {"id", "sector_group_id", "sector_group"}
        if len(normalized) != len(set(normalized)) or not required.issubset(normalized):
            raise AuditError(f"Unexpected master header: {header[:12]}")
        empty_ids = 0
        for row_number, row in enumerate(reader, 2):
            if not row:
                self.issue("MASTER_BLANK_RECORD", "Empty CSV record.", filename=MASTER, row=row_number)
                continue
            if len(row) != len(header):
                self.issue("MASTER_ROW_WIDTH", f"Expected {len(header)} cells; found {len(row)}.", filename=MASTER, row=row_number)
            record = dict(zip(normalized, (row + [""] * len(header))[:len(header)]))
            record = {key: value.strip() for key, value in record.items()}
            record["row_number"] = row_number
            site_id = record["id"]
            self.master_rows.append(record)
            if not site_id:
                empty_ids += 1
                self.issue("MASTER_EMPTY_ID", "No site ID.", filename=MASTER, row=row_number)
                continue
            self.master[site_id].append(record)
            if not record["sector_group_id"]:
                self.issue("MASTER_MISSING_SECTOR", "Sector group is empty; site remains counted.", filename=MASTER, row=row_number, site_id=site_id)
        duplicates = sum(len(records) > 1 for records in self.master.values())
        for site_id, records in self.master.items():
            if len(records) > 1:
                self.issue("MASTER_DUPLICATE_ID", f"{len(records)} metadata rows; join is ambiguous.", filename=MASTER, site_id=site_id)
        self.summary["metadata"] = {
            "rows": len(self.master_rows), "unique_ids": len(self.master), "empty_id_rows": empty_ids,
            "duplicate_ids_count": duplicates, "duplicate_id_excess": sum(len(v) - 1 for v in self.master.values()),
            "header": header, "encoding": encoding, "id_and_zip_code_read_as": "strings",
            "missing_by_column": {key: sum(not row.get(key, "") for row in self.master_rows) for key in normalized},
        }
        write_csv(self.folder / "METADATA_PREVIEW.csv", ("row_number", *normalized), self.master_rows[:10])

    def header(self, name: str, reader) -> list[str]:
        physical_header = next(reader, [])
        core_columns = self.n + 1  # ID plus every named, nominal time interval.
        tail = physical_header[core_columns:]
        # Only exact empty cells after a complete core are candidates for
        # export-format padding. Internal empty names and named extra columns
        # still fail. Do not strip the end of the record or all empty cells.
        empty_tail_count = len(tail) if tail and all(cell == "" for cell in tail) else 0
        header = physical_header[:core_columns] if empty_tail_count else physical_header
        indices = []
        unrecognized = []
        for column in header[1:]:
            match = re.fullmatch(r"time(\d+)", column.strip(), re.I)
            if match:
                indices.append(int(match.group(1)))
            else:
                unrecognized.append(column)
        expected = list(range(self.n))
        valid = (len(header) == core_columns and header[0].strip().casefold() == "id"
                 and indices == expected and not unrecognized)
        ignored_tail = empty_tail_count if valid else 0
        self.headers[name] = {
            # Existing physical-header fields are preserved for comparison
            # with previous failure evidence. Logical counts exclude only
            # accepted, unnamed trailing header cells.
            "columns": len(physical_header),
            "time_columns": len(header) - 1 if header else 0,
            "physical_columns": len(physical_header),
            "physical_value_columns": max(0, len(physical_header) - 1),
            "logical_columns": len(header),
            "logical_time_columns": len(header) - 1 if header else 0,
            "first_columns": physical_header[:8], "last_columns": physical_header[-8:],
            "logical_first_columns": header[:8], "logical_last_columns": header[-8:],
            "ignored_trailing_columns": ignored_tail,
            "ignored_trailing_column_positions_0based": list(range(core_columns, core_columns + ignored_tail)),
            "trailing_column_policy": "exact-empty unnamed columns after the complete id/time core only; each present data cell must also be exactly empty",
            "row_normalization": {
                "checked_rows": 0,
                "rows_with_empty_trailing_cells_removed": 0,
                "empty_trailing_cells_removed": 0,
                "rows_without_declared_trailing_cells": 0,
                "rows_with_partial_declared_trailing_cells": 0,
                "short_core_rows": 0,
                "legacy_overlong_rows_without_trailing_header": 0,
                "rejected_nonempty_trailing_rows": 0,
                "rejected_excess_columns_rows": 0,
            },
            "expected_time_columns": self.n, "ordered_contiguous_time_indices": indices == expected,
            "duplicate_time_indices": len(indices) - len(set(indices)),
            "missing_time_indices_first_30": sorted(set(expected) - set(indices))[:30],
            "unexpected_time_indices_first_30": sorted(set(indices) - set(expected))[:30],
            "unrecognized_columns_first_30": unrecognized[:30], "schema_valid": valid,
        }
        dump_json(self.folder / "COLUMN_AUDIT.json", self.headers)
        if not valid:
            raise AuditError(f"Unsupported {name} schema; expected id + ordered time0..time{self.n-1}, optionally followed only by unnamed empty columns. See COLUMN_AUDIT.json.")
        if ignored_tail:
            self.issue("TRAILING_EMPTY_HEADER_COLUMNS", f"Physical columns={len(physical_header)}; logical columns={len(header)}; trailing unnamed columns={ignored_tail}. Data cells are checked individually before exclusion.", filename=name, severity="INFO")
        return header

    def normalize_row(self, name: str, row_number: int, row: list[str]) -> list[str]:
        """Exclude only header-declared, exactly empty physical tail cells.

        The final named time cell is always part of the core, including when
        it is empty. Original bytes remain in HashedLines for file digests.
        """
        details = self.headers[name]
        counts = details["row_normalization"]
        counts["checked_rows"] += 1
        core_columns = self.n + 1
        trailing_columns = details["ignored_trailing_columns"]
        if len(row) < core_columns:
            counts["short_core_rows"] += 1
            return row  # Existing quality reporting retains the short row.
        if not trailing_columns:
            if len(row) > core_columns:
                counts["legacy_overlong_rows_without_trailing_header"] += 1
            return row  # No tail exclusion was authorized by this header.
        if len(row) == core_columns:
            counts["rows_without_declared_trailing_cells"] += 1
            return row
        if len(row) > core_columns + trailing_columns:
            counts["rejected_excess_columns_rows"] += 1
            self.issue("TRAILING_COLUMNS_EXCEED_HEADER", f"Data columns={len(row)} exceed physical header columns={core_columns + trailing_columns}; no cells were discarded.", filename=name, row=row_number, site_id=row[0], severity="ERROR")
            raise AuditError(f"{name} record {row_number} has columns beyond the declared empty tail; no automatic truncation. See COLUMN_AUDIT.json and ISSUES.csv.")
        trailer = row[core_columns:]
        if any(cell != "" for cell in trailer):
            counts["rejected_nonempty_trailing_rows"] += 1
            self.issue("NONEMPTY_DECLARED_TRAILING_CELL", "A cell under an unnamed trailing header is not exactly empty; no cells were discarded.", filename=name, row=row_number, site_id=row[0], severity="ERROR")
            raise AuditError(f"{name} record {row_number} contains data in an unnamed trailing column; refusing to discard it. See COLUMN_AUDIT.json and ISSUES.csv.")
        counts["rows_with_empty_trailing_cells_removed"] += 1
        counts["empty_trailing_cells_removed"] += len(trailer)
        if len(trailer) < trailing_columns:
            counts["rows_with_partial_declared_trailing_cells"] += 1
        return row[:core_columns]

    def sample(self, name: str):
        lines = HashedLines(self.inputs / name)
        try:
            reader = csv.reader(lines, delimiter="\t", strict=True)
            header = self.header(name, reader)
            rows = []
            for sample_index in range(int(self.cfg.get("sample_rows", 3))):
                row = next(reader, None)
                if row is None:
                    break
                physical_columns = len(row)
                row = self.normalize_row(name, sample_index + 2, row)
                rows.append({"site_id": row[0] if row else "", "columns": physical_columns,
                             "logical_columns": len(row), "ignored_trailing_cells": physical_columns - len(row),
                             "first_values": row[1:7], "last_values": row[-3:]})
                if len(row) != len(header):
                    self.issue("SAMPLE_ROW_WIDTH", f"Expected {len(header)} cells; found {len(row)}.", filename=name)
            self.headers[name]["sampled_rows"] = rows
            self.headers[name]["sample_only"] = True
            return len(rows)
        finally:
            lines.close()

    @staticmethod
    def numbers(tokens, np):
        missing = np.fromiter((token.strip().casefold() in MISSING for token in tokens), bool, count=len(tokens))
        values = ["nan" if missing[index] else token.strip() for index, token in enumerate(tokens)]
        invalid = np.zeros(len(tokens), dtype=bool)
        try:
            numbers = np.asarray(values, dtype=np.float64)
        except (ValueError, OverflowError):
            numbers = np.empty(len(tokens), dtype=np.float64)
            for index, token in enumerate(values):
                try:
                    numbers[index] = float(token)
                except (ValueError, OverflowError):
                    numbers[index] = np.nan
                    invalid[index] = True
        invalid |= np.isnan(numbers) & ~missing
        return numbers, missing, invalid

    @staticmethod
    def longest(mask, np) -> int:
        if not mask.any():
            return 0
        transitions = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
        return int((np.flatnonzero(transitions == -1) - np.flatnonzero(transitions == 1)).max())

    def month_slices(self):
        start = datetime(self.year, 1, 1)
        for month in range(1, 13):
            first = datetime(self.year, month, 1)
            after = datetime(self.year + (month == 12), month % 12 + 1, 1)
            lo = int((first - start).total_seconds() / (self.minutes * 60))
            hi = int((after - start).total_seconds() / (self.minutes * 60))
            if lo < self.n:
                yield month, lo, min(hi, self.n), hi - lo

    def scan_load(self, np):
        path = self.inputs / LOAD
        lines = HashedLines(path)
        total = Counter({key: 0 for key in ("finite", "missing", "invalid", "infinite", "negative", "zero")})
        duplicate_hashes = defaultdict(list)
        bad_width = empty_ids = rows_count = 0
        months = list(self.month_slices())
        energy_known = self.unit.get("raw_load_unit") == "kW"
        last_progress = 0.0
        try:
            reader = csv.reader(lines, delimiter="\t", strict=True)
            header = self.header(LOAD, reader)
            with (self.folder / "MONTHLY_AUDIT.csv").open("w", encoding="utf-8-sig", newline="") as output:
                monthly = csv.DictWriter(output, fieldnames=MONTH_FIELDS)
                monthly.writeheader()
                for row_number, row in enumerate(reader, 2):
                    row = self.normalize_row(LOAD, row_number, row)
                    rows_count += 1
                    site_id = row[0].strip() if row else ""
                    if site_id:
                        self.load_ids[site_id] += 1
                    else:
                        empty_ids += 1
                    values, missing, invalid = self.numbers(row[1:] if row else [], np)
                    finite = np.isfinite(values)
                    infinite = np.isinf(values)
                    negative = finite & (values < 0)
                    zero = finite & (values == 0)
                    counts = {"finite": int(finite.sum()), "missing": int(missing.sum()),
                              "invalid": int(invalid.sum()), "infinite": int(infinite.sum()),
                              "negative": int(negative.sum()), "zero": int(zero.sum())}
                    total.update(counts)
                    width_ok = len(row) == len(header)
                    if not width_ok:
                        bad_width += 1
                    flags = []
                    for condition, flag in ((not site_id, "EMPTY_ID"), (not width_ok, "ROW_WIDTH"),
                                            (counts["missing"] > 0, "MISSING"), (counts["invalid"] > 0, "NONNUMERIC"),
                                            (counts["infinite"] > 0, "INFINITE"), (counts["negative"] > 0, "NEGATIVE")):
                        if condition:
                            flags.append(flag)
                    clean = values[finite]
                    minimum = finite_number(clean.min()) if clean.size else None
                    maximum = finite_number(clean.max()) if clean.size else None
                    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                        mean = finite_number(clean.mean()) if clean.size else None
                        std = finite_number(clean.std()) if clean.size else None
                        summed = finite_number(clean.sum()) if clean.size else None
                    if clean.size and any(value is None for value in (mean, std, summed)):
                        flags.append("STATISTIC_OVERFLOW")
                    constant = bool(clean.size and minimum == maximum)
                    if constant:
                        flags.append("ALL_ZERO" if maximum == 0 and width_ok and counts["finite"] == self.n else "CONSTANT_FINITE")
                    matched = self.master.get(site_id, []) if site_id else []
                    master_record = matched[0] if len(matched) == 1 else {}
                    if not matched:
                        flags.append("NO_MASTER")
                    elif len(matched) > 1:
                        flags.append("AMBIGUOUS_MASTER")
                    complete = width_ok and counts["finite"] == self.n
                    observed_energy = finite_number(summed * self.minutes / 60) if energy_known and width_ok and summed is not None else None
                    item = {
                        "row_number": row_number, "site_id": site_id, "sector_group_id": master_record.get("sector_group_id", ""),
                        "sector_group": master_record.get("sector_group", ""), "master_matches": len(matched),
                        "load_id_occurrences": 0, "provided_values": len(values), "expected_values": self.n,
                        "absent_values": max(0, self.n - len(values)), "extra_values": max(0, len(values) - self.n),
                        **{key + "_values": value for key, value in counts.items()},
                        "nonfinite_ratio": float(1 - counts["finite"] / len(values)) if len(values) else None,
                        "min_value": minimum, "max_value": maximum, "mean_value": mean, "std_value": std,
                        "observed_energy_kwh": observed_energy,
                        "complete_period_energy_kwh": observed_energy if complete else None,
                        "longest_nonfinite_intervals": self.longest(~finite, np),
                        "longest_zero_intervals": self.longest(zero, np),
                        "constant_finite_profile": constant, "full_grid_finite": complete,
                        "nonnegative_nonconstant_full_grid": bool(complete and not counts["negative"] and not constant),
                        "duplicate_profile_group": "", "flags": flags,
                    }
                    self.profiles.append(item)
                    if complete:
                        canonical = np.asarray(values, dtype="<f8").copy()
                        canonical[canonical == 0] = 0.0
                        digest = hashlib.sha256(canonical.tobytes()).hexdigest()
                        duplicate_hashes[digest].append(len(self.profiles) - 1)
                    for flag in flags:
                        self.issue("LOAD_" + flag, f"provided={len(values)}, finite={counts['finite']}", filename=LOAD, row=row_number, site_id=site_id)
                    if width_ok:
                        for month, lo, hi, calendar_count in months:
                            segment = values[lo:hi]
                            good = segment[np.isfinite(segment)]
                            with np.errstate(over="ignore", invalid="ignore"):
                                month_sum = finite_number(good.sum()) if good.size else None
                                month_mean = finite_number(good.mean()) if good.size else None
                            month_energy = finite_number(month_sum * self.minutes / 60) if energy_known and month_sum is not None else None
                            monthly.writerow({"row_number": row_number, "site_id": site_id, "year": self.year,
                                              "month": month, "provided_intervals": len(segment),
                                              "calendar_month_intervals": calendar_count, "finite_intervals": int(good.size),
                                              "mean_value": month_mean, "max_value": finite_number(good.max()) if good.size else None,
                                              "observed_energy_kwh": month_energy,
                                              "complete_month_energy_kwh": month_energy if good.size == calendar_count else None})
                    now = time.monotonic()
                    if rows_count == 1 or now - last_progress >= 5:
                        self.log(f"load: rows={rows_count}; read={lines.bytes_read / 1024**2:.1f} MiB/{path.stat().st_size / 1024**2:.1f} MiB")
                        last_progress = now
            self.record_digest(path, lines.digest())
        finally:
            lines.close()
        duplicate_groups = []
        for digest, members in duplicate_hashes.items():
            if len(members) > 1:
                for index in members:
                    self.profiles[index]["duplicate_profile_group"] = digest
                    self.profiles[index]["flags"].append("DUPLICATE_FINITE_PROFILE")
                duplicate_groups.append({"profile_sha256": digest, "rows": len(members),
                                         "row_numbers": ";".join(str(self.profiles[i]["row_number"]) for i in members),
                                         "site_ids": ";".join(self.profiles[i]["site_id"] for i in members)})
                self.issue("DUPLICATE_FINITE_PROFILE_GROUP", f"{len(members)} complete finite profiles have identical numeric values; not proof of one company.", filename=LOAD)
        for item in self.profiles:
            count = self.load_ids.get(item["site_id"], 0)
            item["load_id_occurrences"] = count
            if count > 1:
                item["flags"].append("DUPLICATE_ID")
            item["flags"] = ";".join(item["flags"])
        for site_id, count in self.load_ids.items():
            if count > 1:
                self.issue("LOAD_DUPLICATE_ID", f"{count} load rows share this ID.", filename=LOAD, site_id=site_id)
        if rows_count != int(self.cfg["expected_site_rows"]):
            self.issue("LOAD_ROW_COUNT_REFERENCE", f"Observed {rows_count}; published reference {self.cfg['expected_site_rows']}. Observed rows were not truncated.", filename=LOAD)
        self.summary["primary"] = {
            "mode": "full", "rows": rows_count, "unique_ids": len(self.load_ids), "empty_id_rows": empty_ids,
            "duplicate_ids_count": sum(count > 1 for count in self.load_ids.values()),
            "duplicate_id_excess": sum(count - 1 for count in self.load_ids.values()),
            "bad_width_rows": bad_width, "value_counts": dict(total),
            "absent_values_due_to_short_rows": sum(row["absent_values"] for row in self.profiles),
            "extra_values_due_to_long_rows": sum(row["extra_values"] for row in self.profiles),
            "full_grid_finite_rows": sum(row["full_grid_finite"] for row in self.profiles),
            "nonnegative_nonconstant_full_grid_rows": sum(row["nonnegative_nonconstant_full_grid"] for row in self.profiles),
            "duplicate_finite_profile_groups": len(duplicate_groups),
            "profile_equality_scope": "complete finite numeric profiles; -0.0 canonicalized to 0.0; no automatic deduplication",
        }
        write_csv(self.folder / "PROFILE_AUDIT.csv", PROFILE_FIELDS, self.profiles)
        write_csv(self.folder / "DUPLICATE_PROFILES.csv", ("profile_sha256", "rows", "row_numbers", "site_ids"), duplicate_groups)
        self.log(f"load complete: rows={rows_count}; unique IDs={len(self.load_ids)}")

    def scan_hlt(self, np):
        path = self.inputs / HLT
        lines = HashedLines(path)
        rows = nonbinary = bad_width = 0
        last = 0.0
        output_rows = []
        try:
            reader = csv.reader(lines, delimiter="\t", strict=True)
            header = self.header(HLT, reader)
            for row_number, row in enumerate(reader, 2):
                row = self.normalize_row(HLT, row_number, row)
                rows += 1
                site_id = row[0].strip() if row else ""
                if site_id:
                    self.hlt_ids[site_id] += 1
                else:
                    self.issue("HLT_EMPTY_ID", "No site ID.", filename=HLT, row=row_number)
                arr, missing, invalid = self.numbers(row[1:] if row else [], np)
                valid = np.isfinite(arr) & ((arr == 0) | (arr == 1))
                bad = int((~valid).sum())
                nonbinary += bad
                if len(row) != len(header):
                    bad_width += 1
                    self.issue("HLT_ROW_WIDTH", f"Found {len(row)} cells; expected {len(header)}.", filename=HLT, row=row_number, site_id=site_id)
                if bad:
                    self.issue("HLT_NONBINARY", f"{bad} cells are not finite 0/1.", filename=HLT, row=row_number, site_id=site_id)
                output_rows.append({"row_number": row_number, "site_id": site_id,
                                    "provided_values": len(arr), "ones": int((arr == 1).sum()),
                                    "zeros": int((arr == 0).sum()), "nonbinary_values": bad})
                now = time.monotonic()
                if rows == 1 or now - last >= 5:
                    self.log(f"HLT: rows={rows}; read={lines.bytes_read / 1024**2:.1f} MiB")
                    last = now
            self.record_digest(path, lines.digest())
        finally:
            lines.close()
        for site_id, count in self.hlt_ids.items():
            if count > 1:
                self.issue("HLT_DUPLICATE_ID", f"{count} rows share this ID.", filename=HLT, site_id=site_id)
        self.summary["hlt"] = {"mode": "full", "rows": rows, "unique_ids": len(self.hlt_ids),
                               "nonbinary_values": nonbinary, "bad_width_rows": bad_width}
        write_csv(self.folder / "HLT_AUDIT.csv", ("row_number", "site_id", "provided_values", "ones", "zeros", "nonbinary_values"), output_rows)

    def alignment_and_sectors(self):
        full = self.action == "run"
        all_ids = set(self.master) | set(self.load_ids) | set(self.hlt_ids)
        alignment = []
        for site_id in sorted(all_ids):
            matched = self.master.get(site_id, [])
            flags = []
            if full:
                if site_id not in self.master:
                    flags.append("NO_MASTER")
                if site_id not in self.load_ids:
                    flags.append("NO_LOAD")
                if self.include_hlt and site_id not in self.hlt_ids:
                    flags.append("NO_HLT")
            if len(matched) > 1:
                flags.append("DUPLICATE_MASTER_ID")
            if self.load_ids.get(site_id, 0) > 1:
                flags.append("DUPLICATE_LOAD_ID")
            alignment.append({"site_id": site_id, "master_rows": len(matched),
                              "load_rows": self.load_ids.get(site_id, 0) if full else "NOT_SCANNED",
                              "hlt_rows": self.hlt_ids.get(site_id, 0) if full and self.include_hlt else "NOT_SCANNED",
                              "sector_group_id": matched[0]["sector_group_id"] if len(matched) == 1 else "",
                              "flags": ";".join(flags)})
        if full:
            no_master = set(self.load_ids) - set(self.master)
            no_load = set(self.master) - set(self.load_ids)
            if no_master:
                self.issue("LOAD_IDS_WITHOUT_MASTER", f"{len(no_master)} IDs; see ID_ALIGNMENT.csv")
            if no_load:
                self.issue("MASTER_IDS_WITHOUT_LOAD", f"{len(no_load)} IDs; see ID_ALIGNMENT.csv")
            self.summary["alignment"] = {"load_ids_without_master": len(no_master), "master_ids_without_load": len(no_load),
                                         "load_ids_with_unique_master": sum(len(self.master.get(i, [])) == 1 for i in self.load_ids)}
            if self.include_hlt:
                self.summary["alignment"].update({"load_ids_without_hlt": len(set(self.load_ids) - set(self.hlt_ids)),
                                                   "hlt_ids_without_load": len(set(self.hlt_ids) - set(self.load_ids))})
                if set(self.load_ids) != set(self.hlt_ids):
                    self.issue("LOAD_HLT_ID_MISMATCH", "Load and HLT unique ID sets differ; see ID_ALIGNMENT.csv")
        else:
            self.summary["alignment"] = {"status": "NOT_EVALUATED_PREFLIGHT"}
        write_csv(self.folder / "ID_ALIGNMENT.csv", ("site_id", "master_rows", "load_rows", "hlt_rows", "sector_group_id", "flags"), alignment)
        sector_rows = []
        groups = sorted({row["sector_group_id"] for row in self.master_rows})
        for group in groups:
            records = [row for row in self.master_rows if row["sector_group_id"] == group]
            ids = {row["id"] for row in records if row["id"]}
            unique_join = {site_id for site_id in ids if len(self.master[site_id]) == 1 and site_id in self.load_ids}
            sector_rows.append({"sector_group_id": group, "sector_labels": ";".join(sorted({r["sector_group"] for r in records if r["sector_group"]})),
                                "metadata_rows": len(records), "metadata_unique_ids": len(ids),
                                "unique_load_ids_with_unique_metadata": len(unique_join) if full else "NOT_SCANNED",
                                "load_rows_with_unique_metadata": sum(self.load_ids[i] for i in unique_join) if full else "NOT_SCANNED"})
        write_csv(self.folder / "SECTOR_COUNTS.csv", ("sector_group_id", "sector_labels", "metadata_rows", "metadata_unique_ids",
                  "unique_load_ids_with_unique_metadata", "load_rows_with_unique_metadata"), sector_rows)
        self.summary["sector_C"] = next((row for row in sector_rows if row["sector_group_id"] == "C"), None)
        self.summary["entity_count_caution"] = "Counts are site/grid-connection profile IDs; unique legal-company count is not established."

    def remaining_hashes(self):
        if self.action != "run":
            return
        for path in [self.inputs / HLT, *self.archive_paths]:
            key = path.relative_to(self.root).as_posix()
            if key not in self.hashes:
                self.log(f"Hashing {path.name} ({path.stat().st_size / 1024**2:.1f} MiB)")
                self.record_digest(path, hash_file(path))

    def inventory(self):
        rows = []
        try:
            paths = [p for p in self.inputs.iterdir() if p.is_file()] if self.inputs.is_dir() else []
        except OSError:
            paths = []
        paths += [p for p in self.input_stamps if p not in paths]
        paths += [p for p in getattr(self, "archive_paths", []) if p not in paths]
        for path in sorted(paths):
            key = path.relative_to(self.root).as_posix()
            name = path.name
            role = "load_primary" if name == LOAD else "master" if name == MASTER else "hlt" if name == HLT else "documentation" if name in DOCUMENTS else "official_archive_optional" if name == "load-profile-data.zip" else "excluded_auxiliary"
            try:
                current_size = path.stat().st_size
            except OSError:
                current_size = None
            row = {"relative_path": key, "role": role, "size": current_size,
                   "data_rows_scanned": "YES" if self.action == "run" and (name == LOAD or name == MASTER or (name == HLT and self.include_hlt)) else "METADATA_ONLY" if name == MASTER else "NO",
                   "hash_status": "FULL_FILE" if key in self.hashes else "NOT_HASHED",
                   "md5": "", "sha256": "", "reference_match": "NOT_CHECKED"}
            row.update(self.hashes.get(key, {}))
            rows.append(row)
        write_csv(self.folder / "FILE_INVENTORY.csv", ("relative_path", "role", "size", "data_rows_scanned", "hash_status", "md5", "sha256", "reference_match"), rows)
        self.summary["file_hashes"] = self.hashes
        self.summary["auxiliary_files_excluded_from_load_rows"] = [row["relative_path"] for row in rows if row["role"] == "excluded_auxiliary"]

    def assert_unchanged(self):
        for path, original in self.input_stamps.items():
            if not path.is_file() or stamp(path) != original:
                raise AuditError(f"Input file changed during audit; do not accept this run: {path}")

    def human_report(self):
        s = self.summary
        p, m = s.get("primary", {}), s.get("metadata", {})
        c = s.get("sector_C") or {}
        text = ["VEA 원본 데이터 확인 결과", "", f"실행 ID: {self.run_id}",
                f"작업: {self.action}", f"실행 상태: {s['status']}",
                f"자료 검토 상태: {s.get('data_review', 'NOT_COMPLETED')}",
                f"주 CSV: {self.inputs / LOAD}", "",
                f"메타데이터 행/고유 ID: {m.get('rows', '미확인')} / {m.get('unique_ids', '미확인')}",
                f"주 CSV 전체 행/고유 ID: {p.get('rows', '전체 읽기 전')} / {p.get('unique_ids', '전체 읽기 전')}",
                f"주 CSV 중복 ID 수: {p.get('duplicate_ids_count', '전체 읽기 전')}",
                f"제조업 섹션 C 메타데이터 고유 ID: {c.get('metadata_unique_ids', '없음/미확인')}",
                f"섹션 C의 주 CSV 고유 ID(메타데이터 단일 연결): {c.get('unique_load_ids_with_unique_metadata', '미확인')}",
                f"원자료 단위: {self.unit.get('raw_load_unit', '미확인')}",
                f"값 유형별 수: {json.dumps(p.get('value_counts', {}), ensure_ascii=False)}", "",
                "PROFILE_AUDIT.csv: 프로파일별 결측·비숫자·무한값·음수·0·연속 결측·기초 통계.",
                "missing_values는 실제 결측 토큰 수이며, 짧은 행에서 아예 없는 칸은 absent_values로 별도 기록합니다.",
                "MONTHLY_AUDIT.csv: 명목 월별 관측 통계. 결측을 보간하지 않았습니다.",
                "SECTOR_COUNTS.csv: 전체 및 섹션 C를 구분하기 위한 업종 집계.",
                "ID_ALIGNMENT.csv: 메타데이터/주 CSV/선택한 HLT의 ID 연결 상태.",
                "FILE_INVENTORY.csv: 실제 파일 해시와 공개 MD5 대조. v1.0 개별 파일과 v1.0.1 ZIP을 구분합니다.", "",
                "전체 원본 품질 통계이며, 훈련기간만으로 정한 표본선정 결과가 아닙니다.",
                "사이트/접속점 ID 수를 독립 법인기업 수로 해석하지 않습니다.",
                "시간축은 time열의 명목 15분 구간입니다. 시간대·DST를 임의 지정하지 않았습니다.",
                "id와 모든 time열 뒤의 이름 없는 빈 헤더 칸만 형식상 끝열로 허용합니다.",
                "그 끝열의 실제 값도 정확히 빈 문자열일 때만 계산에서 제외하며, 마지막 time열의 결측은 보존합니다.",
                "물리/논리 열 수와 행별 처리 건수는 COLUMN_AUDIT.json의 row_normalization을 확인하십시오.",
                "kW가 확인된 경우 관측 구간 에너지는 sum(kW)*0.25h로 계산합니다.",
                "observed_energy_kwh는 유효 관측값만의 합이며 결측이 있는 연간 총량으로 해석하지 않습니다.",
                "complete_period_energy_kwh는 열 수와 모든 유한값이 완전한 행에만 기록합니다.",
                "단위 미확정 시 kWh 통계는 비워 둡니다. 원본 값 변환·보간·제거·군집화·학습은 수행하지 않습니다.", "",
                f"HLT 확인 범위: {s.get('hlt', {}).get('mode', '미확인')}",
                "기본 Run은 HLT 헤더/일부 행과 전체 파일 해시를 확인합니다. 전체 0/1·ID 검사는 -IncludeHlt에서 수행합니다.",
                f"검토 항목별 수: {json.dumps(dict(self.issue_counts), ensure_ascii=False)}",
                "REVIEW_REQUIRED는 감사가 찾아낸 검토 사항이 있다는 뜻입니다. 자동 자료 삭제나 자동 보정을 하지 않습니다.",
                "Preflight에서는 주 CSV 전체 행수와 전체 품질을 확정하지 않습니다."]
        if s.get("error"):
            text += ["", "실패 내용: " + s["error"]]
        (self.folder / "README_RESULT_KO.txt").write_text("\n".join(text) + "\n", encoding="utf-8-sig")

    def finalize(self, success: bool):
        self.summary["status"] = "COMPLETE" if success else "FAILED"
        self.summary["data_review"] = "REVIEW_REQUIRED" if self.review_count else "PASS" if success else "NOT_COMPLETED"
        if not success:
            self.summary["data_review"] = "NOT_COMPLETED"
        self.summary["issue_counts"] = dict(self.issue_counts)
        self.summary["column_normalization"] = {
            name: {
                "physical_columns": detail["physical_columns"],
                "logical_columns": detail["logical_columns"],
                "logical_time_columns": detail["logical_time_columns"],
                "ignored_trailing_columns": detail["ignored_trailing_columns"],
                "row_normalization": detail["row_normalization"],
            }
            for name, detail in self.headers.items()
        }
        self.summary["issue_examples_written"] = len(self.issue_examples)
        self.summary["issue_examples_truncated"] = sum(self.issue_counts.values()) > len(self.issue_examples)
        self.summary["finished_utc"] = utc_now()
        self.summary["elapsed_seconds"] = round(time.monotonic() - self.start_time, 3)
        dump_json(self.folder / "COLUMN_AUDIT.json", self.headers)
        write_csv(self.folder / "ISSUES.csv", ("severity", "code", "file", "row_number", "site_id", "detail"), self.issue_examples)
        self.inventory()
        dump_json(self.folder / "SUMMARY.json", self.summary)
        self.human_report()
        if not success:
            dump_json(self.folder / "FAILED.json", {"run_id": self.run_id, "error": self.summary.get("error"), "finished_utc": utc_now()})
        self.log(f"Audit {'completed' if success else 'failed'}; review={self.summary['data_review']}; elapsed={self.summary['elapsed_seconds']}s")
        if self.log_stream:
            self.log_stream.close()
            self.log_stream = None
        entries = []
        for path in sorted(self.folder.rglob("*")):
            if path.is_file() and path.name not in {"MANIFEST.json", "COMPLETE.json"}:
                digest = hash_file(path)
                entries.append({"path": path.relative_to(self.folder).as_posix(), "size": digest["size"], "sha256": digest["sha256"]})
        manifest = {"schema_version": 1, "run_id": self.run_id, "files": entries,
                    "contents": "audit reports and small documentation only; no raw load/master/HLT CSV or input archive"}
        dump_json(self.folder / "MANIFEST.json", manifest)
        if success:
            dump_json(self.folder / "COMPLETE.json", {"schema_version": 1, "run_id": self.run_id,
                      "manifest_sha256": hash_file(self.folder / "MANIFEST.json")["sha256"],
                      "data_review": self.summary["data_review"], "action": self.action})
        archive = self.folder.with_suffix(".zip")
        temporary = archive.with_name(archive.name + "." + uuid.uuid4().hex + ".tmp")
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED) as z:
            for path in sorted(self.folder.rglob("*")):
                if path.is_file():
                    z.write(path, arcname=path.relative_to(self.folder).as_posix())
        with zipfile.ZipFile(temporary) as z:
            if z.testzip() is not None:
                raise AuditError("Result ZIP failed its CRC check.")
        os.replace(temporary, archive)
        console(f"RESULT DIRECTORY: {self.folder}")
        console(f"UPLOAD THIS ZIP: {archive}")
        console(f"AUDIT {'COMPLETE' if success else 'FAILED'} | action={self.action} | data_review={self.summary['data_review']}")

    def execute(self) -> int:
        try:
            self.acquire()
        except (Exception, KeyboardInterrupt):
            self.release()
            raise
        try:
            self.log(f"VEA raw data audit v{VERSION} | action={self.action} | root={self.root}")
            import numpy as np
            self.summary["numpy_version"] = np.__version__
            self.register_inputs()
            self.documents()
            self.read_master()
            if self.action == "preflight":
                count = self.sample(LOAD)
                self.sample(HLT)
                self.summary["primary"] = {"mode": "sample_only", "sampled_rows": count,
                                           "rows": None, "unique_ids": None}
                self.summary["hlt"] = {"mode": "header_and_sample"}
            else:
                self.scan_load(np)
                if self.include_hlt:
                    self.scan_hlt(np)
                else:
                    self.sample(HLT)
                    self.summary["hlt"] = {"mode": "header_and_sample", "full_binary_and_id_validation": "NOT_RUN"}
            self.alignment_and_sectors()
            self.remaining_hashes()
            self.assert_unchanged()
            self.finalize(True)
            return 0
        except (Exception, KeyboardInterrupt) as exc:
            self.summary["error"] = f"{type(exc).__name__}: {exc}"
            self.log("ERROR: " + self.summary["error"])
            (self.folder / "ERROR_TRACEBACK.txt").write_text(traceback.format_exc(), encoding="utf-8")
            completed = self.folder / "COMPLETE.json"
            if completed.is_file():
                completed.unlink()  # Only this run's newly created completion receipt.
            try:
                self.finalize(False)
            except Exception as report_exc:
                console(f"Failure report packaging could not complete: {report_exc}; preserve {self.folder}")
            return 2
        finally:
            self.release()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--action", required=True, choices=("preflight", "run"))
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--include-hlt", action="store_true")
    args = parser.parse_args()
    if args.include_hlt and args.action != "run":
        parser.error("--include-hlt is only supported with --action run.")
    try:
        csv.field_size_limit(10 * 1024 * 1024)
        audit = Audit(args.root, args.action, args.config, args.include_hlt)
        return audit.execute()
    except (Exception, KeyboardInterrupt) as exc:
        console(f"AUDIT COULD NOT START: {type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
