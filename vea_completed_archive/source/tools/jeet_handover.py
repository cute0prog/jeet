#!/usr/bin/env python3
"""Copy JEET VEA data/results between computers without putting them in Git.

Python 3.10+, standard library only. This transfers files; it does not resume
training or install an environment. The destination is an ordinary directory.

Examples (run from a PowerShell prompt):
  python tools/jeet_handover.py --root D:\\jeet export --destination E:\\JEET_Transfer --include-inputs
  python tools/jeet_handover.py --root D:\\jeet verify --bundle E:\\JEET_Transfer\\JEET_HANDOVER_...
  python tools/jeet_handover.py --root D:\\jeet import --bundle E:\\JEET_Transfer\\JEET_HANDOVER_...

Only vea/cache, vea/results, vea/docs/directives, and optionally vea/inputs are
restored. Selected .local reports are transferred as provenance only and are
never restored over the receiving machine's configuration. Code is transferred
through Git; a clean checkout of the recorded commit is required for import.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import socket
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
import uuid


VERSION = "1.0.0"
MANIFEST_SCHEMA = "jeet-handover-manifest-v1"
COMPLETE_SCHEMA = "jeet-handover-complete-v1"
PROJECT_SCOPES = ("vea/cache", "vea/results", "vea/docs/directives")
INPUT_SCOPE = "vea/inputs"
METADATA_SCOPES = (
    ".local/environment",
    ".local/git",
    ".local/setup",
    ".local/vea-machine.json",
)
ACTIVE_MARKER = ".local/vea-active-run.json"
CHUNK_SIZE = 4 * 1024 * 1024
MAX_MANIFEST_BYTES = 128 * 1024 * 1024
REPARSE_FLAG = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
RESERVED_WIN_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)
}


class HandoverError(Exception):
    """An actionable transfer error that should not print a Python traceback."""


def log(message: str) -> None:
    print(message, flush=True)


def absolute_path(value: str | Path) -> Path:
    return Path(os.path.abspath(os.path.expanduser(str(value))))


def is_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & REPARSE_FLAG
    )


def assert_no_reparse(path: Path, *, allow_missing: bool = False) -> None:
    """Inspect components before resolve(), which would otherwise follow links."""
    for component in reversed((path,) + tuple(path.parents)):
        try:
            info = component.lstat()
        except FileNotFoundError:
            if allow_missing:
                return
            raise HandoverError(f"Path does not exist: {component}") from None
        if is_reparse(info):
            raise HandoverError(f"Symlink/junction/reparse point is not allowed: {component}")
        if component != path and not stat.S_ISDIR(info.st_mode):
            raise HandoverError(f"A parent path is not a directory: {component}")


def checked_directory(value: str | Path) -> Path:
    path = absolute_path(value)
    assert_no_reparse(path)
    if not path.is_dir():
        raise HandoverError(f"Expected a directory: {path}")
    return path


def within(path: Path, parent: Path) -> bool:
    try:
        left = os.path.normcase(os.path.abspath(path))
        right = os.path.normcase(os.path.abspath(parent))
        return os.path.commonpath((left, right)) == right
    except ValueError:
        return False


def assert_separate(first: Path, second: Path) -> None:
    if within(first, second) or within(second, first):
        raise HandoverError(
            f"Source and destination must not overlap: {first} / {second}. "
            "Choose a transfer location outside the JEET root."
        )


def assert_idle(root: Path) -> None:
    marker = root / ACTIVE_MARKER
    assert_no_reparse(marker, allow_missing=True)
    if os.path.lexists(marker):
        raise HandoverError(
            f"Active-run marker exists: {marker}. Stop the VEA runner normally "
            "and wait for it to finish writing files before export/import. "
            "This tool does not remove the marker."
        )


def git_command(root: Path, *arguments: str, allow_detached: bool = False) -> str:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        env.pop(key, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *arguments],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env=env,
        )
    except FileNotFoundError:
        raise HandoverError("Git was not found. Install Git, then reopen PowerShell.") from None
    if allow_detached and result.returncode == 1:
        return "(detached HEAD)"
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise HandoverError(
            "Git check failed. Complete repository Setup/Save first. "
            + detail[:1200]
        )
    return result.stdout.strip()


def clean_git_state(root: Path) -> dict:
    top = absolute_path(git_command(root, "rev-parse", "--show-toplevel"))
    if os.path.normcase(str(top)) != os.path.normcase(str(root)):
        raise HandoverError(
            f"--root must be the Git repository root. Git reports: {top}"
        )
    commit = git_command(root, "rev-parse", "--verify", "HEAD")
    if not COMMIT_RE.fullmatch(commit):
        raise HandoverError("A valid Git HEAD commit is required. Run repository Save first.")
    status = git_command(root, "status", "--porcelain=v1", "--untracked-files=all")
    if status:
        preview = "\n".join(status.splitlines()[:10])
        raise HandoverError(
            "The code checkout is not clean. Review and Save/commit the intended "
            "code changes first; data and results must be ignored by Git.\n" + preview
        )
    branch = git_command(root, "symbolic-ref", "--quiet", "--short", "HEAD", allow_detached=True)
    return {"commit": commit, "branch": branch, "clean": True, "status_porcelain": ""}


def relative_parts(value: str) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise HandoverError("Invalid manifest relative path.")
    path = PurePosixPath(value)
    parts = tuple(value.split("/"))
    if path.is_absolute() or any(part in ("", ".", "..") for part in parts):
        raise HandoverError(f"Unsafe relative path: {value}")
    for part in parts:
        if any(char in part for char in '<>:"|?*') or any(ord(char) < 32 for char in part) or part != part.rstrip(" ."):
            raise HandoverError(f"Path is not portable to Windows: {value}")
        if part.split(".", 1)[0].upper() in RESERVED_WIN_NAMES:
            raise HandoverError(f"Reserved Windows device path: {value}")
    return parts


def under_scope(relative: str, scope: str) -> bool:
    return relative == scope or relative.startswith(scope + "/")


def metadata_file_allowed(relative: str) -> bool:
    return relative == ".local/vea-machine.json" or any(
        relative.startswith(scope + "/") for scope in METADATA_SCOPES[:-1]
    )


def walk_error(error: OSError) -> None:
    raise HandoverError(f"Cannot read transfer directory: {error}")


def excluded(relative: str, *, metadata: bool) -> bool:
    parts = relative.split("/")
    for part in parts:
        name = part.casefold()
        if name in {".git", "venv", "__pycache__", ".locks", "locks"}:
            return True
        if name.startswith(".venv") or name.startswith(".jeet-transfer-"):
            return True
        if name in {"lock", ".lock"} or name.endswith((".lock", ".lck", ".lockfile", ".pyc", ".pyo")):
            return True
        if name.endswith(".lock.json"):
            return True
        if metadata and (
            name in {".env", ".netrc", ".npmrc", ".pypirc", ".ssh", "id_rsa", "id_ed25519"}
            or name.startswith(".env.")
            or any(word in name for word in ("credential", "password", "secret", "token"))
        ):
            return True
    return relative.casefold() == ACTIVE_MARKER.casefold()


def file_stamp(path: Path) -> tuple[int, int, int, int]:
    info = path.lstat()
    if is_reparse(info) or not stat.S_ISREG(info.st_mode):
        raise HandoverError(f"Expected an ordinary file, not a link or special file: {path}")
    return (info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)


def collect_source_files(root: Path, include_inputs: bool) -> list[dict]:
    scopes = [(scope, "project_data") for scope in PROJECT_SCOPES]
    if include_inputs:
        scopes.append((INPUT_SCOPE, "project_data"))
    scopes += [(scope, "machine_metadata") for scope in METADATA_SCOPES]
    files: list[dict] = []
    seen: set[str] = set()

    def add_file(path: Path, category: str) -> None:
        relative = path.relative_to(root).as_posix()
        relative_parts(relative)
        if excluded(relative, metadata=category == "machine_metadata"):
            return
        folded = relative.casefold()
        if folded in seen:
            raise HandoverError(f"Duplicate or case-colliding source path: {relative}")
        seen.add(folded)
        files.append({"relative_path": relative, "category": category, "stamp": file_stamp(path)})

    for scope, category in scopes:
        scope_path = root.joinpath(*scope.split("/"))
        assert_no_reparse(scope_path, allow_missing=True)
        if not os.path.lexists(scope_path):
            continue
        info = scope_path.lstat()
        if stat.S_ISREG(info.st_mode):
            if scope != ".local/vea-machine.json":
                raise HandoverError(f"Transfer scope must be a directory: {scope_path}")
            add_file(scope_path, category)
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise HandoverError(f"Unexpected source file type: {scope_path}")
        if scope == ".local/vea-machine.json":
            raise HandoverError(f"Machine configuration must be a file: {scope_path}")
        for directory, directories, names in os.walk(scope_path, followlinks=False, onerror=walk_error):
            directory_path = Path(directory)
            assert_no_reparse(directory_path)
            retained = []
            for name in sorted(directories):
                candidate = directory_path / name
                relative = candidate.relative_to(root).as_posix()
                if excluded(relative, metadata=category == "machine_metadata"):
                    continue
                relative_parts(relative)
                assert_no_reparse(candidate)
                retained.append(name)
            directories[:] = retained
            for name in sorted(names):
                candidate = directory_path / name
                relative = candidate.relative_to(root).as_posix()
                if excluded(relative, metadata=category == "machine_metadata"):
                    continue
                assert_no_reparse(candidate)
                add_file(candidate, category)
    return sorted(files, key=lambda entry: entry["relative_path"])


def stable_hash(path: Path, *, expected_size: int | None = None) -> tuple[str, int]:
    assert_no_reparse(path)
    before = file_stamp(path)
    if expected_size is not None and before[0] != expected_size:
        raise HandoverError(f"File size differs from manifest: {path}")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(CHUNK_SIZE)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    after = file_stamp(path)
    if before != after or size != before[0]:
        raise HandoverError(f"File changed while being read: {path}")
    return digest.hexdigest(), size


def publish_new_file(temporary: Path, target: Path) -> None:
    """Publish an already verified file without replacing any existing target."""
    assert_no_reparse(target.parent)
    if os.name == "nt":
        # Unlike POSIX rename, Windows rename fails if target already exists.
        os.rename(temporary, target)
    else:
        # link() is an exclusive creation on POSIX. Both paths share a directory.
        os.link(temporary, target, follow_symlinks=False)
        temporary.unlink()


def copy_new_file(source: Path, target: Path, *, expected: dict | None = None) -> tuple[str, int, int]:
    assert_no_reparse(source)
    before = file_stamp(source)
    if expected is not None and before[0] != expected["size"]:
        raise HandoverError(f"Bundle source size changed before copy: {source}")
    assert_no_reparse(target.parent, allow_missing=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    assert_no_reparse(target.parent)
    if os.path.lexists(target):
        raise HandoverError(f"Target appeared during transfer; no overwrite performed: {target}")
    fd, temp_name = tempfile.mkstemp(prefix=".jeet-transfer-", suffix=".partial", dir=target.parent)
    temporary = Path(temp_name)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as output:
            with source.open("rb") as incoming:
                while True:
                    chunk = incoming.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    output.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
            output.flush()
            os.fsync(output.fileno())
        after = file_stamp(source)
        if before != after or size != before[0]:
            raise HandoverError(f"Source changed during copy; bundle/import is incomplete: {source}")
        checksum = digest.hexdigest()
        if expected is not None and checksum != expected["sha256"]:
            raise HandoverError(f"Bundle source hash changed during copy: {source}")
        if temporary.stat().st_size != size:
            raise HandoverError(f"Copied file size verification failed: {target}")
        # Import performs a target readback before publishing. Export checksums
        # are computed during copy; the separate Verify command reads the bundle.
        if expected is not None:
            stored_hash, _ = stable_hash(temporary, expected_size=size)
            if stored_hash != checksum:
                raise HandoverError(f"Copied file hash verification failed: {target}")
        os.utime(temporary, ns=(before[1], before[1]))
        try:
            publish_new_file(temporary, target)
        except FileExistsError:
            raise HandoverError(f"Target already exists; no overwrite performed: {target}") from None
        return checksum, size, before[1]
    finally:
        if temporary.exists():
            temporary.unlink()


def write_new_json(path: Path, value: dict) -> bytes:
    data = (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, temp_name = tempfile.mkstemp(prefix=".jeet-transfer-", suffix=".partial", dir=path.parent)
    temporary = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        publish_new_file(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return data


def source_snapshot(files: list[dict]) -> dict[str, tuple]:
    return {entry["relative_path"]: entry["stamp"] for entry in files}


def progress(action: str, index: int, total: int) -> None:
    if index == total or index % 100 == 0:
        log(f"[{action}] {index}/{total} files")


def export_bundle(root: Path, destination_value: str, include_inputs: bool) -> None:
    root = checked_directory(root)
    assert_idle(root)
    git_state = clean_git_state(root)
    destination = absolute_path(destination_value)
    assert_no_reparse(destination, allow_missing=True)
    assert_separate(root, destination)
    destination.mkdir(parents=True, exist_ok=True)
    assert_no_reparse(destination)
    if not destination.is_dir():
        raise HandoverError(f"Transfer destination is not a directory: {destination}")
    files = collect_source_files(root, include_inputs)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    transfer_id = f"JEET_HANDOVER_{timestamp}_{uuid.uuid4().hex[:8]}"
    bundle = destination / transfer_id
    bundle.mkdir(exist_ok=False)
    log(f"[export] Bundle: {bundle}")
    log(f"[export] {len(files)} files; inputs={'included' if include_inputs else 'not included'}")
    records = []
    try:
        for number, entry in enumerate(files, 1):
            relative = entry["relative_path"]
            source = root.joinpath(*relative_parts(relative))
            if file_stamp(source) != entry["stamp"]:
                raise HandoverError(f"Source changed after export inventory: {source}")
            prefix = "payload" if entry["category"] == "project_data" else "metadata"
            bundle_relative = prefix + "/" + relative
            target = bundle.joinpath(*relative_parts(bundle_relative))
            checksum, size, mtime_ns = copy_new_file(source, target)
            records.append({
                "relative_path": relative,
                "bundle_path": bundle_relative,
                "category": entry["category"],
                "size": size,
                "sha256": checksum,
                "source_mtime_ns": mtime_ns,
            })
            progress("export", number, len(files))
        assert_idle(root)
        final_git = clean_git_state(root)
        if final_git != git_state:
            raise HandoverError("Git identity changed during export. No COMPLETE marker will be written.")
        after_files = collect_source_files(root, include_inputs)
        if source_snapshot(files) != source_snapshot(after_files):
            raise HandoverError("Source file inventory changed during export. Stop all writers and export again.")
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "tool_version": VERSION,
            "transfer_id": transfer_id,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "source": {
                "root": str(root),
                "computer": socket.gethostname(),
                "platform": platform.platform(),
                "python_version": platform.python_version(),
                "git": git_state,
            },
            "include_inputs": include_inputs,
            "project_scopes": list(PROJECT_SCOPES) + ([INPUT_SCOPE] if include_inputs else []),
            "metadata_scopes": list(METADATA_SCOPES),
            "metadata_restore_policy": "provenance_only_never_restore",
            "exclusions": [
                "Git metadata and virtual environments", "links/junctions/reparse points rejected",
                "runtime lock files and active-run marker", "transfer partial files and Python bytecode",
                "credential/secret-like names within metadata scopes",
            ],
            "training_resume_implemented": False,
            "files": records,
        }
        manifest_bytes = write_new_json(bundle / "MANIFEST.json", manifest)
        write_new_json(bundle / "COMPLETE.json", {
            "schema": COMPLETE_SCHEMA,
            "transfer_id": transfer_id,
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "manifest_size": len(manifest_bytes),
            "file_count": len(records),
            "project_file_count": sum(item["category"] == "project_data" for item in records),
            "metadata_file_count": sum(item["category"] == "machine_metadata" for item in records),
            "total_bytes": sum(item["size"] for item in records),
            "completed_utc": datetime.now(timezone.utc).isoformat(),
        })
    except BaseException:
        log(f"[export] INCOMPLETE: {bundle}. A bundle without a valid COMPLETE.json must not be imported.")
        raise
    log(f"[export] COMPLETE: {bundle}")
    log(f"[export] Code commit: {git_state['commit']}")
    if not include_inputs:
        log("[export] Raw inputs were not copied. The receiving PC must already have the identical inputs.")
    log("[export] Keep .local metadata as provenance only; install/create the receiving PC's environment separately.")


def no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise HandoverError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path: Path, limit: int) -> tuple[dict, bytes]:
    assert_no_reparse(path)
    before = file_stamp(path)
    if before[0] > limit:
        raise HandoverError(f"Manifest/control file is too large: {path}")
    data = path.read_bytes()
    if file_stamp(path) != before or len(data) != before[0]:
        raise HandoverError(f"Control file changed while being read: {path}")
    try:
        result = json.loads(data.decode("utf-8-sig"), object_pairs_hook=no_duplicate_keys)
    except (UnicodeError, ValueError) as exc:
        raise HandoverError(f"Invalid JSON in {path.name}: {exc}") from None
    if not isinstance(result, dict):
        raise HandoverError(f"Expected a JSON object in {path.name}")
    return result, data


def validate_manifest(bundle: Path) -> tuple[dict, dict, bytes]:
    complete, _ = read_json(bundle / "COMPLETE.json", 1024 * 1024)
    manifest, manifest_bytes = read_json(bundle / "MANIFEST.json", MAX_MANIFEST_BYTES)
    if complete.get("schema") != COMPLETE_SCHEMA or manifest.get("schema") != MANIFEST_SCHEMA:
        raise HandoverError("Unsupported handover manifest/complete schema.")
    if not isinstance(manifest.get("transfer_id"), str) or not manifest["transfer_id"]:
        raise HandoverError("Manifest transfer_id is missing.")
    if complete.get("transfer_id") != manifest["transfer_id"]:
        raise HandoverError("MANIFEST.json and COMPLETE.json identify different transfers.")
    if complete.get("manifest_size") != len(manifest_bytes):
        raise HandoverError("MANIFEST.json size differs from COMPLETE.json.")
    if complete.get("manifest_sha256") != hashlib.sha256(manifest_bytes).hexdigest():
        raise HandoverError("MANIFEST.json hash differs from COMPLETE.json.")
    source = manifest.get("source")
    git_state = source.get("git") if isinstance(source, dict) else None
    if not isinstance(git_state, dict) or not isinstance(git_state.get("commit"), str):
        raise HandoverError("Manifest Git commit is missing.")
    if not COMMIT_RE.fullmatch(git_state["commit"]) or git_state.get("clean") is not True:
        raise HandoverError("Manifest does not record a valid clean Git commit.")
    if git_state.get("status_porcelain") != "":
        raise HandoverError("Manifest records an unclean Git status.")
    include_inputs = manifest.get("include_inputs")
    if type(include_inputs) is not bool:
        raise HandoverError("Manifest include_inputs must be a boolean.")
    scopes = list(PROJECT_SCOPES) + ([INPUT_SCOPE] if include_inputs else [])
    if manifest.get("project_scopes") != scopes or manifest.get("metadata_scopes") != list(METADATA_SCOPES):
        raise HandoverError("Manifest transfer scopes do not match this tool's fixed allow-list.")
    if manifest.get("metadata_restore_policy") != "provenance_only_never_restore":
        raise HandoverError("Unsafe metadata restore policy in manifest.")
    files = manifest.get("files")
    if not isinstance(files, list):
        raise HandoverError("Manifest files must be an array.")
    seen_logical: set[str] = set()
    seen_bundle: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise HandoverError("Malformed file entry in manifest.")
        relative = entry.get("relative_path")
        bundle_relative = entry.get("bundle_path")
        relative_parts(relative)
        relative_parts(bundle_relative)
        category = entry.get("category")
        if category == "project_data":
            valid_scope = any(relative.startswith(scope + "/") for scope in scopes)
            expected_path = "payload/" + relative
        elif category == "machine_metadata":
            valid_scope = metadata_file_allowed(relative)
            expected_path = "metadata/" + relative
        else:
            raise HandoverError(f"Unknown manifest file category: {category}")
        if not valid_scope or bundle_relative != expected_path:
            raise HandoverError(f"File is outside the allowed transfer scopes: {relative}")
        if excluded(relative, metadata=category == "machine_metadata"):
            raise HandoverError(f"Manifest contains an excluded file: {relative}")
        if relative.casefold() in seen_logical or bundle_relative.casefold() in seen_bundle:
            raise HandoverError(f"Duplicate or case-colliding manifest file: {relative}")
        seen_logical.add(relative.casefold())
        seen_bundle.add(bundle_relative.casefold())
        if type(entry.get("size")) is not int or entry["size"] < 0:
            raise HandoverError(f"Invalid file size: {relative}")
        if not isinstance(entry.get("sha256"), str) or not SHA256_RE.fullmatch(entry["sha256"]):
            raise HandoverError(f"Invalid file checksum: {relative}")
    for entry in files:
        parents = PurePosixPath(entry["relative_path"]).parents
        if any(parent.as_posix().casefold() in seen_logical for parent in parents):
            raise HandoverError(f"Manifest file/directory path collision: {entry['relative_path']}")
    expected_counts = {
        "file_count": len(files),
        "project_file_count": sum(item["category"] == "project_data" for item in files),
        "metadata_file_count": sum(item["category"] == "machine_metadata" for item in files),
        "total_bytes": sum(item["size"] for item in files),
    }
    for name, expected_value in expected_counts.items():
        if type(complete.get(name)) is not int or complete[name] != expected_value:
            raise HandoverError(f"COMPLETE.json count mismatch: {name}")
    return manifest, complete, manifest_bytes


def assert_bundle_inventory(bundle: Path, entries: list[dict]) -> None:
    expected = {entry["bundle_path"] for entry in entries} | {"MANIFEST.json", "COMPLETE.json"}
    actual: set[str] = set()
    for directory, directories, names in os.walk(bundle, followlinks=False, onerror=walk_error):
        directory_path = Path(directory)
        assert_no_reparse(directory_path)
        for name in directories:
            assert_no_reparse(directory_path / name)
        for name in names:
            path = directory_path / name
            assert_no_reparse(path)
            file_stamp(path)
            actual.add(path.relative_to(bundle).as_posix())
    missing = expected - actual
    extra = actual - expected
    if missing or extra:
        raise HandoverError(
            "Bundle inventory mismatch. "
            f"Missing={sorted(missing)[:5]}, unexpected={sorted(extra)[:5]}."
        )


def verify_bundle(bundle_value: str | Path) -> tuple[Path, dict, bytes]:
    bundle = checked_directory(bundle_value)
    manifest, _, manifest_bytes = validate_manifest(bundle)
    entries = manifest["files"]
    assert_bundle_inventory(bundle, entries)
    log(f"[verify] {len(entries)} files: {bundle}")
    for number, entry in enumerate(entries, 1):
        path = bundle.joinpath(*relative_parts(entry["bundle_path"]))
        digest, _ = stable_hash(path, expected_size=entry["size"])
        if digest != entry["sha256"]:
            raise HandoverError(f"SHA256 verification failed: {entry['bundle_path']}")
        progress("verify", number, len(entries))
    # Re-read controls and inventory after the long hash pass.
    _, _, after_manifest = validate_manifest(bundle)
    if after_manifest != manifest_bytes:
        raise HandoverError("Bundle manifest changed during verification.")
    assert_bundle_inventory(bundle, entries)
    log(f"[verify] PASS; source code commit: {manifest['source']['git']['commit']}")
    return bundle, manifest, manifest_bytes


def import_bundle(root: Path, bundle_value: str) -> None:
    root = checked_directory(root)
    assert_idle(root)
    bundle_candidate = checked_directory(bundle_value)
    assert_separate(root, bundle_candidate)
    bundle, manifest, manifest_bytes = verify_bundle(bundle_candidate)
    git_state = clean_git_state(root)
    wanted_commit = manifest["source"]["git"]["commit"]
    if git_state["commit"] != wanted_commit:
        raise HandoverError(
            f"Code commit mismatch. Receiving HEAD={git_state['commit']}; "
            f"bundle requires {wanted_commit}. Check out the required code commit "
            "using Git before importing. This tool will not change Git history."
        )
    assert_idle(root)
    records = [entry for entry in manifest["files"] if entry["category"] == "project_data"]
    to_copy = []
    identical = []
    conflicts = []
    target_stamps: dict[str, tuple[int, int, int, int]] = {}
    for entry in records:
        relative = entry["relative_path"]
        target = root.joinpath(*relative_parts(relative))
        try:
            assert_no_reparse(target, allow_missing=True)
            if os.path.lexists(target):
                digest, size = stable_hash(target)
                if digest == entry["sha256"] and size == entry["size"]:
                    identical.append(entry)
                    target_stamps[relative] = file_stamp(target)
                else:
                    conflicts.append(relative)
            else:
                to_copy.append(entry)
        except (HandoverError, OSError) as exc:
            conflicts.append(f"{relative}: {exc}")
    if conflicts:
        raise HandoverError(
            f"Import stopped before copying: {len(conflicts)} conflicting existing path(s). "
            "Existing files are never overwritten or deleted.\n" + "\n".join(conflicts[:20])
        )
    log(f"[import] {len(to_copy)} missing files to copy; {len(identical)} identical files to keep.")
    assert_idle(root)
    if clean_git_state(root) != git_state:
        raise HandoverError("Receiving Git state changed during import preflight.")
    _, _, current_manifest = validate_manifest(bundle)
    if current_manifest != manifest_bytes:
        raise HandoverError("Bundle manifest changed after verification.")
    copied = 0
    try:
        for number, entry in enumerate(to_copy, 1):
            assert_idle(root)
            relative = entry["relative_path"]
            source = bundle.joinpath(*relative_parts(entry["bundle_path"]))
            target = root.joinpath(*relative_parts(relative))
            copy_new_file(source, target, expected=entry)
            target_stamps[relative] = file_stamp(target)
            copied += 1
            progress("import", number, len(to_copy))
        assert_idle(root)
        if clean_git_state(root) != git_state:
            raise HandoverError("Receiving Git identity changed during import.")
        for entry in records:
            relative = entry["relative_path"]
            target = root.joinpath(*relative_parts(relative))
            assert_no_reparse(target)
            if file_stamp(target) != target_stamps[relative]:
                raise HandoverError(f"A receiving file changed during import: {relative}")
        _, _, final_manifest = validate_manifest(bundle)
        if final_manifest != manifest_bytes:
            raise HandoverError("Bundle manifest changed during import.")
    except BaseException:
        log(
            f"[import] INCOMPLETE after {copied} new file(s). Verified completed copies remain. "
            "After resolving the cause, rerun import; identical files will be skipped."
        )
        raise
    metadata_count = sum(entry["category"] == "machine_metadata" for entry in manifest["files"])
    log(f"[import] COMPLETE: copied={copied}, identical/skipped={len(identical)}")
    log(f"[import] {metadata_count} machine metadata file(s) remain in the bundle; none were restored.")
    if not manifest["include_inputs"]:
        log("[import] Inputs were not included. Confirm the receiving PC's dataset hashes before running experiments.")
    log("[import] No training was started or resumed. Run the normal environment/data preflight next.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"jeet_handover {VERSION}")
    parser.add_argument("--root", required=True, help="Git project root, e.g. D:\\jeet")
    subparsers = parser.add_subparsers(dest="action", required=True)
    exporter = subparsers.add_parser("export", help="Create a verified-manifest ordinary-folder handover bundle")
    exporter.add_argument("--destination", required=True, help="Existing or new transfer parent outside the project root")
    exporter.add_argument("--include-inputs", action="store_true", help="Also copy vea/inputs (first PC transfer)")
    verifier = subparsers.add_parser("verify", help="Check bundle controls, file sizes and SHA256 values")
    verifier.add_argument("--bundle", required=True)
    importer = subparsers.add_parser("import", help="Verify and restore missing project files without overwriting")
    importer.add_argument("--bundle", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        root = absolute_path(args.root)
        if args.action == "export":
            export_bundle(root, args.destination, args.include_inputs)
        elif args.action == "verify":
            verify_bundle(args.bundle)
        else:
            import_bundle(root, args.bundle)
        return 0
    except KeyboardInterrupt:
        print("[ERROR] Interrupted. An incomplete export is not importable. Rerun import to keep verified completed copies.", file=sys.stderr)
        return 130
    except (HandoverError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
