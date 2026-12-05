"""Pinned NeuralForecast backend for the approved VEA external experiment.

No input targets are accepted by predict_windows.  Training uses raw kW with
NeuralForecast's original causal window robust scaling and native inverse.
The source policies are the active JEET Stage07 adaptive / Stage08 worker.
Interrupted fits restart in a NEW attempt; best weights are never called an
optimizer/scheduler/RNG/sampler continuation.  Orchestration owns attempts.
"""
from __future__ import annotations

import contextlib
import csv
import gc
import hashlib
import importlib.metadata
import inspect
import json
import math
import os
from pathlib import Path
import platform
import random
import sys
import time
import traceback
import types
import uuid
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

VERSION = "2.0.0"
MODELS = ("dlinear", "nlinear", "tide", "tsmixer", "itransformer", "patchtst", "nbeats", "nhits")
SERIES_DEPENDENT = {"tsmixer", "itransformer"}
EXPECTED_NF = "3.1.9"
EXPECTED_LIGHTNING = "2.5.6"
EXPECTED_TORCH_PREFIX = "2.5.1"


class BackendError(RuntimeError):
    pass


def _json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp." + uuid.uuid4().hex)
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def default_model_settings() -> dict[str, dict]:
    caps = [(5000, 2000, .0001, .001), (5000, 2000, .0001, .001),
            (9000, 3000, .0001, .0005), (7000, 3000, .0001, .0005),
            (5000, 3000, .0001, .0005), (10000, 4500, .01, .0003),
            (9000, 4000, .0001, .001), (9000, 4000, .1, .001)]
    architectures = {
        "patchtst": {"patch_len": 24, "stride": 12, "encoder_layers": 3,
                     "n_heads": 8, "hidden_size": 128, "linear_hidden_size": 256},
        "itransformer": {"hidden_size": 128, "n_heads": 8, "e_layers": 2},
        "nhits": {"n_blocks": [1, 1, 1], "mlp_units": [[512, 512]] * 3,
                  "n_pool_kernel_size": [2, 2, 1], "n_freq_downsample": [4, 2, 1]},
    }
    return {m: {"global_cap": c[0], "local_cap": c[1], "alpha": c[2],
                "base_learning_rate": c[3], "architecture": architectures.get(m, {})}
            for m, c in zip(MODELS, caps)}


def runtime_info(require_pinned: bool = True) -> dict:
    versions = {}
    for name in ["torch", "neuralforecast", "pytorch-lightning", "numpy", "pandas", "scipy", "scikit-learn", "threadpoolctl"]:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    info = {"python": platform.python_version(), "executable": sys.executable,
            "platform": platform.platform(), "packages": versions, "backend": VERSION}
    if require_pinned:
        required = {"neuralforecast": EXPECTED_NF, "pytorch-lightning": EXPECTED_LIGHTNING}
        for name, expected in required.items():
            if versions[name] != expected:
                raise BackendError(f"Backend requires {name}=={expected}; observed {versions[name]}. No automatic installation is performed.")
        if not str(versions["torch"]).startswith(EXPECTED_TORCH_PREFIX):
            raise BackendError(f"Backend requires torch {EXPECTED_TORCH_PREFIX} family; observed {versions['torch']}")
        import torch
        info.update({"cuda_runtime": torch.version.cuda, "cuda_available": torch.cuda.is_available(),
                     "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None})
        import neuralforecast
        root = Path(neuralforecast.__file__).resolve().parent
        sources = [root / "core.py", root / "common/_base_model.py", root / "common/_scalers.py"]
        sources.extend(root / "models" / (name + ".py") for name in MODELS)
        info["neuralforecast_source_files"] = [{"package_path": p.relative_to(root).as_posix(),
              "sha256": file_sha256(p), "bytes": p.stat().st_size} for p in sources if p.is_file()]
    return info


def _seed(seed: int, threads: int) -> None:
    import torch
    import pytorch_lightning as pl
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(int(threads))
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    pl.seed_everything(seed, workers=True, verbose=False)


def _classes() -> dict:
    from neuralforecast.models import DLinear, NLinear, TiDE, TSMixer, iTransformer, PatchTST, NBEATS, NHITS
    return dict(zip(MODELS, [DLinear, NLinear, TiDE, TSMixer, iTransformer, PatchTST, NBEATS, NHITS]))


def resolve_spec(spec: Mapping[str, Any], n_series: int) -> dict:
    s = dict(spec)
    name = str(s["model"])
    method = str(s.get("method", "global"))
    if name not in MODELS or method not in {"global", "scratch", "full_ft", "l2sp"}:
        raise BackendError(f"Unknown model/method: {name}/{method}")
    defaults = default_model_settings()[name]
    s.setdefault("seed", 42)
    s.setdefault("method", method)
    s.setdefault("max_steps", defaults["global_cap" if method == "global" else "local_cap"])
    s.setdefault("alpha", defaults["alpha"])
    s.setdefault("history", 168)
    s.setdefault("horizon", 24)
    s.setdefault("base_learning_rate", defaults["base_learning_rate"])
    s.setdefault("learning_rate_multiplier", .2 if method in {"full_ft", "l2sp"} else 1.)
    s.setdefault("val_check_steps", 200 if method == "global" else 100)
    s.setdefault("patience", 6 if method == "global" else 8)
    s.setdefault("batch_size", 96)
    s.setdefault("valid_batch_size", 96)
    s.setdefault("windows_batch_size", 256)
    s.setdefault("inference_windows_batch_size", 256)
    s.setdefault("accelerator", "gpu")
    s.setdefault("devices", 1)
    s.setdefault("precision", "32-true")
    s.setdefault("num_threads", 8)
    s.setdefault("checkpoint_stride", 250)
    s.setdefault("minimum_transfer_fraction", .5)
    s.setdefault("training_step_size", 1)
    s.setdefault("lr_scheduler_step", 2500)
    s.setdefault("lr_scheduler_gamma", .5)
    s["n_series"] = int(n_series)
    s["val_check_steps"] = min(int(s["val_check_steps"]), int(s["max_steps"]))
    if int(s["max_steps"]) < 1 or int(s["patience"]) < 1 or n_series < 1:
        raise BackendError("Nonpositive training budget / patience / series count")
    if s["accelerator"] not in {"cpu", "gpu"} or int(s["devices"]) != 1:
        raise BackendError("This backend supports explicit CPU or a single GPU only")
    s["actual_learning_rate"] = float(s["base_learning_rate"]) * float(s["learning_rate_multiplier"])
    s["architecture"] = {**defaults["architecture"], **s.get("architecture_overrides", {})}
    return s


def _build(spec: Mapping[str, Any], n_series: int, callbacks=(), inference=False):
    import torch
    from neuralforecast.losses.pytorch import MAE
    s = resolve_spec(spec, n_series)
    _seed(int(s["seed"]), int(s["num_threads"]))
    if s["accelerator"] == "gpu" and not torch.cuda.is_available():
        raise BackendError("GPU requested but CUDA unavailable. Use an explicitly recorded CPU plan or repair the runtime.")
    cls = _classes()[s["model"]]
    common = dict(h=int(s["horizon"]), input_size=int(s["history"]), loss=MAE(), valid_loss=MAE(),
                  max_steps=int(s["max_steps"]), learning_rate=s["actual_learning_rate"],
                  val_check_steps=int(s["val_check_steps"]), early_stop_patience_steps=int(s["patience"]),
                  batch_size=int(s["batch_size"]), valid_batch_size=int(s["valid_batch_size"]),
                  windows_batch_size=int(s["windows_batch_size"]),
                  inference_windows_batch_size=int(s["inference_windows_batch_size"]),
                  scaler_type="robust", random_seed=int(s["seed"]), drop_last_loader=False,
                  training_data_availability_threshold=[1., 1.], start_padding_enabled=False,
                  step_size=int(s["training_step_size"]), alias="vea_prediction",
                  accelerator=s["accelerator"], devices=1, precision=s["precision"],
                  enable_progress_bar=False, enable_model_summary=False, logger=False,
                  callbacks=list(callbacks), enable_checkpointing=False, num_sanity_val_steps=0,
                  dataloader_kwargs={"num_workers": 0}, num_lr_decays=0,
                  lr_scheduler=torch.optim.lr_scheduler.StepLR,
                  lr_scheduler_kwargs={"step_size": int(s["lr_scheduler_step"]), "gamma": float(s["lr_scheduler_gamma"])})
    if s["model"] in SERIES_DEPENDENT:
        common["n_series"] = int(n_series)
    kwargs = {**common, **s["architecture"]}
    sig = inspect.signature(cls.__init__)
    has_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    trainer_keys = {"accelerator", "devices", "precision", "enable_progress_bar", "enable_model_summary",
                    "logger", "callbacks", "enable_checkpointing", "num_sanity_val_steps"}
    used = {k: v for k, v in kwargs.items() if k in sig.parameters or (has_kwargs and k in trainer_keys)}
    dropped = sorted(set(kwargs) - set(used))
    critical = {"training_data_availability_threshold", "scaler_type", "lr_scheduler", "lr_scheduler_kwargs",
                "start_padding_enabled", "step_size", "n_series"}
    if critical.intersection(dropped):
        raise BackendError(f"Pinned {s['model']} constructor cannot enforce required fields: {sorted(critical.intersection(dropped))}")
    model = cls(**used)
    tide_fix = "none"
    if s["model"] == "tide":
        td = getattr(model, "temporal_decoder", None)
        if td is not None and hasattr(td, "layernorm") and td.layernorm is not False:
            td.layernorm = False
            tide_fix = "original_disable_scalar_temporal_decoder_layernorm"
    audit = {"resolved_spec": s, "class": f"{cls.__module__}.{cls.__name__}",
             "dropped_fields": dropped, "tide_correction": tide_fix,
             "lightning_default_checkpointing": False,
             "checkpoint_policy": "audited_best_state_in_attempt_only; interrupted_fit_restarts_not_continues",
             "scaler": {"kind": "native_NF_window_robust", "statistics": "current_insample_history_only",
                        "fit_on_future_targets": False, "public_predict_inverse": True},
             "scheduler": {"kind": "StepLR", "step_size": int(s["lr_scheduler_step"]),
                           "gamma": float(s["lr_scheduler_gamma"]), "interval": "step", "cap_dependent": False}}
    audit["effective_native_attributes"] = {}
    for key in ["batch_size", "valid_batch_size", "windows_batch_size", "inference_windows_batch_size",
                "n_series", "input_size", "h", "step_size", "max_steps", "learning_rate",
                "val_check_steps", "early_stop_patience_steps"]:
        value = getattr(model, key, None)
        if isinstance(value, (str, int, float, bool)) or value is None:
            audit["effective_native_attributes"][key] = value
    audit["trainable_parameter_numel"] = sum(p.numel() for p in model.parameters() if p.requires_grad)
    return model, audit


def _compatibility(model, source: Mapping[str, Any], allow_partial: bool, minimum: float):
    target = model.state_dict()
    parameters = dict(model.named_parameters())
    compatible = {k: v for k, v in source.items() if k in target and tuple(v.shape) == tuple(target[k].shape)}
    skipped = [{"name": k, "source_shape": list(v.shape),
                "target_shape": list(target[k].shape) if k in target else None}
               for k, v in source.items() if k not in compatible]
    missing = [k for k in target if k not in compatible]
    total = sum(p.numel() for p in parameters.values())
    transferred = sum(parameters[k].numel() for k in compatible if k in parameters)
    fraction = transferred / total if total else 0.
    strict_failure = (not allow_partial) and bool(skipped or missing)
    ok = not strict_failure and fraction >= minimum
    audit = {"compatible": ok, "allow_partial": allow_partial, "minimum_fraction": minimum,
             "transferred_parameter_fraction": fraction, "transferred_parameter_numel": transferred,
             "total_parameter_numel": total, "skipped_state_keys": skipped, "missing_state_keys": missing,
             "compatible_parameter_names": sorted(k for k in compatible if k in parameters),
             "reason": "PASS" if ok else ("STRICT_NAME_SHAPE_MISMATCH" if strict_failure else "TRANSFER_FRACTION_BELOW_ORIGINAL_0_5")}
    return compatible, audit


def _install_l2sp(model, anchors: Mapping, alpha: float):
    """Exact active Stage08 tensor-wise normalized penalty, not numel mean."""
    import torch
    anchor_cpu = {k: v.detach().cpu().clone() for k, v in anchors.items()}
    cache = {}
    original = type(model).training_step

    def training_step(self, batch, batch_idx):
        device = next(self.parameters()).device
        batch = _move(batch, device)
        output = original(self, batch, batch_idx)
        base = output["loss"] if isinstance(output, Mapping) else output
        terms = []
        for name, p in self.named_parameters():
            if name not in anchor_cpu or not p.requires_grad:
                continue
            key = (name, str(p.device), str(p.dtype))
            if key not in cache:
                cache[key] = anchor_cpu[name].to(device=p.device, dtype=p.dtype)
            a = cache[key]
            terms.append((p-a).pow(2).mean() / (a.pow(2).mean().detach() + 1e-8))
        penalty = torch.stack(terms).mean() if terms else base.new_zeros(())
        total = base + float(alpha) * penalty
        self.log("vea_l2sp_penalty", penalty, on_step=True, on_epoch=False, prog_bar=False)
        if isinstance(output, Mapping):
            return {**output, "loss": total}
        return total

    model.training_step = types.MethodType(training_step, model)
    return {"alpha": float(alpha), "epsilon": 1e-8, "normalized_by_anchor_energy": True,
            "formula": "mean_over_anchored_trainable_tensors(mean((theta-anchor)^2)/(mean(anchor^2)+1e-8))",
            "anchor_tensors": len(anchor_cpu), "anchor_names": sorted(anchor_cpu),
            "anchor_storage": "CPU_dict_outside_state_dict; device_cache_on_use"}


def _move(value, device):
    import torch
    if torch.is_tensor(value):
        return value.to(device)
    if isinstance(value, dict):
        return {k: _move(v, device) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(_move(v, device) for v in value)
    if isinstance(value, list):
        return [_move(v, device) for v in value]
    return value


def _install_device_transfer(model):
    def transfer(self, batch, device, dataloader_idx):
        return _move(batch, device)
    model.transfer_batch_to_device = types.MethodType(transfer, model)


def _state_save(model, path: Path):
    import torch
    state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
    tmp = path.with_name(path.name + ".tmp." + uuid.uuid4().hex)
    torch.save(state, tmp)
    os.replace(tmp, path)
    return {"path": path.name, "bytes": path.stat().st_size, "sha256": file_sha256(path)}


def _state_content_sha256(model):
    """Device-independent state digest, without pickle container variability."""
    import torch
    h = hashlib.sha256()
    for name, value in sorted(model.state_dict().items()):
        value = value.detach().cpu().contiguous()
        h.update(json.dumps([name, str(value.dtype), list(value.shape)], separators=(",", ":")).encode())
        h.update(value.reshape(-1).view(torch.uint8).numpy().tobytes())
    return h.hexdigest()


def _training_callback(folder: Path, spec: dict):
    import torch
    import pytorch_lightning as pl
    class AuditBest(pl.Callback):
        def __init__(self):
            self.best = None
            self.best_step = None
            self.history = []
            self.last_heartbeat = 0.
            self.started = time.perf_counter()
            self.initialization_digest = None

        def on_fit_start(self, trainer, pl_module):
            actual = _state_content_sha256(pl_module)
            expected = _read(folder / "INITIALIZATION.json")["pre_fit_state_content_sha256"]
            self.initialization_digest = actual
            _json(folder / "NATIVE_FIT_INITIALIZATION.json", {
                "expected_pre_fit_state_content_sha256": expected,
                "observed_on_fit_start_state_content_sha256": actual,
                "loaded_initialization_preserved": actual == expected,
                "use_init_models": False})
            if actual != expected:
                raise BackendError("Native fit reset/changed the recorded initialized state before training")

        def _write(self, trainer, status):
            _json(folder / "training_audit.json", {
                "status": status, "actual_steps": int(trainer.global_step), "best_step": self.best_step,
                "best_monitor_mae": self.best, "max_steps": spec["max_steps"],
                "validation_checks": len(self.history), "history": self.history,
                "native_initialization_content_sha256": self.initialization_digest,
                "elapsed_seconds": time.perf_counter()-self.started,
                "stopping_reason": ("EARLY_STOPPING" if trainer.should_stop and trainer.global_step < spec["max_steps"]
                                    else "CAP_REACHED" if trainer.global_step >= spec["max_steps"] else status),
                "checkpoint_continuation_supported": False,
                "interrupted_fit_policy": "RESTART_IN_NEW_ATTEMPT_WITH_ORIGINAL_INITIALIZATION"})

        def on_train_batch_end(self, trainer, pl_module, outputs, batch, batch_idx):
            loss = outputs.get("loss") if isinstance(outputs, Mapping) else outputs
            if loss is not None and torch.is_tensor(loss) and not torch.isfinite(loss).all():
                raise FloatingPointError("Non-finite training loss")
            now = time.perf_counter()
            if now-self.last_heartbeat >= 15:
                self._write(trainer, "RUNNING")
                print(f"[fit] {spec['model']}/{spec['method']} seed={spec['seed']} step={trainer.global_step}/{spec['max_steps']}", flush=True)
                self.last_heartbeat = now

        def on_validation_end(self, trainer, pl_module):
            if trainer.sanity_checking:
                return
            metrics = trainer.callback_metrics
            value = None
            for key in ["ptl/val_loss", "valid_loss", "val_loss", "valid_loss_epoch"]:
                if key in metrics:
                    x = metrics[key]
                    value = float(x.detach().cpu().item() if hasattr(x, "detach") else x)
                    break
            if value is None or not math.isfinite(value):
                raise BackendError("Monitor loss absent/non-finite; best checkpoint cannot be selected")
            step = int(trainer.global_step)
            lr = float(trainer.optimizers[0].param_groups[0]["lr"])
            self.history.append({"step": step, "monitor_mae_native": value, "learning_rate": lr})
            if self.best is None or value < self.best:
                self.best = value
                self.best_step = step
                _state_save(pl_module, folder / "best_state.pt")
            self._write(trainer, "RUNNING")

        def on_fit_end(self, trainer, pl_module):
            if not (folder / "best_state.pt").exists():
                raise BackendError("No finite monitor checkpoint; final weights are not substituted as best")
            self._write(trainer, "COMPLETE")
    return AuditBest()


def _frame(ids, values, start):
    ids = [str(x) for x in ids]
    values = np.asarray(values)
    dates = pd.date_range(start, periods=values.shape[1], freq="h")
    return pd.DataFrame({"unique_id": np.repeat(ids, len(dates)),
                         "ds": np.tile(dates.values, len(ids)),
                         "y": values.reshape(-1), "available_mask": np.ones(values.size, dtype=np.float32)})


def fit_job(job_dir, spec, ids, values, valid_mask, train_hours, global_job_dir=None):
    """Fit raw-kW TRAIN plus MONITOR data, then export exactly the best weights.

    The caller must supply a fresh attempt directory. No DEV/RESERVED arrays
    enter this function. `train_hours` splits each complete row in the panel.
    """
    runtime = runtime_info()
    import torch
    from neuralforecast import NeuralForecast
    folder = Path(job_dir)
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "FIT_COMPLETE.json").exists() or (folder / "training_audit.json").exists():
        raise BackendError("Fit attempt already exists; root must verify completed reuse or preserve it and create a new attempt. No weight-only continuation.")
    ids = [str(x) for x in ids]
    data = np.asarray(values, dtype=np.float32)
    mask = np.asarray(valid_mask, dtype=bool)
    if data.ndim != 2 or data.shape != mask.shape or data.shape[0] != len(ids) or len(set(ids)) != len(ids):
        raise BackendError("TRAIN/MONITOR input shape or ID contract invalid")
    if not mask.all() or not np.isfinite(data).all() or (data < 0).any():
        raise BackendError("This accepted VEA fit path requires complete valid TRAIN/MONITOR histories; invalid values are never imputed")
    s = resolve_spec(spec, len(ids))
    monitor_hours = data.shape[1]-int(train_hours)
    if int(train_hours) < int(s["history"])+int(s["horizon"]) or monitor_hours < int(s["horizon"]):
        raise BackendError("Insufficient TRAIN or MONITOR time span")
    _json(folder / "effective_spec.json", s)
    _json(folder / "series_ids.json", ids)
    _json(folder / "runtime.json", runtime)
    best = _training_callback(folder, s)
    model, constructor = _build(s, len(ids), [best])
    transfer = {"method": s["method"], "compatible": True, "transferred_parameter_fraction": 0.}
    if s["method"] in {"full_ft", "l2sp"}:
        if global_job_dir is None:
            raise BackendError("FullFT/L2-SP requires same-sample same-model same-seed Global artifact")
        g = Path(global_job_dir)
        gm = _read(g / "FIT_COMPLETE.json")
        gs = _read(g / "effective_spec.json")
        if gm.get("status") != "COMPLETE" or gs["model"] != s["model"] or gs["seed"] != s["seed"]:
            raise BackendError("Global lineage/model/seed mismatch")
        for key in ["history", "horizon", "architecture", "sample", "data_signature", "experiment_signature"]:
            if key in gs and key in s and gs[key] != s[key]:
                raise BackendError(f"Global lineage mismatch: {key}")
        source_path = g / "model_state.pt"
        if file_sha256(source_path) != gm["state_sha256"]:
            raise BackendError("Global state hash changed")
        source = torch.load(source_path, map_location="cpu", weights_only=True)
        compatible, transfer = _compatibility(model, source, s["model"] in SERIES_DEPENDENT,
                                             float(s["minimum_transfer_fraction"]))
        transfer["global_state_sha256"] = gm["state_sha256"]
        if not transfer["compatible"]:
            _json(folder / "transfer_audit.json", transfer)
            result = {"status": "FALLBACK_GLOBAL", "model": s["model"], "method": s["method"],
                      "seed": s["seed"], "actual_steps": 0, "best_step": None, "cap_hit": False,
                      "max_steps": s["max_steps"], "n_training_sites": 0,
                      "intended_local_sites": len(ids),
                      "fit_seconds": 0., "local_fit_success": False, "transfer": transfer,
                      "global_state_sha256": gm["state_sha256"], "state_path": None, "state_sha256": None}
            _json(folder / "FIT_COMPLETE.json", result)
            return result
        model.load_state_dict(compatible, strict=False)
        if s["method"] == "l2sp":
            names = dict(model.named_parameters())
            transfer["l2sp"] = _install_l2sp(model, {k: v for k, v in compatible.items() if k in names}, s["alpha"])
    _json(folder / "constructor_audit.json", constructor)
    _json(folder / "transfer_audit.json", transfer)
    _install_device_transfer(model)
    _json(folder / "INITIALIZATION.json", {
        "method": s["method"], "pre_fit_state_content_sha256": _state_content_sha256(model),
        "global_state_sha256": transfer.get("global_state_sha256"),
        "transferred_parameter_fraction": transfer.get("transferred_parameter_fraction", 0.),
        "random_initialization": s["method"] in {"global", "scratch"},
        "native_use_init_models": False})
    nf = NeuralForecast(models=[model], freq="h")
    train_df = _frame(ids, data, s.get("data_start", "2016-01-01"))
    started = time.perf_counter()
    if torch.cuda.is_available() and s["accelerator"] == "gpu":
        torch.cuda.reset_peak_memory_stats()
    nf.fit(df=train_df, val_size=monitor_hours, verbose=False, use_init_models=False)
    fit_seconds = time.perf_counter()-started
    if not (folder / "best_state.pt").exists():
        raise BackendError("Best monitor checkpoint missing")
    state = torch.load(folder / "best_state.pt", map_location="cpu", weights_only=True)
    nf.models[0].load_state_dict(state, strict=True)
    saved = _state_save(nf.models[0], folder / "model_state.pt")
    audit = _read(folder / "training_audit.json")
    history = audit["history"]
    losses = [x["monitor_mae_native"] for x in history]
    tail = losses[-min(5, len(losses)):]
    late = ((tail[0]-min(tail))/abs(tail[0])) if tail and tail[0] != 0 else 0.
    result = {"status": "COMPLETE", "model": s["model"], "method": s["method"], "seed": s["seed"],
              "local_fit_success": s["method"] != "global", "actual_steps": audit["actual_steps"],
              "best_step": audit["best_step"], "best_monitor_mae": audit["best_monitor_mae"],
              "max_steps": s["max_steps"], "cap_hit": audit["actual_steps"] >= s["max_steps"],
              "stopping_reason": audit["stopping_reason"], "validation_checks": len(history),
              "last_five_checks_relative_improvement": late,
              "best_in_final_10_percent_of_cap": bool(audit["best_step"] >= .9*s["max_steps"]),
              "fit_seconds": fit_seconds, "transfer": transfer, "state_path": "model_state.pt",
              "state_sha256": saved["sha256"], "n_training_sites": len(ids),
              "train_hours": int(train_hours), "monitor_hours": monitor_hours,
              "actual_learning_rate": s["actual_learning_rate"], "scheduler": constructor["scheduler"],
              "cuda_peak_allocated_bytes": int(torch.cuda.max_memory_allocated()) if s["accelerator"] == "gpu" else None,
              "best_restored": True, "continuation": False,
              "interrupted_fit_policy": "RESTART_NEW_ATTEMPT_NOT_CONTINUATION"}
    _json(folder / "FIT_COMPLETE.json", result)
    del nf, model, train_df
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return result


def _fitted_wrapper(model):
    from neuralforecast import NeuralForecast
    nf = NeuralForecast(models=[model], freq="h")
    # Identical neutral fitted metadata to the audited Stage08 external-state
    # wrapper. Explicit history df is always provided to public predict().
    nf.scalers_ = {}
    nf.static_scalers_ = {}
    nf.dataset = None
    nf.uids = None
    nf.last_dates = None
    nf.ds = None
    nf.id_col = "unique_id"
    nf.time_col = "ds"
    nf.target_col = "y"
    nf.prediction_intervals = None
    nf._fitted = True
    return nf


def predict_windows(job_dir, spec, ids, histories, origins=None):
    """Predict [origin,site,horizon] using only explicit valid input histories.

    No future targets or target masks enter native NF. Whole-panel history
    eligibility is precomputed upstream for the shared all-model comparison.
    Each timestamp and ID must match the exact requested output; no cutoff
    shifts, inner joins, imputations or dropped unsuccessful IDs are allowed.
    """
    runtime_info()
    import torch
    folder = Path(job_dir)
    fitted = _read(folder / "FIT_COMPLETE.json")
    if fitted.get("status") != "COMPLETE":
        raise BackendError("Fallback must use upstream Global predictions; it is not a fitted local model")
    saved_spec = _read(folder / "effective_spec.json")
    trained_ids = [str(x) for x in _read(folder / "series_ids.json")]
    ids = [str(x) for x in ids]
    if len(ids) != len(set(ids)) or set(ids) != set(trained_ids):
        raise BackendError("Prediction series must equal fitted cohort exactly")
    for k in ["model", "seed", "method", "history", "horizon", "sample", "data_signature", "experiment_signature"]:
        if k in spec and k in saved_spec and spec[k] != saved_spec[k]:
            raise BackendError(f"Prediction lineage mismatch: {k}")
    p = folder / "model_state.pt"
    if file_sha256(p) != fitted["state_sha256"]:
        raise BackendError("Fitted state hash changed before prediction")
    h = np.asarray(histories, dtype=np.float32)
    if h.ndim != 3 or h.shape[1:] != (len(ids), int(saved_spec["history"])):
        raise BackendError(f"History shape invalid: {h.shape}")
    if not np.isfinite(h).all() or (h < 0).any():
        raise BackendError("Prediction histories must all be observed finite nonnegative; no implicit repair")
    horizon = int(saved_spec["horizon"])
    out = np.empty((len(h), len(ids), horizon), dtype=np.float32)
    if len(h) == 0:
        return out
    if origins is None:
        origins = [pd.Timestamp("2016-08-01") + pd.Timedelta(days=i) for i in range(len(h))]
    if len(origins) != len(h):
        raise BackendError("Origin count does not match histories")
    inference_spec = {**saved_spec, "accelerator": spec.get("accelerator", saved_spec["accelerator"]),
                      "num_threads": spec.get("num_threads", saved_spec["num_threads"])}
    model, _ = _build(inference_spec, len(ids), inference=True)
    model.load_state_dict(torch.load(p, map_location="cpu", weights_only=True), strict=True)
    _install_device_transfer(model)
    nf = _fitted_wrapper(model)
    started = time.perf_counter()
    for oi, origin in enumerate(origins):
        origin = pd.Timestamp(origin)
        if origin.tz is not None:
            raise BackendError("VEA uses the recorded nominal timezone-naive clock")
        start = origin - pd.Timedelta(hours=int(saved_spec["history"]))
        frame = _frame(ids, h[oi], start)
        prediction = nf.predict(df=frame, verbose=False)
        if not isinstance(prediction, pd.DataFrame):
            prediction = prediction.to_pandas()
        if "unique_id" not in prediction.columns:
            prediction = prediction.reset_index()
        candidates = [c for c in prediction.columns if c not in {"unique_id", "ds"}]
        if candidates != ["vea_prediction"]:
            raise BackendError(f"Unexpected prediction columns: {list(prediction.columns)}")
        prediction["unique_id"] = prediction["unique_id"].astype(str)
        prediction["ds"] = pd.to_datetime(prediction["ds"])
        if prediction.duplicated(["unique_id", "ds"]).any():
            raise BackendError("Duplicate prediction keys")
        expected = pd.MultiIndex.from_product([ids, pd.date_range(origin, periods=horizon, freq="h")], names=["unique_id", "ds"])
        result = prediction.set_index(["unique_id", "ds"])
        if len(result) != len(expected) or len(result.index.difference(expected)) or len(expected.difference(result.index)):
            raise BackendError("Native predicted IDs/times do not match exact requested future keys")
        array = result.reindex(expected)["vea_prediction"].to_numpy(dtype=np.float32).reshape(len(ids), horizon)
        if not np.isfinite(array).all():
            raise BackendError("Non-finite prediction; complete intended support is retained as failed")
        out[oi] = array
        if oi == 0 or (oi+1) % 7 == 0 or oi+1 == len(h):
            print(f"[predict] {saved_spec['model']}/{saved_spec['method']} {oi+1}/{len(h)} origins elapsed={time.perf_counter()-started:.1f}s", flush=True)
    _json(folder / "last_prediction_audit.json", {"origins": len(h), "sites": len(ids), "horizon": horizon,
          "seconds": time.perf_counter()-started, "input_unit": "kW", "output_unit": "kW",
          "target_values_supplied": False, "key_match": "EXACT", "native_window_scaling_inverse": True,
          "state_sha256": fitted["state_sha256"]})
    del nf, model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return out


def shape_preflight(spec, global_n, local_counts):
    runtime = runtime_info()
    import torch
    global_model, global_audit = _build({**spec, "method": "global"}, int(global_n), inference=True)
    source = global_model.state_dict()
    source_shapes = {k: list(v.shape) for k, v in source.items()}
    rows = []
    for ci, n in enumerate(local_counts):
        local, constructor = _build({**spec, "method": "full_ft"}, int(n), inference=True)
        _, transfer = _compatibility(local, source, spec["model"] in SERIES_DEPENDENT,
                                      float(spec.get("minimum_transfer_fraction", .5)))
        rows.append({"cluster": ci, "n_training_sites": int(n), "small_cluster_warning": n < 20,
                     "hard_minimum_sites": None, "constructor": constructor, "transfer": transfer,
                     "disposition": "FIT_ALLOWED" if transfer["compatible"] else "GLOBAL_FALLBACK_FOR_FT_AND_L2SP",
                     "scratch_disposition": "FIT_ALLOWED", "target_state_shapes": {k: list(v.shape) for k, v in local.state_dict().items()}})
        del local
        gc.collect()
    result = {"status": "COMPLETE", "runtime": runtime, "model": spec["model"], "global_n": int(global_n),
              "global_constructor": global_audit, "global_state_shapes": source_shapes, "locals": rows,
              "training_performed": False, "forecast_performance_inferred": False}
    del global_model, source
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return result


def self_test(outdir, device="cpu"):
    """Actual tiny native-runtime validation; synthetic data never count as VEA."""
    folder = Path(outdir)
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "SELFTEST.json").exists():
        raise BackendError("Self-test result exists; use a new directory or verify the completed receipt")
    started = time.perf_counter()
    result = {"schema": "VEA_BACKEND_SELFTEST_V2", "kind": "SYNTHETIC_NOT_VEA_SCIENTIFIC_RESULT",
              "device": device, "status": "RUNNING", "checks": []}
    _json(folder / "SELFTEST.json", result)
    try:
        result["runtime"] = runtime_info()
        import torch
        class Toy(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.a = torch.nn.Parameter(torch.tensor([2., 4.], dtype=torch.float64))
                self.b = torch.nn.Parameter(torch.tensor([3.], dtype=torch.float64))
            def training_step(self, batch, batch_idx):
                return self.a.sum()*0 + self.b.sum()*0 + 2.
            def log(self, *args, **kwargs):
                pass
        toy = Toy()
        anchors = {"a": torch.tensor([1., 3.], dtype=torch.float64), "b": torch.tensor([2.], dtype=torch.float64)}
        _install_l2sp(toy, anchors, alpha=2.)
        loss = toy.training_step({}, 0)
        expected_loss = 2. + 2.*(.5*(1./(5.+1e-8)+1./(4.+1e-8)))
        if abs(float(loss.detach())-expected_loss) > 1e-12:
            raise BackendError("L2-SP exact tensor-wise anchor normalization test failed")
        loss.backward()
        if not torch.allclose(toy.a.grad, torch.full((2,), 1./(5.+1e-8), dtype=torch.float64), atol=1e-12, rtol=0):
            raise BackendError("L2-SP multi-element tensor gradient incorrect")
        if not torch.allclose(toy.b.grad, torch.tensor([2./(4.+1e-8)], dtype=torch.float64), atol=1e-12, rtol=0):
            raise BackendError("L2-SP tensor-equal weighting gradient incorrect")
        if set(toy.state_dict()) != {"a", "b"}:
            raise BackendError("L2-SP anchors leaked into model state")
        result["checks"].append({"check": "exact_L2SP_loss_gradient_and_anchor_storage", "passed": True,
                                  "actual_loss": float(loss.detach()), "expected_loss": expected_loss})
        n, train_t, monitor_t = 4, 240, 48
        ts = np.arange(train_t+monitor_t, dtype=float)
        values = np.stack([20.+3*i+np.sin(ts/24*2*np.pi)*2+ts*.002 for i in range(n)]).astype(np.float32)
        ids = ["TEST_A", "TEST_B", "TEST_C", "TEST_D"]
        specs = {}
        for name in MODELS:
            spec = dict(model=name, seed=42, method="global", history=168, horizon=24, max_steps=2,
                        val_check_steps=1, patience=2, accelerator=device, batch_size=4, valid_batch_size=4,
                        windows_batch_size=2, inference_windows_batch_size=4, num_threads=2,
                        sample="SYNTHETIC_SELFTEST", data_signature="SYNTHETIC", experiment_signature="SYNTHETIC")
            specs[name] = spec
            job = folder / name / "global"
            meta = fit_job(job, spec, ids, values, np.ones_like(values, dtype=bool), train_t)
            history = values[:, -168:][None, :, :]
            pred1 = predict_windows(job, spec, ids, history)
            pred2 = predict_windows(job, spec, ids, history)
            diff = float(np.max(np.abs(pred1-pred2)))
            if diff > 1e-5 or pred1.shape != (1, n, 24) or not np.isfinite(pred1).all():
                raise BackendError(f"{name} save/reload prediction equality failed: {diff}")
            result["checks"].append({"model": name, "native_fit": True, "reload_max_abs_difference": diff,
                                     "prediction_shape": list(pred1.shape), "best_restored": meta["best_restored"], "passed": True})
            if name == "dlinear":
                affine = predict_windows(job, spec, ids, history*3.+17.)
                affine_error = float(np.max(np.abs(affine-(pred1*3.+17.))))
                if affine_error > .005:
                    raise BackendError(f"Native robust-scaler kW inverse/affine consistency failed: {affine_error}")
                zero = predict_windows(job, spec, ids, np.zeros_like(history))
                if not np.isfinite(zero).all():
                    raise BackendError("All-zero observed history produced non-finite predictions")
                result["checks"].append({"check": "native_kW_inverse_affine_and_zero_history",
                                          "affine_max_absolute_error_kw": affine_error,
                                          "zero_history_all_finite": True, "passed": True})
            _json(folder / "SELFTEST.json", result)
        for method in ["scratch", "full_ft", "l2sp"]:
            spec = {**specs["dlinear"], "method": method, "alpha": .0001}
            local = folder / "dlinear" / method
            meta = fit_job(local, spec, ids[:2], values[:2], np.ones_like(values[:2], dtype=bool), train_t,
                           folder / "dlinear" / "global" if method != "scratch" else None)
            pred = predict_windows(local, spec, ids[:2], values[:2, -168:][None, :, :])
            result["checks"].append({"model": "dlinear", "method": method, "status": meta["status"],
                                     "finite_predictions": bool(np.isfinite(pred).all()), "passed": True})
        result.update(status="PASS", elapsed_seconds=time.perf_counter()-started,
                      scientific_VEA_jobs=0, synthetic_native_fit_jobs=11,
                      untested_scope="Windows/GPU when device=cpu; long runs; actual VEA arrays; exact partial-job continuation unsupported")
    except BaseException as exc:
        result.update(status="FAIL", error_type=type(exc).__name__, error=str(exc),
                      traceback=traceback.format_exc(), elapsed_seconds=time.perf_counter()-started,
                      scientific_VEA_jobs=0)
        _json(folder / "SELFTEST.json", result)
        raise
    _json(folder / "SELFTEST.json", result)
    return result

