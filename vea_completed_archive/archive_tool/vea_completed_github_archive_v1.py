"""Archive completed VEA sources/results through an independent Git clone.

Python 3.10+, standard library. The experiment workspace is read-only. The
existing JEET source-only helper, S600 runner and GPU are never invoked.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import traceback
import uuid
import zipfile

sys.dont_write_bytecode = True
VERSION = "1.0.0"
REMOTE = "https://github.com/cute0prog/jeet.git"
SNAPSHOT_RELATIVE = "vea_completed_archive"
PER_FILE = 32 * 1024 * 1024
TOTAL_BYTES = 128 * 1024 * 1024
POINTER_NAME = "SELECTED_ARCHIVE.json"
PACKAGE = Path(__file__).resolve().parent
REDIRECT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")


class ArchiveError(RuntimeError):
    pass


def must(ok, message):
    if not ok:
        raise ArchiveError(message)


def utc():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp." + uuid.uuid4().hex)
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def redact(text):
    return re.sub(r"(https?://)[^\s/@]+(?::[^\s/@]*)?@", r"\1[credentials]@", text)


def ordinary(path):
    path = Path(os.path.abspath(path))
    for entry in (path, *path.parents):
        if entry.exists() or entry.is_symlink():
            info = entry.lstat()
            must(not stat.S_ISLNK(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400),
                 "Linked/reparse paths are not supported: " + str(entry))
    return path


def child(root, relative):
    must(isinstance(relative, str) and relative and "\\" not in relative, "Invalid relative path")
    p = PurePosixPath(relative)
    must(not p.is_absolute() and all(x not in ("", ".", "..") for x in relative.split("/")), "Unsafe relative path: " + relative)
    must(all(ord(c) >= 32 and c not in '<>:"|?*' for c in relative), "Nonportable file name: " + relative)
    return ordinary(Path(root).joinpath(*p.parts))


def validate_locations(root, output):
    must(Path(root).is_absolute() and Path(output).is_absolute(), "Use absolute paths")
    root, output = ordinary(root), ordinary(output)
    must(root.is_dir() and ordinary(root / ".git").is_dir(), "Use the existing normal VEA repository root")
    must(output.parent != output and not output.is_relative_to(root) and not root.is_relative_to(output),
         "Archive output must be outside, and not an ancestor of, the active workspace")
    return root, output


def git_env():
    env = os.environ.copy()
    for key in list(env):
        if key in REDIRECT_ENV or key == "GIT_CONFIG_COUNT" or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            env.pop(key, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def git(root, args, *, check=True, timeout=300):
    command = ["git"] + (["-C", str(root)] if root else []) + list(args)
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=git_env(), shell=False, timeout=timeout)
    except FileNotFoundError as exc:
        raise ArchiveError("Git was not found. Reopen PowerShell after installing Git for Windows.") from exc
    if check and result.returncode:
        detail = redact((result.stderr or result.stdout).decode("utf-8", "replace"))
        raise ArchiveError("Git failed (exit %s): %s\n%s" % (result.returncode, " ".join(args[:3]), detail))
    return result


def git_text(root, args, **kwargs):
    return git(root, args, **kwargs).stdout.decode("utf-8", "surrogateescape").strip()


def source_guard(root):
    must(ordinary(root / ".git").is_dir(), "Source must be a normal repository with its own Git metadata")
    must(Path(git_text(root, ["rev-parse", "--show-toplevel"])).resolve() == root.resolve(), "Git root differs")
    actual = git_text(root, ["remote", "get-url", "origin"]).rstrip("/")
    must(actual in (REMOTE, REMOTE.removesuffix(".git"), "git@github.com:cute0prog/jeet.git"), "Unexpected VEA origin")
    files = {}
    for name in ("HEAD", "index", "config"):
        path = ordinary(root / ".git" / name)
        files[name] = digest(path) if path.is_file() else None
    return {"head": git_text(root, ["rev-parse", "HEAD"]),
            "branch": git_text(root, ["symbolic-ref", "--quiet", "--short", "HEAD"]),
            "origin": actual, "git_metadata_sha256": files}


def source_identity(root, args):
    result = {}
    for label, supplied in (("name", args.user_name), ("email", args.user_email)):
        value = supplied or git_text(root, ["config", "--get", "user." + label], check=False)
        must(value and not any(c in value for c in "\r\n\0"),
             "Git author %s is missing. Re-run Prepare with -UserName and -UserEmail; no source config is changed." % label)
        result[label] = value
    return result


def verify_package(package):
    manifest = read_json(package / "FILE_MANIFEST.json")
    seen = set()
    for record in manifest["files"]:
        name = record["path"]
        must(name.casefold() not in seen, "Duplicate package file")
        seen.add(name.casefold())
        path = child(package, name)
        must(path.is_file() and path.stat().st_size == record["size"] and digest(path) == record["sha256"],
             "Package file changed or is missing: " + name)
    for name in ("vea_completed_github_archive_v1.py", "vea_completed_snapshot_v1.py",
                 "RUN_VEA_COMPLETED_GITHUB_ARCHIVE_V1.ps1", "references/COMPLETED_SCOPE.json",
                 "references/S300_SELECTED_FILES.json", "references/POPULATION_SELECTED_FILES.json"):
        must(name.casefold() in seen, "Required package file not sealed: " + name)
    return digest(package / "FILE_MANIFEST.json")


class Copier:
    """Stable read, exact copy, explicit inventory; never traverses source trees."""
    def __init__(self, destination):
        self.destination = Path(destination)
        self.files = []
        self.seen = set()
        self.bytes = 0

    def __call__(self, source, relative, category, expected=None, provenance=None):
        source = ordinary(source)
        target = child(self.destination, relative)
        must(relative.casefold() not in self.seen and not target.exists(), "Duplicate snapshot target: " + relative)
        must(source.is_file(), "Required source file missing: " + str(source))
        before = source.stat()
        must(before.st_size <= PER_FILE, "Selected file exceeds archive's 32 MiB limit: " + str(source))
        must(self.bytes + before.st_size <= TOTAL_BYTES, "Selected archive exceeds 128 MiB; nothing was uploaded")
        target.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        with source.open("rb") as inp, target.open("xb") as out:
            for block in iter(lambda: inp.read(1024 * 1024), b""):
                h.update(block)
                out.write(block)
        after = source.stat()
        copied = h.hexdigest()
        must((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
             and digest(source) == copied and digest(target) == copied,
             "Source changed while capturing it; snapshot was not published: " + str(source))
        if expected:
            must(("size" not in expected or before.st_size == expected["size"])
                 and ("sha256" not in expected or copied == expected["sha256"]),
                 "Completed evidence/source differs from its frozen reference: " + str(source))
        record = {"path": relative, "size": before.st_size, "sha256": copied, "category": category}
        if provenance is not None:
            record["provenance"] = provenance
        self.files.append(record)
        self.seen.add(relative.casefold())
        self.bytes += before.st_size
        if len(self.files) % 500 == 0:
            print("[snapshot] %d files; %.1f MiB" % (len(self.files), self.bytes / (1024 * 1024)), flush=True)
        return record

    def generated(self, relative, content, category):
        target = child(self.destination, relative)
        must(relative.casefold() not in self.seen and not target.exists(), "Duplicate generated file")
        content = content.encode("utf-8") if isinstance(content, str) else content
        must(len(content) <= PER_FILE and self.bytes + len(content) <= TOTAL_BYTES, "Archive size limit exceeded")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        record = {"path": relative, "size": len(content), "sha256": hashlib.sha256(content).hexdigest(), "category": category}
        self.files.append(record)
        self.seen.add(relative.casefold())
        self.bytes += len(content)
        return record


def verify_blob_records(repo, tree, snapshot_relative, records):
    """Batch hashing of Git blob bytes, not only working-tree files."""
    raw = git(repo, ["ls-tree", "-r", "-z", tree, "--", snapshot_relative]).stdout
    entries = {}
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        info, name = entry.split(b"\t", 1)
        mode, kind, oid = info.decode().split()
        must(kind == "blob" and mode == "100644", "Unexpected executable/link/submodule in archive")
        entries[name.decode("utf-8")] = oid
    expected = {snapshot_relative + "/" + r["path"]: r for r in records}
    must(set(entries) == set(expected), "Git tree paths differ from the complete archive manifest")
    process = subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=git_env(), shell=False)
    try:
        for name, record in expected.items():
            process.stdin.write((entries[name] + "\n").encode("ascii"))
            process.stdin.flush()
            header = process.stdout.readline().decode("ascii").strip().split()
            must(len(header) == 3 and header[1] == "blob" and int(header[2]) == record["size"], "Git blob size/type differs: " + name)
            remaining, h = record["size"], hashlib.sha256()
            while remaining:
                block = process.stdout.read(min(remaining, 1024 * 1024))
                must(bool(block), "Unexpected end of Git object stream")
                remaining -= len(block)
                h.update(block)
            must(process.stdout.read(1) == b"\n" and h.hexdigest() == record["sha256"], "Git blob bytes differ: " + name)
        process.stdin.close()
        error = process.stderr.read()
        must(process.wait(timeout=30) == 0, "Git object validation failed: " + redact(error.decode("utf-8", "replace")))
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def remote_heads(repo, branch):
    output = git_text(repo, ["ls-remote", "--refs", "origin", "refs/heads/main", "refs/heads/" + branch], timeout=120)
    found = {}
    for line in output.splitlines():
        oid, name = line.split("\t")
        if name in ("refs/heads/main", "refs/heads/" + branch):
            found[name] = oid
    must("refs/heads/main" in found, "Remote main was not found")
    return found


def write_receipt(folder, receipt, **updates):
    receipt.update(updates, updated_utc=utc())
    write_json(folder / "ARCHIVE_RECEIPT.json", receipt)


def select_archive(args, output):
    if args.archive_dir:
        folder = ordinary(args.archive_dir)
    else:
        pointer = read_json(output / POINTER_NAME)
        must(pointer.get("schema") == "JEET_VEA_COMPLETED_ARCHIVE_POINTER_V1", "Invalid explicit archive pointer")
        folder = child(output, pointer["archive_directory_name"])
    must(folder.is_dir() and folder.parent == output and folder.name.startswith("A_"), "Use an exact archive directory under OutputRoot")
    receipt = read_json(folder / "ARCHIVE_RECEIPT.json")
    must(receipt.get("schema") == "JEET_VEA_COMPLETED_GITHUB_ARCHIVE_V1" and receipt["archive_id"] == folder.name,
         "Not an archive produced by this tool")
    must(receipt["remote"] == REMOTE and receipt["snapshot_relative"] == SNAPSHOT_RELATIVE, "Archive target identity differs")
    must(re.fullmatch(r"vea-completed-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}", receipt["branch"]) is not None,
         "Archive branch must be this tool's dedicated completed-results branch")
    return folder, receipt


def verify_prepared(folder, receipt):
    repo = ordinary(folder / "repo")
    must(ordinary(repo / ".git").is_dir() and not (repo / ".git/objects/info/alternates").exists(), "Archive must have an independent Git object database")
    must(git_text(repo, ["remote", "get-url", "origin"]) == REMOTE, "Archive origin changed")
    must(git_text(repo, ["config", "--get", "remote.origin.pushurl"], check=False) == "", "Unexpected alternate push URL")
    must(git_text(repo, ["symbolic-ref", "--short", "HEAD"]) == receipt["branch"], "Prepared branch changed")
    must(git_text(repo, ["rev-parse", "HEAD"]) == receipt["commit"], "Prepared commit changed")
    must(not git_text(repo, ["status", "--porcelain", "--untracked-files=all"]), "Prepared archive clone has local changes")
    parents = git_text(repo, ["rev-list", "--parents", "-n", "1", receipt["commit"]]).split()
    must(parents == [receipt["commit"], receipt["base_commit"]], "Archive must be exactly one new commit on the captured main")
    snapshot = repo / SNAPSHOT_RELATIVE
    manifest_path = snapshot / "ARCHIVE_MANIFEST.json"
    must(digest(manifest_path) == receipt["manifest_sha256"], "Archive manifest differs from preparation")
    manifest = read_json(manifest_path)
    records = manifest["files"] + [{"path": "ARCHIVE_MANIFEST.json", "size": manifest_path.stat().st_size,
                                   "sha256": digest(manifest_path)}]
    for r in records:
        path = child(snapshot, r["path"])
        must(path.is_file() and path.stat().st_size == r["size"] and digest(path) == r["sha256"], "Prepared snapshot file changed: " + r["path"])
    changed = set(git(repo, ["diff-tree", "--no-commit-id", "--name-only", "-r", "-z", receipt["commit"]]).stdout.decode().strip("\0").split("\0"))
    must(changed == {SNAPSHOT_RELATIVE + "/" + r["path"] for r in records}, "Commit contains changes outside the reviewed snapshot")
    verify_blob_records(repo, receipt["commit"], SNAPSHOT_RELATIVE, records)
    return repo, snapshot, manifest


def collect_return(folder, receipt):
    """Small receipt for this chat; it does not repeat the ~90 MB results."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]
    path = folder / ("GITHUB_ARCHIVE_RETURN_" + stamp + ".zip")
    snapshot = folder / "repo" / SNAPSHOT_RELATIVE
    content = {"ARCHIVE_RECEIPT.json": (folder / "ARCHIVE_RECEIPT.json").read_bytes()}
    for name in ("README.md", "CAPTURE_REPORT.json", "ARCHIVE_MANIFEST.json"):
        p = snapshot / name
        if p.is_file():
            content[name] = p.read_bytes()
    log = os.environ.get("VEA_ARCHIVE_CONSOLE_LOG")
    if log:
        p = ordinary(log)
        if p.is_file() and p.parent == folder.parent / "console" and p.stat().st_size <= 4 * 1024 * 1024:
            content["console_snapshot.txt"] = p.read_bytes()
    entries = [{"path": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in content.items()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in content.items():
            archive.writestr(name, value)
        archive.writestr("RETURN_MANIFEST.json", json.dumps({"files": entries, "full_results_included": False,
                          "console_footer_after_snapshot_may_be_absent": True}, indent=2))
    with zipfile.ZipFile(path) as archive:
        must(archive.testzip() is None, "Return archive CRC failed")
    path.with_suffix(".zip.sha256").write_text(digest(path) + "  " + path.name + "\n", encoding="utf-8")
    print("UPLOAD THIS SMALL ZIP: " + str(path), flush=True)
    return path


def prepare(args, root, output):
    package_sha = verify_package(PACKAGE)
    scope = read_json(PACKAGE / "references/COMPLETED_SCOPE.json")
    before = source_guard(root)
    identity = source_identity(root, args)
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:12]
    folder = output / ("A_" + suffix)
    folder.mkdir(parents=True, exist_ok=False)
    branch = "vea-completed-" + suffix.replace("_", "-")
    receipt = {"schema": "JEET_VEA_COMPLETED_GITHUB_ARCHIVE_V1", "tool_version": VERSION,
               "archive_id": folder.name, "created_utc": utc(), "source_root": str(root),
               "remote": REMOTE, "branch": branch, "snapshot_relative": SNAPSHOT_RELATIVE,
               "package_manifest_sha256": package_sha, "source_git_before": before,
               "status": "PREPARING", "remote_upload_attempted": False}
    write_receipt(folder, receipt)
    write_json(output / POINTER_NAME, {"schema": "JEET_VEA_COMPLETED_ARCHIVE_POINTER_V1", "archive_directory_name": folder.name})
    try:
        # Snapshot first: no auth or network work until the selected results pass.
        staging = folder / "snapshot"
        staging.mkdir()
        copier = Copier(staging)
        from vea_completed_snapshot_v1 import collect_completed
        report = collect_completed(root, staging, PACKAGE, scope, copier)
        for r in scope["bundled_review"]:
            relative = r["group"] + "/" + r["path"]
            copier(child(PACKAGE / "bundled_review", relative), "review/" + relative, "completed_review",
                   expected=r, provenance={"kind": "BUNDLED_PREVIOUSLY_REVIEWED_S300", "original_name": r["path"]})
        for name in ("vea_completed_github_archive_v1.py", "vea_completed_snapshot_v1.py", "RUN_VEA_COMPLETED_GITHUB_ARCHIVE_V1.ps1",
                     "references/COMPLETED_SCOPE.json", "references/S300_SELECTED_FILES.json", "references/POPULATION_SELECTED_FILES.json"):
            copier(child(PACKAGE, name), "archive_tool/" + name, "archive_tool", provenance={"kind": "THIS_ARCHIVE_TOOL"})
        copier.generated(".gitattributes", "# Preserve original hashes across Windows/Linux checkout.\n** -text -filter -ident -working-tree-encoding\n", "archive_byte_preservation")
        after = source_guard(root)
        must(before == after, "Source Git state changed during snapshot; no remote upload was attempted")
        report.update(source_git_unchanged=True, active_workspace_written=False, s600_results_included=False,
                      weights_and_prediction_tensors_included=False, source_git=before,
                      total_captured_files_before_reports=len(copier.files), total_captured_bytes_before_reports=copier.bytes)
        copier.generated("CAPTURE_REPORT.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n", "capture_report")
        copier.generated("README.md", archive_readme(report, branch), "archive_navigation")
        manifest = {"schema": "JEET_VEA_COMPLETED_SNAPSHOT_V1", "archive_id": folder.name, "created_utc": utc(),
                    "s300_signature": scope["s300"]["experiment_signature"],
                    "population_signature": scope["population"]["scientific_signature"],
                    "per_file_limit_bytes": PER_FILE, "total_limit_bytes": TOTAL_BYTES,
                    "files": sorted(copier.files, key=lambda r: r["path"]),
                    "omission_scope": {
                        "details_file": "CAPTURE_REPORT.json",
                        "s300_omitted_artifact_declarations": len(report.get("s300", {}).get("omitted_artifacts", [])),
                        "population_omitted_arrays": report.get("population", {}).get("omitted_arrays", []),
                        "other_not_scanned": ["current S600 runs and plan", "raw inputs", "EWELD", "virtual environments"]},
                    "full_training_resume_backup": False, "includes_current_s600_experiment": False}
        write_json(staging / "ARCHIVE_MANIFEST.json", manifest)
        mf = staging / "ARCHIVE_MANIFEST.json"
        records = manifest["files"] + [{"path": "ARCHIVE_MANIFEST.json", "size": mf.stat().st_size, "sha256": digest(mf)}]
        must(sum(x["size"] for x in records) <= TOTAL_BYTES and max(x["size"] for x in records) <= PER_FILE, "Final archive size limit exceeded")
        write_receipt(folder, receipt, status="SNAPSHOT_READY", file_count=len(records), total_bytes=sum(r["size"] for r in records),
                      manifest_sha256=digest(mf), source_git_after=after)
        print("[archive] Completed results captured: %d files, %.2f MiB" % (len(records), receipt["total_bytes"] / 1048576), flush=True)
        repo = folder / "repo"
        template = folder / "empty_git_template"
        template.mkdir()
        print("[git] Creating an independent clone of origin/main; active workspace is read-only.", flush=True)
        git(None, ["clone", "--no-checkout", "--single-branch", "--branch", "main", "--no-tags", "--no-hardlinks",
                   "--template=" + str(template), REMOTE, str(repo)], timeout=900)
        for key, value in {"user.name": identity["name"], "user.email": identity["email"], "core.autocrlf": "false",
                           "core.hooksPath": str(template), "commit.gpgSign": "false", "pack.threads": "1"}.items():
            git(repo, ["config", "--local", key, value])
        base_commit = git_text(repo, ["rev-parse", "origin/main"])
        git(repo, ["checkout", "-b", branch, base_commit])
        target = repo / SNAPSHOT_RELATIVE
        must(not target.exists(), "Remote main already contains this archive path; no existing content will be overwritten")
        staging.rename(target)
        git(repo, ["add", "-f", "--", SNAPSHOT_RELATIVE], timeout=300)
        staged = git(repo, ["diff", "--cached", "--name-status", "-z"]).stdout.decode("utf-8").strip("\0").split("\0")
        must(len(staged) % 2 == 0 and all(staged[i] == "A" for i in range(0, len(staged), 2)), "Only new archive files may be committed")
        must(set(staged[1::2]) == {SNAPSHOT_RELATIVE + "/" + r["path"] for r in records}, "Unexpected staged path")
        index_tree = git_text(repo, ["write-tree"])
        verify_blob_records(repo, index_tree, SNAPSHOT_RELATIVE, records)
        body = folder / "COMMIT_MESSAGE.txt"
        body.write_text("Archive completed VEA S300 experiments and preparation evidence\n\n"
                        "Preserve executed sources, all DEV/RESERVED metrics and completed Population metadata.\n"
                        "Current S600 execution and source workspace remain unchanged.\n", encoding="utf-8")
        git(repo, ["commit", "--file", str(body)], timeout=300)
        commit = git_text(repo, ["rev-parse", "HEAD"])
        must(source_guard(root) == before, "Source Git state changed; prepared archive remains local")
        write_receipt(folder, receipt, status="READY_TO_PUSH", base_commit=base_commit, commit=commit,
                      github_branch_url="https://github.com/cute0prog/jeet/tree/" + branch,
                      github_archive_url="https://github.com/cute0prog/jeet/tree/" + branch + "/" + SNAPSHOT_RELATIVE)
        verify_prepared(folder, receipt)
        print("PREPARE PASS: " + str(folder), flush=True)
        print("New branch: " + branch, flush=True)
        print("Local commit: " + commit + "; no remote write performed.", flush=True)
        collect_return(folder, receipt)
        return 0
    except BaseException as exc:
        write_receipt(folder, receipt, status="PREPARE_FAILED", error=redact(str(exc)))
        print("Preserved archive attempt: " + str(folder), flush=True)
        raise


def archive_readme(report, branch):
    return """# 완료된 VEA 실험 보관

이 브랜치는 완료된 데이터 감사·Population/클러스터링·S300 본실험의 고정 사본입니다.
현재 진행 중인 S600 예측 실험은 포함하지 않습니다. 기존 main과 로컬 학습 폴더를 변경하지 않고 독립 clone에서 생성했습니다.

| 폴더 | 내용 |
|---|---|
| `source/` | 완료 실험의 코드·설정·실행기·환경 파일. 실행 해시 검증과 현재 사본을 manifest에서 구분 |
| `results/s300/` | S300 동결 계약, DEV·RESERVED 상세 지표 8개 전체, 완료 receipt·전이/학습 metadata |
| `results/population/` | 전체 적격성·3개 군집법 결과·층화표본·품질·완료 증거 |
| `results/data_audit/` | 정확한 완료 감사 결과. 로컬 원 폴더가 없으면 CAPTURE_REPORT에 누락 명시 |
| `review/` | 이미 검토한 S300 표·그림·수치 검토자료 |
| `repository_metadata/` | 원 Git 규칙의 byte 사본. 규칙이 활성화되지 않도록 별도 이름으로 보관 |
| `archive_tool/` | 이 보관을 수행한 도구와 선별 기준 |

`CAPTURE_REPORT.json`은 완료 상태·누락·검증 범위를, `ARCHIVE_MANIFEST.json`은 모든 보관 파일의 크기·SHA256을 기록합니다.
별도 `.gitattributes`로 줄바꿈 변환을 막아 원본 JSON/CSV/GZ의 해시를 유지합니다.

S300은 300개 대상, 8모델, 3seed, 384 상태(360 실제 fit +24 구조적 Global 대체)입니다.
단위는 kW입니다. Population의 기존 S600_IDS.csv는 이전에 확정된 nested 표본 준비자료이며 새 S600 예측 결과가 아닙니다.
기술 smoke/scout나 실패 시도만으로 실험 성능을 주장하지 않습니다.

이 보관은 원자료·전체 Population 배열·가중치·예측 tensor·가상환경을 포함하지 않습니다.
학습 중단 지점 복원용 전체 백업이나 소프트웨어의 정리된 공개 릴리스로 간주하지 마십시오.
이 archive clone에서 기존 JEET Save/Pull을 실행하거나 main으로 병합하지 않고, 보관 자료를 읽는 용도로 사용합니다.

Data source: https://zenodo.org/records/13734730
VEA 원 데이터의 라이선스는 감사 자료의 documentation 또는 원 배포 페이지를 따릅니다.
"""


def push(args, root, output):
    folder, receipt = select_archive(args, output)
    must(receipt.get("status") in ("READY_TO_PUSH", "PUSHING", "PUSH_UNCONFIRMED", "REMOTE_VERIFIED", "PUSH_NOT_APPLIED"),
         "This attempt has no fully prepared commit. Use the preserved error report; do not push partial snapshots.")
    repo, snapshot, manifest = verify_prepared(folder, receipt)
    source_before = source_guard(root)
    must(source_before["origin"] in (REMOTE, REMOTE.removesuffix(".git"), "git@github.com:cute0prog/jeet.git"), "Source repository changed")
    ref = "refs/heads/" + receipt["branch"]
    observed = remote_heads(repo, receipt["branch"])
    existing = observed.get(ref)
    must(existing is None or existing == receipt["commit"], "Archive branch already points elsewhere; existing remote content was not changed")
    if existing == receipt["commit"]:
        write_receipt(folder, receipt, status="REMOTE_VERIFIED", remote_commit=existing, already_uploaded=True,
                      remote_verified_utc=utc(), source_git_unchanged_during_push=source_guard(root) == source_before)
        print("PUSH VERIFIED: exact prepared commit already exists; no new push was needed.", flush=True)
    else:
        write_receipt(folder, receipt, status="PUSHING", remote_upload_attempted=True,
                      remote_main_before_push=observed["refs/heads/main"], intended_ref=ref, intended_commit=receipt["commit"])
        print("[push] Creating one completed-results branch. main is not a push target.", flush=True)
        result = None
        error = None
        try:
            # Empty expected value is compare-and-swap on absence. Existing refs
            # cannot be overwritten, even if one appears after ls-remote.
            result = git(repo, ["push", "--porcelain", "--no-follow-tags", "--recurse-submodules=no",
                               "--force-with-lease=" + ref + ":", "origin", receipt["commit"] + ":" + ref],
                         check=False, timeout=1800)
            if result.returncode:
                error = redact((result.stderr or result.stdout).decode("utf-8", "replace"))
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            error = type(exc).__name__ + ": push outcome requires remote verification"
        # Never infer success or failure solely from a transport exit code.
        try:
            after = remote_heads(repo, receipt["branch"])
        except BaseException as exc:
            write_receipt(folder, receipt, status="PUSH_UNCONFIRMED", transport_error=error,
                          remote_verification_error=redact(str(exc)))
            collect_return(folder, receipt)
            raise ArchiveError("Push outcome is unknown. Keep this exact archive and use Status; do not create another snapshot.") from exc
        if after.get(ref) == receipt["commit"]:
            write_receipt(folder, receipt, status="REMOTE_VERIFIED", remote_commit=after[ref], remote_verified_utc=utc(),
                          transport_error=error, remote_main_after_push=after.get("refs/heads/main"),
                          remote_main_observed_unchanged=after.get("refs/heads/main") == observed["refs/heads/main"],
                          source_git_unchanged_during_push=source_guard(root) == source_before)
            print("PUSH VERIFIED: " + receipt["commit"], flush=True)
        else:
            write_receipt(folder, receipt, status="PUSH_NOT_APPLIED" if ref not in after else "REMOTE_BRANCH_COLLISION",
                          remote_commit=after.get(ref), transport_error=error)
            collect_return(folder, receipt)
            raise ArchiveError("Prepared commit is not present on the archive branch. " + (error or "Preserve this receipt."))
    print("GitHub archive: " + receipt["github_archive_url"], flush=True)
    print("Receipt: " + str(folder / "ARCHIVE_RECEIPT.json"), flush=True)
    collect_return(folder, receipt)
    return 0


def status(args, root, output):
    folder, receipt = select_archive(args, output)
    if receipt.get("commit"):
        repo, _, _ = verify_prepared(folder, receipt)
        try:
            refs = remote_heads(repo, receipt["branch"])
        except Exception as exc:
            print("REMOTE STATUS UNAVAILABLE: " + redact(str(exc)), flush=True)
            print(json.dumps(receipt, ensure_ascii=False, indent=2), flush=True)
            return 2
        actual = refs.get("refs/heads/" + receipt["branch"])
        if actual == receipt["commit"]:
            write_receipt(folder, receipt, status="REMOTE_VERIFIED", remote_commit=actual, remote_verified_utc=utc())
        elif actual is None:
            write_receipt(folder, receipt, status="READY_TO_PUSH", remote_commit=None)
        else:
            write_receipt(folder, receipt, status="REMOTE_BRANCH_COLLISION", remote_commit=actual)
    print(json.dumps(receipt, ensure_ascii=False, indent=2), flush=True)
    print("Archive directory: " + str(folder), flush=True)
    if receipt.get("github_archive_url"):
        print("GitHub archive: " + receipt["github_archive_url"], flush=True)
    collect_return(folder, receipt)
    return 0 if receipt["status"] in ("READY_TO_PUSH", "REMOTE_VERIFIED") else 2


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--action", choices=("prepare", "push", "status"), required=True)
    p.add_argument("--root", required=True)
    p.add_argument("--output-root", required=True)
    p.add_argument("--archive-dir")
    p.add_argument("--user-name", default="")
    p.add_argument("--user-email", default="")
    return p


def main():
    args = parser().parse_args()
    try:
        root, output = validate_locations(args.root, args.output_root)
        output.mkdir(parents=True, exist_ok=True)
        print("VEA completed GitHub archive " + VERSION + " | action=" + args.action + " | utc=" + utc(), flush=True)
        return {"prepare": prepare, "push": push, "status": status}[args.action](args, root, output)
    except KeyboardInterrupt:
        print("Interrupted. Preserve the exact external archive directory. A started Git push may finish; use Status before retrying.", flush=True)
        return 130
    except Exception as exc:
        print("ERROR: " + type(exc).__name__ + ": " + redact(str(exc)), flush=True)
        traceback.print_exc()
        print("The active experiment workspace was not written. Preserve this external archive/log for review.", flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
