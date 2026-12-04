"""JEET VEA environment inventory/freeze/recreation. Standard library only."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

VERSION = "1.0.0"
PIN = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)$")
TORCH_NAMES = {"torch", "torchvision", "torchaudio"}
CORE_NAMES = ["torch", "neuralforecast", "pytorch-lightning", "numpy", "pandas", "scikit-learn"]
PROBE = r'''
import importlib, importlib.metadata as md, json, platform, struct, sys
r = {"python": platform.python_version(), "python_executable": sys.executable,
     "base_python_executable": getattr(sys, "_base_executable", sys.executable),
     "bits": struct.calcsize("P") * 8, "platform": platform.platform(),
     "versions": {}, "imports": {}, "cuda": {}, "models_importable": []}
for p in ["torch", "neuralforecast", "pytorch-lightning", "numpy", "pandas", "scikit-learn", "statsmodels", "tslearn"]:
    try: r["versions"][p] = md.version(p)
    except md.PackageNotFoundError: r["versions"][p] = None
for mod in ["numpy", "pandas", "sklearn", "torch", "neuralforecast", "pytorch_lightning"]:
    try:
        importlib.import_module(mod)
        r["imports"][mod] = "OK"
    except Exception as e: r["imports"][mod] = type(e).__name__ + ": " + str(e)
if r["imports"].get("neuralforecast") == "OK":
    try:
        from neuralforecast import models
        for name in ["DLinear", "NLinear", "TiDE", "TSMixer", "iTransformer", "PatchTST", "NBEATS", "NHITS"]:
            if getattr(models, name, None) is not None: r["models_importable"].append(name)
    except Exception as e: r["models_import_error"] = type(e).__name__ + ": " + str(e)
if r["imports"].get("torch") == "OK":
    import torch
    r["cuda"] = {"runtime": torch.version.cuda, "available": torch.cuda.is_available(), "gpu": None, "small_tensor_check": None}
    if r["cuda"]["available"]:
        try:
            r["cuda"]["gpu"] = torch.cuda.get_device_name(0)
            a = torch.ones((16, 16), device="cuda")
            value = float((a @ a).sum().item())
            torch.cuda.synchronize()
            r["cuda"]["small_tensor_check"] = "OK" if value == 4096.0 else "WRONG_VALUE"
            del a
        except Exception as e: r["cuda"]["small_tensor_check"] = type(e).__name__ + ": " + str(e)
r["core_ready"] = (r["python"].startswith("3.10.") and r["bits"] == 64 and
    all(x == "OK" for x in r["imports"].values()) and len(r["models_importable"]) == 8)
r["gpu_ready"] = (r["core_ready"] and r["cuda"].get("available") is True and r["cuda"].get("small_tensor_check") == "OK")
print("JEET_ENV_JSON=" + json.dumps(r, ensure_ascii=True))
'''


def utc_stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    tmp.replace(path)


def run(command: list[str], *, capture: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    p = subprocess.run(command, text=True, encoding="utf-8", errors="replace", capture_output=capture, env=env)
    return p


def ensure_idle(root: Path) -> None:
    if (root / ".local/vea-active-run.json").exists():
        raise RuntimeError("An active-run marker exists. Finish the run before changing/fixing the environment. The marker is not deleted automatically.")


def inventory(root: Path, python: Path, *, bind: bool = True) -> tuple[dict, Path]:
    if not python.is_file():
        raise RuntimeError(f"Python executable was not found: {python}")
    folder = root / ".local/environment" / utc_stamp()
    folder.mkdir(parents=True, exist_ok=False)
    p = run([str(python), "-c", PROBE])
    (folder / "probe_console.txt").write_text((p.stdout or "") + (p.stderr or ""), encoding="utf-8")
    found = [line[len("JEET_ENV_JSON="):] for line in (p.stdout or "").splitlines() if line.startswith("JEET_ENV_JSON=")]
    if p.returncode != 0 or len(found) != 1:
        raise RuntimeError(f"Environment probe failed. See {folder / 'probe_console.txt'}")
    report = json.loads(found[0])
    check = run([str(python), "-m", "pip", "check"])
    (folder / "pip_check.txt").write_text((check.stdout or "") + (check.stderr or ""), encoding="utf-8")
    report["pip_check_ok"] = check.returncode == 0
    freeze = run([str(python), "-m", "pip", "freeze"])
    (folder / "pip_freeze_raw.txt").write_text(freeze.stdout or "", encoding="utf-8")
    report["pip_freeze_ok"] = freeze.returncode == 0
    report["tool_version"] = VERSION
    report["recorded_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    contract_path = root / "vea/environment/environment_contract.json"
    if contract_path.exists():
        contract = json.loads(contract_path.read_text(encoding="utf-8-sig"))
        differences = {}
        if contract.get("python") != report["python"]:
            differences["python"] = {"expected": contract.get("python"), "observed": report["python"]}
        for name, version in contract.get("core_versions", {}).items():
            if report["versions"].get(name) != version:
                differences[name] = {"expected": version, "observed": report["versions"].get(name)}
        report["contract_differences"] = differences
        report["contract_sha256"] = digest(contract_path)
    report["ready"] = bool(report["core_ready"] and report["gpu_ready"] and report["pip_check_ok"])
    write_json(folder / "environment.json", report)
    if bind and report["core_ready"] and report["pip_check_ok"]:
        write_json(root / ".local/vea-machine.json", {
            "python_executable": str(python.resolve()), "environment_report": str(folder / "environment.json"),
            "recorded_at_utc": report["recorded_at_utc"], "not_portable": True})
    print("Python:", report["python"], "|", python)
    print("Core imports:", "PASS" if report["core_ready"] else "NOT_READY")
    print("CUDA:", report["cuda"].get("runtime"), "GPU:", report["cuda"].get("gpu"), "check:", report["cuda"].get("small_tensor_check"))
    print("pip check:", "PASS" if report["pip_check_ok"] else "FAIL")
    print("Report:", folder / "environment.json")
    if report.get("contract_differences"):
        print("Differences from saved environment contract:", json.dumps(report["contract_differences"], ensure_ascii=False))
    return report, folder


def parse_pins(text: str) -> list[tuple[str, str]]:
    pins = []
    rejected = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        match = PIN.fullmatch(line.strip())
        if not match:
            rejected.append(line.split("@", 1)[0][:80])
        else:
            pins.append((match.group(1), match.group(2)))
    if rejected:
        raise RuntimeError("Portable lock was not created: pip freeze contains editable/direct/local references. Review the private raw freeze; nonportable names: " + ", ".join(rejected))
    normalized = [name.lower().replace("_", "-") for name, _ in pins]
    if len(normalized) != len(set(normalized)):
        raise RuntimeError("Duplicate package names in freeze.")
    return sorted(pins, key=lambda item: item[0].lower())


def freeze_environment(root: Path, python: Path) -> None:
    ensure_idle(root)
    report, folder = inventory(root, python)
    if not (report["core_ready"] and report["pip_check_ok"] and report["pip_freeze_ok"]):
        raise RuntimeError("Core imports/Python 3.10 64-bit/pip check are not ready. No portable lock was written.")
    pins = parse_pins((folder / "pip_freeze_raw.txt").read_text(encoding="utf-8"))
    torch_pins = [(name, version) for name, version in pins if name.lower().replace("_", "-") in TORCH_NAMES]
    if not any(name.lower() == "torch" for name, _ in torch_pins):
        raise RuntimeError("Torch is missing from freeze.")
    cuda = report["cuda"].get("runtime")
    if cuda == "12.1":
        index = "https://download.pytorch.org/whl/cu121"
    elif cuda is None:
        index = "https://download.pytorch.org/whl/cpu"
    else:
        raise RuntimeError(f"This portable installer expects CUDA 12.1 (or CPU); observed {cuda}. Save the report for review instead of automatically changing packages.")
    env_dir = root / "vea/environment"
    env_dir.mkdir(parents=True, exist_ok=True)
    for name in ["requirements.lock.txt", "requirements.torch.txt", "environment_contract.json"]:
        old = env_dir / name
        if old.exists():
            shutil.copy2(old, folder / ("previous_" + name))
    def pin_text(rows):
        return "\n".join(f"{name}=={version}" for name, version in rows) + "\n"
    # Canonical LF bytes keep saved hashes valid after Git checkout on another PC.
    (env_dir / "requirements.lock.txt").write_bytes(pin_text(pins).encode("utf-8"))
    (env_dir / "requirements.torch.txt").write_bytes(pin_text(torch_pins).encode("utf-8"))
    contract = {
        "schema_version": 1, "python": report["python"], "bits": report["bits"],
        "torch_index_url": index, "core_versions": {k: report["versions"][k] for k in CORE_NAMES},
        "requirements_lock_sha256": digest(env_dir / "requirements.lock.txt"),
        "requirements_torch_sha256": digest(env_dir / "requirements.torch.txt"),
        "recorded_at_utc": report["recorded_at_utc"], "source_gpu_check_passed": report["gpu_ready"],
        "note": "Installed package pins; not a cross-platform lock, binary wheel archive, or scientific-run completion proof."
    }
    write_json(env_dir / "environment_contract.json", contract)
    print("Portable environment pins saved:", env_dir)
    print("Review and Git Save/Push these three files. No packages were changed by EnvFreeze.")


def base_python_path(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).expanduser().resolve()
    else:
        if os.name != "nt" or not shutil.which("py"):
            raise RuntimeError("Install Python 3.10 or pass -BasePython with the base Python executable path.")
        p = run(["py", "-3.10", "-c", "import sys; print(sys._base_executable)"])
        if p.returncode != 0:
            raise RuntimeError("Windows launcher could not locate Python 3.10. Install the Python patch version in environment_contract.json.")
        path = Path(p.stdout.strip()).resolve()
    if not path.is_file():
        raise RuntimeError("Base Python executable was not found.")
    return path


def create_environment(root: Path, base: str | None) -> None:
    ensure_idle(root)
    if os.name != "nt":
        raise RuntimeError("EnvCreate is intended for the user's Windows PCs; management commands remain cross-platform.")
    env_dir = root / "vea/environment"
    cp = env_dir / "environment_contract.json"
    if not cp.is_file():
        raise RuntimeError("No saved environment contract. Run EnvFreeze on the working personal PC, then Git Save/Push/Pull.")
    contract = json.loads(cp.read_text(encoding="utf-8-sig"))
    for name, key in [("requirements.lock.txt", "requirements_lock_sha256"), ("requirements.torch.txt", "requirements_torch_sha256")]:
        if digest(env_dir / name) != contract[key]:
            raise RuntimeError(f"Saved environment file hash mismatch: {name}")
        parse_pins((env_dir / name).read_text(encoding="utf-8-sig"))
    index = contract["torch_index_url"]
    if index not in {"https://download.pytorch.org/whl/cu121", "https://download.pytorch.org/whl/cpu"}:
        raise RuntimeError("Unexpected torch wheel source in environment contract.")
    base_exe = base_python_path(base)
    p = run([str(base_exe), "-c", "import platform,struct; print(platform.python_version()); print(struct.calcsize('P')*8)"])
    if p.returncode != 0 or p.stdout.strip().splitlines() != [contract["python"], "64"]:
        raise RuntimeError(f"Base Python must be {contract['python']} 64-bit. Choose the matching executable with -BasePython.")
    target = root / "vea/.venv_paper310"
    marker_path = root / ".local/vea-env-create.json"
    identity = {"target": str(target), "contract_sha256": digest(cp)}
    if target.exists():
        if not marker_path.is_file():
            raise RuntimeError("Target virtual environment already exists and was not created by this helper. Use EnvCheck on it; no files were replaced.")
        marker = json.loads(marker_path.read_text(encoding="utf-8-sig"))
        if any(marker.get(k) != v for k, v in identity.items()):
            raise RuntimeError("Existing virtual environment belongs to a different environment contract. It was not overwritten.")
    write_json(marker_path, {**identity, "status": "installing"})
    exe = target / "Scripts/python.exe"
    if not exe.is_file():
        print("Creating local virtual environment:", target)
        if run([str(base_exe), "-m", "venv", str(target)], capture=False).returncode:
            raise RuntimeError("venv creation failed; rerun EnvCreate with the same contract after fixing the reported problem.")
    commands = [
        [str(exe), "-m", "pip", "install", "--index-url", index, "-r", str(env_dir / "requirements.torch.txt")],
        [str(exe), "-m", "pip", "install", "-r", str(env_dir / "requirements.lock.txt")]
    ]
    for command in commands:
        if run(command, capture=False).returncode:
            raise RuntimeError("Pinned installation failed. The in-progress environment is preserved; rerun EnvCreate with the same contract to retry.")
    report, folder = inventory(root, exe)
    if not report["core_ready"] or not report["pip_check_ok"] or report.get("contract_differences"):
        raise RuntimeError(f"Recreated environment did not match the saved core contract. See {folder}")
    write_json(marker_path, {**identity, "status": "completed", "report": str(folder / "environment.json")})
    print("Environment recreated from saved pins. GPU readiness:", report["gpu_ready"])


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path)
    sub = p.add_subparsers(dest="action", required=True)
    for action in ["check", "freeze"]:
        q = sub.add_parser(action)
        q.add_argument("--python", default=sys.executable)
    q = sub.add_parser("create")
    q.add_argument("--base-python")
    args = p.parse_args()
    root = args.root.expanduser().resolve()
    if not root.is_dir() or not (root / "vea").is_dir():
        p.error("Root must be the JEET workspace containing vea/.")
    try:
        if args.action == "check":
            report, _ = inventory(root, Path(args.python).expanduser().resolve())
            return 0 if report["ready"] and not report.get("contract_differences") else 2
        if args.action == "freeze":
            freeze_environment(root, Path(args.python).expanduser().resolve())
        else:
            create_environment(root, args.base_python)
        return 0
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print("ENV ERROR:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
