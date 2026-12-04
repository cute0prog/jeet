#!/usr/bin/env python3
"""Small, conservative Git helper for the portable JEET workspace.

Python 3.10+, standard library only. This tool manages source files, never
datasets or experiment outputs. Authentication is delegated to Git/GCM.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


DEFAULT_REMOTE = "https://github.com/cute0prog/jeet.git"
MAX_FILE_BYTES = 5 * 1024 * 1024
BEGIN = "# BEGIN JEET PORTABLE MANAGED BLOCK V1"
END = "# END JEET PORTABLE MANAGED BLOCK V1"
STAGE_ROOT_FILES = ("README_JEET_WORKSPACE.md", ".gitignore", ".gitattributes")
# Existing GitHub initialization files may be retained, but are not auto-staged.
RETAIN_ROOT_FILES = ("README.md", "LICENSE", "LICENSE.md", "LICENSE.txt")
STAGE_DIRS = (
    "tools", "vea/code", "vea/scripts", "vea/configs",
    "vea/environment", "vea/docs/operations",
)
FORBIDDEN_DIRS = {
    "inputs", "input", "data", "datasets", "results", "cache", "exports",
    "checkpoints", "logs", "artifacts", "evidence", "reference_source",
    ".local", ".git", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
}
FORBIDDEN_EXTENSIONS = {
    ".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz",
    ".ckpt", ".pt", ".pth", ".pkl", ".pickle", ".safetensors",
    ".npy", ".npz", ".parquet", ".feather", ".h5", ".hdf5", ".bin", ".onnx",
    ".pyc", ".pyo", ".pem", ".pfx", ".key",
    ".csv", ".xlsx", ".pdf", ".docx", ".log",
}
ACTIVE_MARKER = ".local/vea-active-run.json"


class GitHelpError(RuntimeError):
    pass


def emit(message: str) -> None:
    # Backslash replacement also works in a Windows console with a narrow codepage.
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding), flush=True)


def redact(message: str) -> str:
    return re.sub(r"(https?://)[^\s/@]+(?::[^\s/@]*)?@", r"\1[credentials]@", message)


def git(root: Path | None, args: list[str], *, check: bool = True,
        input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    command = ["git"] + (["-C", str(root)] if root is not None else []) + args
    environment = os.environ.copy()
    # A caller's alternate index/worktree must not redirect this helper's writes.
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        environment.pop(key, None)
    try:
        result = subprocess.run(
            command, input=input_text, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", errors="surrogateescape",
            env=environment, shell=False,
        )
    except FileNotFoundError as exc:
        raise GitHelpError("Git was not found. Install Git for Windows and reopen PowerShell.") from exc
    if check and result.returncode:
        detail = redact((result.stderr or result.stdout).strip())
        raise GitHelpError(
            f"Git failed (exit {result.returncode}): git {' '.join(args[:3])}\n{detail}"
        )
    return result


def is_link_or_reparse(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(str(left.resolve())) == os.path.normcase(str(right.resolve()))


def workspace_root(value: str) -> Path:
    supplied = Path(value).expanduser()
    if not supplied.is_absolute():
        raise GitHelpError("--root must be an absolute workspace path, for example D:\\jeet.")
    root = Path(os.path.abspath(supplied))
    if root.parent == root:
        raise GitHelpError("A drive/filesystem root is not a workspace. Use a folder such as D:\\jeet.")
    for candidate in [root, *root.parents]:
        if candidate.exists() or candidate.is_symlink():
            if is_link_or_reparse(candidate):
                raise GitHelpError(f"Symlink/reparse-point path is not supported: {candidate}")
    if not root.is_dir():
        raise GitHelpError(f"Workspace folder does not exist: {root}\nInstall the starter files there first.")
    return root


def check_workspace_tree(root: Path) -> None:
    """Inspect managed paths and their ancestors; leave excluded work alone.

    EWELD, inputs, results and virtual environments may have their own layout.
    Excluded content is still rejected by the index/tree audit if tracked here.
    """
    dotgit = root / ".git"
    if (dotgit.exists() or dotgit.is_symlink()) and (not dotgit.is_dir() or is_link_or_reparse(dotgit)):
        raise GitHelpError("The workspace .git must be an ordinary directory; linked worktrees are not supported.")

    ancestors: set[str] = set()
    for relative in STAGE_DIRS:
        parts = relative.split("/")
        ancestors.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    for relative in sorted(ancestors, key=lambda value: (value.count("/"), value)):
        candidate = root.joinpath(*relative.split("/"))
        if not (candidate.exists() or candidate.is_symlink()):
            continue
        if is_link_or_reparse(candidate):
            raise GitHelpError(f"Managed path/ancestor is a symlink or reparse point: {candidate}")
        if not candidate.is_dir():
            raise GitHelpError(f"Managed directory path is already a file: {candidate}")
        nested = candidate / ".git"
        if nested.exists() or nested.is_symlink():
            raise GitHelpError(f"Nested Git repository on a managed path: {candidate}. It was not changed.")

    for relative in (*STAGE_ROOT_FILES, *RETAIN_ROOT_FILES):
        candidate = root / relative
        if candidate.exists() or candidate.is_symlink():
            if is_link_or_reparse(candidate):
                raise GitHelpError(f"Managed root file is a symlink or reparse point: {candidate}")
            if not candidate.is_file():
                raise GitHelpError(f"Managed root file path is not a regular file: {candidate}")

    def walk_error(error: OSError) -> None:
        raise GitHelpError(f"Could not inspect a managed directory: {error}") from error

    for relative in STAGE_DIRS:
        start = root.joinpath(*relative.split("/"))
        if not start.is_dir():
            continue
        for directory, dirs, files in os.walk(start, followlinks=False, onerror=walk_error):
            current = Path(directory)
            if ".git" in dirs or ".git" in files:
                raise GitHelpError(f"Nested Git repository found on a managed path: {current}.")
            for name in list(dirs):
                candidate = current / name
                candidate_relative = candidate.relative_to(root).as_posix()
                # A synthetic ordinary filename lets the same policy decide
                # whether a directory is in scope, without entering it.
                if policy_reason(candidate_relative + "/__jeet_scope__.py"):
                    dirs.remove(name)
                    continue
                if is_link_or_reparse(candidate):
                    raise GitHelpError(f"Managed directory is a symlink or reparse point: {candidate}")
            for name in files:
                candidate = current / name
                if policy_reason(candidate.relative_to(root).as_posix()):
                    continue
                if is_link_or_reparse(candidate):
                    raise GitHelpError(f"Managed file is a symlink or reparse point: {candidate}")


def check_idle(root: Path) -> None:
    marker = root / ACTIVE_MARKER
    if marker.exists():
        raise GitHelpError(
            f"An active-run marker exists: {marker}\n"
            "Finish/stop the runner normally before setup, save, or pull. "
            "If it is stale, inspect the run status before removing it."
        )


def require_repo(root: Path) -> None:
    result = git(root, ["rev-parse", "--show-toplevel"], check=False)
    if result.returncode:
        raise GitHelpError("This folder is not an initialized Git repository. Run setup first.")
    if not same_path(Path(result.stdout.strip()), root):
        raise GitHelpError("This folder belongs to a different parent Git repository. No changes were made.")
    if not (root / ".git").is_dir():
        raise GitHelpError("Only a normal repository rooted at --root is supported.")


def has_head(root: Path) -> bool:
    return git(root, ["rev-parse", "--verify", "HEAD"], check=False).returncode == 0


def current_branch(root: Path) -> str:
    result = git(root, ["symbolic-ref", "--quiet", "--short", "HEAD"], check=False)
    if result.returncode or not result.stdout.strip():
        raise GitHelpError("Detached HEAD: switch to the working branch before this operation.")
    return result.stdout.strip()


def validate_remote(remote: str) -> str:
    if not remote.strip() or remote.startswith("-") or any(c in remote for c in "\r\n\0"):
        raise GitHelpError("Invalid remote URL/path.")
    if remote.startswith(("https://", "http://")):
        parsed = urlsplit(remote)
        if parsed.username is not None or parsed.password is not None:
            raise GitHelpError("Do not put credentials in the remote URL. Use Git Credential Manager.")
    return remote


def normalized_remote(value: str) -> str:
    result = value.rstrip("/")
    if result.endswith(".git"):
        result = result[:-4]
    return result


def origin_url(root: Path) -> str:
    result = git(root, ["remote", "get-url", "origin"], check=False)
    if result.returncode:
        raise GitHelpError("Remote 'origin' is missing. Run setup with the intended --remote.")
    actual = validate_remote(result.stdout.strip())
    expected = git(root, ["config", "--local", "--get", "jeet.expectedRemote"], check=False)
    if expected.returncode == 0 and normalized_remote(actual) != normalized_remote(expected.stdout.strip()):
        raise GitHelpError("origin differs from this workspace's recorded remote. Review it before continuing.")
    return actual


def safe_relative(value: str) -> str | None:
    if not value or "\\" in value or value.startswith("/"):
        return "not a portable repository-relative path"
    parts = value.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "invalid path component"
    if any(ord(c) < 32 or c in '<>:"|?*' for c in value):
        return "a path character is not portable to Windows"
    if any(p.rstrip(" .") != p for p in parts):
        return "trailing spaces/dots are not portable to Windows"
    return None


def policy_reason(path: str) -> str | None:
    invalid = safe_relative(path)
    if invalid:
        return invalid
    parts = path.split("/")
    lower_parts = [p.casefold() for p in parts]
    if any(p.startswith("credentials") for p in lower_parts):
        return "credential files/directories are excluded"
    if any(p in FORBIDDEN_DIRS or p.startswith(".venv") for p in lower_parts):
        return "data/output/environment directory is excluded"
    if any(lower_parts[i:i + 2] == ["docs", "directives"] for i in range(len(parts) - 1)):
        return "original directive/reference bundles are excluded"
    name = lower_parts[-1]
    if name == ".env" or name.startswith(".env.") or name in {"local.json", "local.yaml", "local.yml", "id_rsa", "id_ed25519"}:
        return "machine-local configuration/credentials are excluded"
    if ".local." in name or PurePosixPath(name).suffix in FORBIDDEN_EXTENSIONS:
        return "data/document/archive/model or local-only file type is excluded"
    if path in STAGE_ROOT_FILES or path in RETAIN_ROOT_FILES:
        return None
    if any(path.startswith(prefix + "/") for prefix in STAGE_DIRS):
        return None
    return "outside the approved source/configuration/document paths (EWELD is preserved but not registered here)"


def parse_entries(raw: str, *, tree: bool) -> list[tuple[str, str, str]]:
    entries = []
    for record in raw.split("\0"):
        if not record:
            continue
        fields, path = record.split("\t", 1)
        items = fields.split()
        if tree:
            mode, _kind, oid = items
        else:
            mode, oid, stage = items
            if stage != "0":
                raise GitHelpError("The Git index has an unresolved merge. Resolve it before using this helper.")
        entries.append((path, mode, oid))
    return entries


def index_entries(root: Path) -> list[tuple[str, str, str]]:
    return parse_entries(git(root, ["ls-files", "--stage", "-z"]).stdout, tree=False)


def tree_entries(root: Path, commit: str) -> list[tuple[str, str, str]]:
    return parse_entries(git(root, ["ls-tree", "-r", "-z", "--full-tree", commit]).stdout, tree=True)


def object_sizes(root: Path, entries: list[tuple[str, str, str]], cache: dict[str, int]) -> None:
    missing = sorted({oid for _, mode, oid in entries if mode.startswith("100") and oid not in cache})
    if not missing:
        return
    result = git(root, ["cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"],
                 input_text="\n".join(missing) + "\n")
    for line in result.stdout.splitlines():
        oid, kind, size = line.split()
        if kind != "blob":
            raise GitHelpError(f"Unexpected Git object type: {kind}")
        cache[oid] = int(size)


def audit_entries(root: Path, entries: list[tuple[str, str, str]],
                  cache: dict[str, int] | None = None, *, working_files: bool = False) -> list[str]:
    sizes = cache if cache is not None else {}
    object_sizes(root, entries, sizes)
    problems = []
    seen_case: dict[str, str] = {}
    for path, mode, oid in entries:
        reason = policy_reason(path)
        if reason:
            problems.append(f"{path!r}: {reason}")
        if mode not in {"100644", "100755"}:
            problems.append(f"{path!r}: symlinks, submodules, and non-regular tracked files are not supported")
        if oid in sizes and sizes[oid] >= MAX_FILE_BYTES:
            problems.append(f"{path!r}: {sizes[oid]:,} bytes; local policy blocks files >= 5 MiB")
        folded = path.casefold()
        if folded in seen_case and seen_case[folded] != path:
            problems.append(f"{path!r}: Windows case collision with {seen_case[folded]!r}")
        seen_case[folded] = path
        if working_files and not safe_relative(path):
            local = root.joinpath(*path.split("/"))
            if local.is_file() and local.stat().st_size >= MAX_FILE_BYTES:
                problems.append(f"{path!r}: working file is >= 5 MiB")
    return problems


def refuse_problems(title: str, problems: list[str]) -> None:
    if problems:
        preview = "\n".join("  - " + p for p in problems[:60])
        remaining = f"\n  ... plus {len(problems) - 60} more" if len(problems) > 60 else ""
        raise GitHelpError(f"{title}\n{preview}{remaining}\nNothing was automatically untracked or force-pushed.")


def staged_paths(root: Path) -> list[str]:
    output = git(root, ["diff", "--cached", "--name-only", "--no-renames", "-z"]).stdout
    return [p for p in output.split("\0") if p]


def check_staged(root: Path) -> None:
    problems = [f"{p!r}: {reason}" for p in staged_paths(root) if (reason := policy_reason(p))]
    refuse_problems("Staged files outside the managed policy were found.", problems)


def template_block(root: Path, name: str) -> str:
    path = root / "tools" / name
    if not path.is_file():
        raise GitHelpError(f"Required template is missing: {path}")
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").rstrip("\n")
    if BEGIN not in text and END not in text:
        return BEGIN + "\n" + text + "\n" + END + "\n"
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise GitHelpError(f"Malformed managed block in {path}")
    start, end = text.index(BEGIN), text.index(END) + len(END)
    if start > end or text[:start].strip() or text[end:].strip():
        raise GitHelpError(f"Template must contain one complete managed block: {path}")
    return text[start:end] + "\n"


def managed_plans(root: Path) -> list[tuple[Path, bytes]]:
    plans = []
    for target_name, source_name in ((".gitignore", "gitignore.template"),
                                     (".gitattributes", "gitattributes.template")):
        target = root / target_name
        block = template_block(root, source_name)
        before = target.read_bytes() if target.exists() else b""
        try:
            text = before.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError as exc:
            raise GitHelpError(f"{target} must use UTF-8/ASCII; it was not rewritten.") from exc
        if BEGIN in text or END in text:
            if text.count(BEGIN) != 1 or text.count(END) != 1:
                raise GitHelpError(f"Malformed/duplicate managed block in {target}; no overwrite was attempted.")
            start, end = text.index(BEGIN), text.index(END) + len(END)
            if start > end or text[start:end].rstrip("\n") != block.rstrip("\n"):
                raise GitHelpError(f"The existing managed block differs in {target}; review it before changing versions.")
            continue
        separator = (b"" if before.endswith(b"\n") else b"\n") if before else b""
        if before:
            separator += b"\n"
        plans.append((target, before + separator + block.encode("utf-8")))
    return plans


def install_managed_blocks(root: Path) -> None:
    # Validate both files before writing either file. Preserve manual bytes verbatim.
    for target, content in managed_plans(root):
        target.write_bytes(content)
        emit(f"Appended managed block: {target.name}")


def require_managed_blocks(root: Path) -> None:
    if managed_plans(root):
        raise GitHelpError("Managed ignore/attribute rules are not installed. Run setup before save/pull/push.")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def adopt_remote(root: Path, remote: str) -> None:
    """Preserve remote history without replacing existing workspace file bytes."""
    with tempfile.TemporaryDirectory(prefix=".jeet_git_adopt_", dir=root.parent) as temporary:
        clone = Path(temporary) / "clone"
        git(None, ["clone", "--no-hardlinks", "--", remote, str(clone)])
        if not has_head(clone):
            branches = git(clone, ["for-each-ref", "--format=%(refname:short)", "refs/remotes/origin"]).stdout.splitlines()
            branches = [b for b in branches if b != "origin/HEAD"]
            preferred = "origin/main" if "origin/main" in branches else (branches[0] if len(branches) == 1 else None)
            if preferred is None:
                raise GitHelpError("The remote has history but no usable default branch. Set its default branch first.")
            git(clone, ["checkout", "-b", preferred.removeprefix("origin/"), "--track", preferred])
        check_workspace_tree(clone)
        entries = tree_entries(clone, "HEAD")
        refuse_problems("Remote tracked files do not meet this workspace's source-only policy.", audit_entries(clone, entries))
        collisions = []
        for relative, _mode, _oid in entries:
            source = clone.joinpath(*relative.split("/"))
            destination = root.joinpath(*relative.split("/"))
            for ancestor in destination.parents:
                if ancestor == root:
                    break
                if ancestor.exists() and not ancestor.is_dir():
                    collisions.append(f"{relative!r}: a parent path is already a file")
            if destination.exists() and (not destination.is_file() or sha256(destination) != sha256(source)):
                collisions.append(f"{relative!r}: local and remote contents differ")
        refuse_problems("Existing local files conflict with the remote. They were preserved.", collisions)
        for relative, _mode, _oid in entries:
            source = clone.joinpath(*relative.split("/"))
            destination = root.joinpath(*relative.split("/"))
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        if (root / ".git").exists():
            raise GitHelpError("A .git directory appeared during setup; adoption was stopped.")
        shutil.move(str(clone / ".git"), str(root / ".git"))
    emit("Adopted the existing remote history; differing local files were never overwritten.")


def cmd_setup(root: Path, args: argparse.Namespace) -> None:
    check_idle(root)
    check_workspace_tree(root)
    remote = validate_remote(args.remote)
    # Network/authentication failure is an error, never evidence of an empty repo.
    refs = git(None, ["ls-remote", "--symref", "--", remote]).stdout.strip()
    if (root / ".git").exists():
        require_repo(root)
        current = git(root, ["remote", "get-url", "origin"], check=False)
        if current.returncode == 0:
            if normalized_remote(validate_remote(current.stdout.strip())) != normalized_remote(remote):
                raise GitHelpError("The existing origin differs from --remote; it was not changed.")
        else:
            git(root, ["remote", "add", "origin", remote])
        if refs and not has_head(root):
            raise GitHelpError(
                "The existing local Git repository has no commit, but the remote already has history. "
                "Stop before creating an unrelated first commit; review/adopt the remote branch first. "
                "Existing local files and index were preserved."
            )
    else:
        parent = git(root, ["rev-parse", "--show-toplevel"], check=False)
        if parent.returncode == 0:
            raise GitHelpError("The workspace is inside another Git repository; setup was stopped.")
        if refs:
            adopt_remote(root, remote)
        else:
            git(root, ["init", "-b", "main"])
            git(root, ["remote", "add", "origin", remote])
            emit("Initialized the workspace against an empty remote.")
    git(root, ["config", "--local", "jeet.expectedRemote", remote])
    git(root, ["config", "--local", "pull.ff", "only"])
    install_managed_blocks(root)
    emit("Setup complete. No commit or push was performed.")
    cmd_status(root, args)


def cmd_status(root: Path, _args: argparse.Namespace) -> None:
    emit(f"Workspace: {root}")
    emit(f"Active-run marker: {'present' if (root / ACTIVE_MARKER).exists() else 'absent'}")
    check_workspace_tree(root)
    if not (root / ".git").exists():
        emit("Git is not initialized here. Next action: setup.")
        return
    require_repo(root)
    emit(f"Branch: {current_branch(root)}")
    origin = git(root, ["remote", "get-url", "origin"], check=False)
    emit(f"Origin: {redact(origin.stdout.strip()) if origin.returncode == 0 else '(not configured)'}")
    if has_head(root):
        emit("HEAD: " + git(root, ["rev-parse", "HEAD"]).stdout.strip())
    output = git(root, ["status", "--short", "--branch", "--untracked-files=normal"]).stdout.rstrip()
    emit(output or "Working tree is clean.")
    problems = audit_entries(root, index_entries(root), working_files=True)
    if problems:
        emit(f"POLICY BLOCK: {len(problems)} tracked/index issue(s). save/push will refuse:")
        for problem in problems[:60]:
            emit("  - " + problem)
    else:
        emit("Tracked/index source policy: OK (files must be < 5 MiB).")


def set_identity(root: Path, args: argparse.Namespace) -> None:
    for argument, key in ((args.name, "user.name"), (args.email, "user.email")):
        if argument is not None:
            if not argument.strip() or any(c in argument for c in "\r\n\0"):
                raise GitHelpError(f"Invalid {key}.")
            git(root, ["config", "--local", key, argument.strip()])
    for key in ("user.name", "user.email"):
        result = git(root, ["config", "--get", key], check=False)
        if result.returncode or not result.stdout.strip():
            raise GitHelpError(
                "Git author identity is missing. Run save again with --name YOUR_NAME "
                "--email YOUR_VERIFIED_OR_GITHUB_NOREPLY_EMAIL. These settings are local to this repository."
            )


def cmd_save(root: Path, args: argparse.Namespace) -> None:
    check_idle(root)
    check_workspace_tree(root)
    require_repo(root)
    origin_url(root)
    require_managed_blocks(root)
    if not args.message.strip():
        raise GitHelpError("--message must not be empty.")
    refuse_problems("Tracked/index files violate the source-only policy.", audit_entries(root, index_entries(root), working_files=True))
    check_staged(root)
    set_identity(root, args)
    paths = []
    for relative in (*STAGE_ROOT_FILES, *STAGE_DIRS):
        exists = root.joinpath(*relative.split("/")).exists()
        tracked = bool(git(root, ["ls-files", "-z", "--", relative]).stdout)
        if exists or tracked:
            paths.append(relative)
    if paths:
        candidates = git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", *paths]).stdout
        problems = []
        for relative in set(p for p in candidates.split("\0") if p):
            reason = policy_reason(relative)
            if reason:
                problems.append(f"{relative!r}: {reason}")
            local = root.joinpath(*relative.split("/"))
            if local.is_file() and local.stat().st_size >= MAX_FILE_BYTES:
                problems.append(f"{relative!r}: {local.stat().st_size:,} bytes; files >= 5 MiB are blocked")
        refuse_problems("Files selected for staging violate the source-only policy.", problems)
        git(root, ["add", "-A", "--", *paths])
    check_staged(root)
    entries = index_entries(root)
    sizes: dict[str, int] = {}
    refuse_problems("Staged/index policy check failed.", audit_entries(root, entries, sizes))
    changed = staged_paths(root)
    if not changed:
        emit("No managed changes to commit. Nothing was pushed.")
        return
    by_path = {path: sizes.get(oid, 0) for path, _mode, oid in entries}
    emit("Files to commit:")
    for relative in changed:
        emit(f"  {relative}: {by_path[relative]:,} bytes" if relative in by_path else f"  {relative}: deletion")
    emit(git(root, ["diff", "--cached", "--stat", "--no-renames"]).stdout.rstrip())
    emit(git(root, ["commit", "-m", args.message]).stdout.rstrip())
    emit("Local commit saved. Remote upload is separate: push.")


def require_clean(root: Path) -> None:
    changes = git(root, ["status", "--porcelain", "-z", "--untracked-files=normal"]).stdout
    if changes:
        raise GitHelpError("The worktree/index is not clean. Save/review the changes first; nothing was stashed or discarded.")


def cmd_pull(root: Path, _args: argparse.Namespace) -> None:
    check_idle(root)
    check_workspace_tree(root)
    require_repo(root)
    origin_url(root)
    require_managed_blocks(root)
    require_clean(root)
    if not has_head(root):
        raise GitHelpError("There is no local commit yet. Complete setup and the first save/push first.")
    branch = current_branch(root)
    # Fetch and merge the audited local remote ref: a second network pull could
    # otherwise fetch newer, unaudited content between inspection and checkout.
    git(root, ["fetch", "origin"])
    reference = "refs/remotes/origin/" + branch
    if git(root, ["show-ref", "--verify", "--quiet", reference], check=False).returncode:
        raise GitHelpError(f"The remote has no branch named {branch!r}. Review status before continuing.")
    target = git(root, ["rev-parse", reference]).stdout.strip()
    entries = tree_entries(root, target)
    refuse_problems("Incoming tracked files violate the source-only policy.", audit_entries(root, entries))
    tracked = {path for path, _mode, _oid in index_entries(root)}
    collisions = [f"{path!r}: incoming file would replace an untracked local path"
                  for path, _mode, _oid in entries
                  if path not in tracked and root.joinpath(*path.split("/")).exists()]
    refuse_problems("Local files conflict with the incoming update.", collisions)
    emit(git(root, ["merge", "--ff-only", target]).stdout.rstrip())
    emit("Fast-forward-only update complete.")


def cmd_push(root: Path, _args: argparse.Namespace) -> None:
    check_workspace_tree(root)
    require_repo(root)
    remote = origin_url(root)
    require_managed_blocks(root)
    require_clean(root)
    refuse_problems("Tracked/index files violate the source-only policy.", audit_entries(root, index_entries(root)))
    check_staged(root)
    if not has_head(root):
        raise GitHelpError("There is no commit to push. Run save first.")
    branch = current_branch(root)
    git(root, ["fetch", "origin"])
    reference = "refs/remotes/origin/" + branch
    exists = git(root, ["show-ref", "--verify", "--quiet", reference], check=False).returncode == 0
    if exists:
        ancestor = git(root, ["merge-base", "--is-ancestor", reference, "HEAD"], check=False)
        if ancestor.returncode == 1:
            raise GitHelpError("Local and remote history are not a fast-forward. Review/pull first; no force push was attempted.")
        if ancestor.returncode:
            raise GitHelpError("Could not compare local and remote history.")
    arguments = ["rev-list", "--reverse", "HEAD"] + (["^" + reference] if exists else [])
    commits = git(root, arguments).stdout.splitlines()
    cache: dict[str, int] = {}
    problems = []
    for commit in commits:
        issues = audit_entries(root, tree_entries(root, commit), cache)
        problems.extend(f"commit {commit[:12]}: {issue}" for issue in issues)
    refuse_problems("Outgoing commit history contains excluded/oversized files, even if later deleted.", problems)
    emit(f"Remote: {remote}")
    emit(f"Branch: {branch}; outgoing commits checked: {len(commits)}")
    emit(git(root, ["push", "-u", "origin", branch]).stdout.rstrip())
    emit("Push complete.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Workspace root, normally D:\\jeet")
    actions = parser.add_subparsers(dest="action", required=True)
    setup = actions.add_parser("setup", help="Connect safely and install managed ignore/attribute rules")
    setup.add_argument("--remote", default=DEFAULT_REMOTE)
    actions.add_parser("status", help="Show Git state and excluded tracked files")
    save = actions.add_parser("save", help="Stage approved paths and create a local commit")
    save.add_argument("--message", required=True)
    save.add_argument("--name", help="Git author name, stored only in this repository")
    save.add_argument("--email", help="Git author email, stored only in this repository")
    actions.add_parser("pull", help="Update a clean worktree using fast-forward only")
    actions.add_parser("push", help="Audit every outgoing commit before uploading")
    args = parser.parse_args()
    try:
        root = workspace_root(args.root)
        {"setup": cmd_setup, "status": cmd_status, "save": cmd_save,
         "pull": cmd_pull, "push": cmd_push}[args.action](root, args)
        return 0
    except (GitHelpError, OSError, UnicodeError, ValueError) as exc:
        emit("ERROR: " + redact(str(exc)))
        return 2
    except KeyboardInterrupt:
        emit("Interrupted. Existing files were not reset or cleaned; inspect status before retrying.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
