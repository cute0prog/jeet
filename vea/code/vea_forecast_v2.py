"""VEA K5 V2 staged forecast runner. Master approval 2026-12-05.

No implicit RESERVED evaluation. Immutable experiment specs, verified completed
job reuse, preserved fresh attempts after interruption, compact honest exports.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
import zipfile

import numpy as np

from vea_forecast_data_v2 import (Population, POPULATION_RUN, POPULATION_SIGNATURE,
    POPULATION_MANIFEST_SHA256, SAMPLE_COUNTS, SPLITS, sha256, read_json, safe_child)
import vea_forecast_backend_v2 as backend
import vea_forecast_science_v2 as science

VERSION = "2.0.0"
OWNER = "VEA_FORECAST_V2"
MODELS = list(backend.MODELS)
SEEDS = [42, 123, 777]
METHODS = ["global", "scratch", "full_ft_raw", "full_ft_fixed", "full_ft_hierarchical",
           "l2sp_raw", "l2sp_fixed", "l2sp_hierarchical", "seasonal_naive24h", "seasonal_naive168h"]
TERMINAL_OK = {"COMPLETE", "FALLBACK_GLOBAL"}


class ForecastError(RuntimeError):
    pass


def utc():
    return datetime.now(timezone.utc).isoformat()


def canonical(obj):
    return json.dumps(science.json_safe(obj), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def object_sha(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def dump_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp." + uuid.uuid4().hex)
    tmp.write_text(json.dumps(science.json_safe(obj), ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    os.replace(tmp, p)


def dump_csv(path, rows, fieldnames=None):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    names = list(fieldnames or dict.fromkeys(k for r in rows for k in r))
    tmp = p.with_name(p.name + ".tmp." + uuid.uuid4().hex)
    op = gzip.open if p.name.endswith(".gz") else open
    with op(tmp, "wt", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=names, extrasaction="raise")
        w.writeheader()
        for row in rows:
            w.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k,v in science.json_safe(row).items()})
    os.replace(tmp, p)


def save_npz(path, **values):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name+".tmp."+uuid.uuid4().hex)
    with tmp.open("wb") as f:
        np.savez_compressed(f, **values)
    os.replace(tmp,p)


def code_identity():
    return {p.name: sha256(p) for p in sorted(Path(__file__).parent.glob("vea_forecast*_v2.py"))}


def git_state(root):
    out = {}
    for key, command in [("commit",["rev-parse","HEAD"]), ("status",["status","--porcelain"]), ("origin",["remote","get-url","origin"])]:
        try:
            p = subprocess.run(["git","-C",str(root)]+command, capture_output=True,text=True,timeout=15,check=False)
            out[key] = p.stdout.strip() if p.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            out[key] = None
    return out


def runtime(require=True):
    r = backend.runtime_info(require_pinned=require)
    r["hostname"] = socket.gethostname()
    if require:
        import torch
        r["gpu_total_memory_bytes"] = int(torch.cuda.get_device_properties(0).total_memory) if torch.cuda.is_available() else None
        if torch.cuda.is_available():
            a = torch.arange(16,device="cuda",dtype=torch.float32)
            if float((a*a).sum().cpu()) != 1240.0:
                raise ForecastError("Small CUDA arithmetic failed")
            r["cuda_arithmetic"] = "PASS"
    return r


def runtime_key(r):
    return {"python_major_minor": ".".join(r["python"].split(".")[:2]), "packages": r["packages"],
            "neuralforecast_source_files": r.get("neuralforecast_source_files",[])}


def accelerator(choice):
    import torch
    if choice == "cuda" or choice == "auto" and torch.cuda.is_available():
        if not torch.cuda.is_available():
            raise ForecastError("CUDA requested but unavailable")
        return "gpu"
    return "cpu"


def new_run(root, stage):
    token = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"_"+uuid.uuid4().hex[:8]
    p = root / "vea/results/forecast_v2" / ("VEA_FORECAST_"+stage.upper()+"_"+token)
    p.mkdir(parents=True, exist_ok=False)
    record_console_reference(p,root)
    print("RESULT DIRECTORY: "+str(p),flush=True)
    return p


def record_console_reference(folder,root):
    value=os.environ.get("VEA_FORECAST_CONSOLE_LOG")
    if not value: return
    path=Path(value).resolve()
    allowed=(root/".local/forecast_console").resolve()
    if not path.is_relative_to(allowed):
        raise ForecastError("Console reference is outside this workspace's forecast log directory")
    target=folder/"CONSOLE_LOG_REFERENCES.json"
    records=read_json(target) if target.exists() else []
    item={"source_path":str(path),"recorded_utc":utc()}
    if not any(r["source_path"]==item["source_path"] for r in records):
        records.append(item);dump_json(target,records)


@contextmanager
def workspace_lock(root, action, run=None):
    marker = root / ".local/vea-active-run.json"
    marker.parent.mkdir(parents=True,exist_ok=True)
    token = uuid.uuid4().hex
    record = {"owner":OWNER,"token":token,"pid":os.getpid(),"hostname":socket.gethostname(),
              "started_utc":utc(),"action":action,"result_directory":str(run) if run else None}
    try:
        with marker.open("x",encoding="utf-8") as f: json.dump(record,f,indent=2)
    except FileExistsError:
        raise ForecastError(f"Active/unknown workspace marker exists: {marker}. Use Status; Unlock verifies a dead local process and archives only this runner's marker.")
    try:
        yield
    finally:
        try:
            if read_json(marker).get("token") == token: marker.unlink()
        except (OSError, ValueError):
            print("Could not release marker; inspect "+str(marker),flush=True)


def unlock(root):
    marker = root / ".local/vea-active-run.json"
    if not marker.exists():
        print("No active marker. Nothing to unlock."); return
    r = read_json(marker)
    if r.get("owner") != OWNER or r.get("hostname") != socket.gethostname():
        raise ForecastError("Cannot establish a dead local VEA forecast process; foreign/unknown marker preserved")
    import psutil
    if psutil.pid_exists(int(r["pid"])):
        raise ForecastError("Recorded process still exists; marker preserved")
    dst = root / ".local/forecast_stale_markers" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"_"+uuid.uuid4().hex[:8]+".json")
    dst.parent.mkdir(parents=True,exist_ok=True)
    os.replace(marker,dst)
    print("Archived dead-process marker: "+str(dst))


@contextmanager
def heartbeat(message):
    stop=threading.Event();start=time.monotonic()
    def pulse():
        while not stop.wait(20): print(f"[working] {message}; elapsed={time.monotonic()-start:.1f}s",flush=True)
    t=threading.Thread(target=pulse,daemon=True);t.start()
    try: yield
    finally: stop.set();t.join(timeout=1)


def load_config(path):
    c = read_json(path)
    if c.get("schema") != "JEET_R1_VEA_FORECAST_CONFIG_V2":
        raise ForecastError("Unsupported forecast config schema")
    if c.get("models") != MODELS or c.get("main_seeds") != SEEDS:
        raise ForecastError("Main contract requires all eight models and seeds 42/123/777")
    if set(c.get("model_settings",{})) != set(MODELS):
        raise ForecastError("Model settings must explicitly cover all eight models")
    for m,s in c["model_settings"].items():
        if min(int(s["global_cap"]),int(s["local_cap"])) < 1 or float(s["alpha"]) < 0:
            raise ForecastError("Invalid concrete model budget: "+m)
    return c


def job_register(models,seeds,clusters,sample):
    rows=[]
    for model in models:
        for seed in seeds:
            rows.append({"job_id":f"{model}__s{seed}__global","model":model,"seed":seed,"method":"global","cluster":None,"n_training_sites":int(sample[1:])})
            for cluster in clusters:
                for method in ("scratch","full_ft","l2sp"):
                    rows.append({"job_id":f"{model}__s{seed}__c{cluster}__{method}","model":model,"seed":seed,"method":method,"cluster":cluster,"n_training_sites":SAMPLE_COUNTS[sample][cluster]})
    return rows


def create_experiment(root, pop, cfg, config_path, stage, device, sample="S300",budget=None,reason=""):
    r=runtime()
    models = ["dlinear"] if stage == "scout" else MODELS
    seeds=SEEDS if stage == "main" else [42]
    clusters=[1] if stage == "smoke" else list(range(5))
    if stage in ("smoke","scout") and sample != "S300":
        raise ForecastError("Technical smoke/scout must use the frozen S300 sample")
    settings=json.loads(json.dumps(cfg["model_settings"]))
    if stage in ("smoke","scout"):
        for s in settings.values():
            s["global_cap"] = 50 if stage == "smoke" else 1000
            s["local_cap"] = 20 if stage == "smoke" else 300
    s=pop.sample(sample)
    data={"schema":"JEET_VEA_FROZEN_RUN_V2","tool_version":VERSION,"stage":stage,"sample":sample,
          "models":models,"seeds":seeds,"clusters":clusters,"history":168,"horizon":24,"origin_stride":24,
          "unit":"kW","partition":"spectral_nn_k05","cluster_seed":42,
          "population_manifest_sha256":POPULATION_MANIFEST_SHA256,"population_signature":POPULATION_SIGNATURE,
          "site_ids":s["ids"],"site_clusters":s["clusters"].tolist(),"weights":s["weights"].tolist(),
          "model_settings":settings,"training_policy":cfg["training_policy"],
          "mask_policy":cfg["mask_policy"],"short_dev":stage == "smoke",
          "source_hashes":code_identity(),"config_sha256":sha256(config_path),"runtime_contract":runtime_key(r),
          "device_policy":device,"default_accelerator":accelerator(device),"methods":METHODS,
          "scientific_performance_evidence":stage == "main","restart_policy":"NEW_ATTEMPT_FROM_ORIGINAL_INITIALIZATION",
          "exact_training_continuation_supported":False,"created_utc":utc(),"development_change_reason":reason,
          "budget_report":budget,"jobs":job_register(models,seeds,clusters,sample)}
    data["experiment_signature"]=object_sha(data)
    folder=new_run(root,stage)
    dump_json(folder/"RUN_CONTRACT.json",data)
    dump_json(folder/"RUN_CONTRACT_IDENTITY.json",{"sha256":sha256(folder/"RUN_CONTRACT.json"),"experiment_signature":data["experiment_signature"]})
    dump_json(folder/"CONFIG_SNAPSHOT.json",cfg)
    dump_json(folder/"DATA_PROVENANCE.json",pop.provenance)
    dump_json(folder/"CREATION_RUNTIME.json",r)
    dump_json(folder/"CREATION_GIT.json",git_state(root))
    if budget: dump_json(folder/"BUDGET_REPORT.json",budget)
    for role in ("MONITOR","DEV","RESERVED"):
        keys=pop.keys(sample,role,short_dev=data["short_dev"])
        save_npz(folder/"keys"/(role+"_keys.npz"),origins=keys["origins"],valid=keys["valid"],
                 history_ok=keys["history_ok"],target_ok=keys["target_ok"],panel_history_ok=keys["panel_history_ok"],site_ids=np.asarray(keys["ids"]))
        dump_json(folder/"keys"/(role+"_support.json"),keys["summary"])
    support=[]
    for role in ("MONITOR","DEV","RESERVED"):
        k=pop.keys(sample,role,short_dev=data["short_dev"])
        for i,site in enumerate(k["ids"]):
            support.append({"split":role,"site_id":site,"cluster":int(k["clusters"][i]),"candidate_origins":len(k["origins"]),
              "invalid_history":int((~k["history_ok"][:,i]).sum()),"invalid_target":int((~k["target_ok"][:,i]).sum()),
              "base_valid":int(k["base_valid"][:,i].sum()),"panel_history_extra_excluded":int((k["base_valid"][:,i]&~k["valid"][:,i]).sum()),
              "common_valid":int(k["valid"][:,i].sum()),"targets_used_for_prediction_or_error":False})
    dump_csv(folder/"QUALITY_SUPPORT.csv",support)
    input_files=[folder/"CONFIG_SNAPSHOT.json",folder/"DATA_PROVENANCE.json",folder/"QUALITY_SUPPORT.csv"]+sorted((folder/"keys").glob("*"))
    dump_json(folder/"INPUT_AND_KEYS_MANIFEST.json",{"files":[artifact_record(p,folder) for p in input_files]})
    ident=read_json(folder/"RUN_CONTRACT_IDENTITY.json")
    ident["input_and_keys_manifest_sha256"]=sha256(folder/"INPUT_AND_KEYS_MANIFEST.json")
    dump_json(folder/"RUN_CONTRACT_IDENTITY.json",ident)
    refresh(folder,data)
    return folder,data


def read_contract(folder, *, verify_source=True, require_runtime=False):
    folder=Path(folder).resolve()
    c=read_json(folder/"RUN_CONTRACT.json")
    ident=read_json(folder/"RUN_CONTRACT_IDENTITY.json")
    if sha256(folder/"RUN_CONTRACT.json") != ident["sha256"]:
        raise ForecastError("Frozen run manifest was modified; preserve it and create a reasoned new development version")
    base={k:v for k,v in c.items() if k != "experiment_signature"}
    if object_sha(base) != c["experiment_signature"] or ident["experiment_signature"] != c["experiment_signature"]:
        raise ForecastError("Frozen experiment signature mismatch")
    if sha256(folder/"INPUT_AND_KEYS_MANIFEST.json")!=ident.get("input_and_keys_manifest_sha256"):
        raise ForecastError("Frozen input/key manifest changed")
    verify_artifacts(folder,read_json(folder/"INPUT_AND_KEYS_MANIFEST.json")["files"])
    if c["population_manifest_sha256"] != POPULATION_MANIFEST_SHA256 or c["population_signature"] != POPULATION_SIGNATURE:
        raise ForecastError("Wrong accepted population")
    if verify_source and c["source_hashes"] != code_identity():
        raise ForecastError("Source changed since run freeze. Do not mix jobs; create an explicitly versioned development run")
    if require_runtime and runtime_key(runtime()) != c["runtime_contract"]:
        raise ForecastError("Runtime packages/Python major.minor differ from frozen run; restore recorded environment before reuse")
    return c


def artifact_record(path, root):
    return {"path":Path(path).relative_to(root).as_posix(),"size":Path(path).stat().st_size,"sha256":sha256(path)}


def verify_artifacts(root, records):
    for r in records:
        p=safe_child(root,r["path"])
        if p.stat().st_size != r["size"] or sha256(p) != r["sha256"]:
            raise ForecastError("Changed/missing completed artifact: "+r["path"])


def completed(folder,job,c,verify=True):
    p=folder/"jobs"/job["job_id"]/"DONE.json"
    if not p.exists(): return None
    d=read_json(p)
    if d["experiment_signature"] != c["experiment_signature"] or d["job"] != job or d["status"] not in TERMINAL_OK:
        raise ForecastError("Completed job identity mismatch: "+job["job_id"])
    if verify: verify_artifacts(folder,d["artifacts"])
    return d


def refresh(folder,c):
    rows=[]
    for job in c["jobs"]:
        path=folder/"jobs"/job["job_id"]
        state=read_json(path/"STATUS.json") if (path/"STATUS.json").exists() else {"status":"PENDING"}
        d=completed(folder,job,c,verify=False)
        info=d.get("fit",{}) if d else state.get("fit",{})
        rows.append({**job,"status":d["status"] if d else state["status"],"attempt":d.get("attempt") if d else state.get("attempt"),
          "actual_steps":info.get("actual_steps"),"best_step":info.get("best_step"),"max_steps":info.get("max_steps"),
          "cap_hit":info.get("cap_hit"),"fit_seconds":info.get("fit_seconds"),"prediction_seconds":d.get("prediction_seconds") if d else None,
          "local_fit_success":info.get("local_fit_success"),"transfer_fraction":info.get("transfer",{}).get("transferred_parameter_fraction"),
          "reason":state.get("error"),"best_monitor_mae":info.get("best_monitor_mae"),
          "last_five_checks_relative_improvement":info.get("last_five_checks_relative_improvement"),
          "peak_memory_bytes":info.get("cuda_peak_allocated_bytes")})
    counts=Counter(r["status"] for r in rows)
    all_done=sum(counts[s] for s in TERMINAL_OK)==len(rows)
    state={"schema":"JEET_VEA_FORECAST_STATE_V2","run_id":folder.name,"stage":c["stage"],"sample":c["sample"],
      "expected_states":len(rows),"counts":dict(counts),"all_training_and_dev_jobs_complete":all_done,
      "dev_calibration_complete":(folder/"DEV_COMPLETE.json").exists(),
      "reserved_evaluation_started":(folder/"RESERVED_STARTED.json").exists(),
      "reserved_complete":(folder/"RESERVED_COMPLETE.json").exists(),
      "status":"RESERVED_COMPLETE" if (folder/"RESERVED_COMPLETE.json").exists() else "DEV_COMPLETE" if (folder/"DEV_COMPLETE.json").exists() else "TRAIN_DEV_COMPLETE" if all_done else "IN_PROGRESS",
      "updated_utc":utc(),"experiment_signature":c["experiment_signature"],
      "technical_only":c["stage"] != "main","fallback_is_not_successful_local_fit":True}
    dump_csv(folder/"JOB_REGISTER.csv",rows)
    dump_json(folder/"STATE.json",state)
    return state


def job_spec(c,job,device=None):
    setting=c["model_settings"][job["model"]]
    policy=c["training_policy"]
    method=job["method"]
    spec={**policy,**setting.get("backend_options",{}),"model":job["model"],"seed":job["seed"],"method":method,
      "max_steps":setting["global_cap"] if method=="global" else setting["local_cap"],"alpha":setting["alpha"],
      "history":168,"horizon":24,"base_learning_rate":setting["base_learning_rate"],
      "learning_rate_multiplier":.2 if method in ("full_ft","l2sp") else 1.,
      "val_check_steps":200 if method=="global" else 100,"patience":6 if method=="global" else 8,
      "accelerator":accelerator(device or c["device_policy"]),"devices":1,"precision":"32-true",
      "sample":c["sample"],"data_signature":POPULATION_SIGNATURE,"experiment_signature":c["experiment_signature"],
      "architecture_overrides":setting.get("architecture_overrides",{}),"data_start":"2016-01-01"}
    return spec


def expected_keys(pop,c,role):
    return pop.keys(c["sample"],role,short_dev=c["short_dev"])


def verify_keys(folder,pop,c,role):
    keys=expected_keys(pop,c,role)
    saved=read_json(folder/"keys"/(role+"_support.json"))
    if saved != keys["summary"]:
        raise ForecastError("Common-key definition changed: "+role)
    with np.load(folder/"keys"/(role+"_keys.npz"),allow_pickle=False) as f:
        for field in ("origins","valid","history_ok","target_ok","panel_history_ok"):
            if not np.array_equal(f[field],keys[field]): raise ForecastError("Frozen key array changed: "+field)
        if f["site_ids"].tolist()!=keys["ids"]: raise ForecastError("Frozen key ID order changed")
    return keys


def prediction_path(folder, job, role):
    return folder/"predictions"/role/(job["job_id"]+".npz")


def load_prediction(folder,job,c,role):
    path=prediction_path(folder,job,role)
    with np.load(path,allow_pickle=False) as f:
        if str(f["experiment_signature"].item()) != c["experiment_signature"]:
            raise ForecastError("Prediction experiment signature mismatch")
        return f["prediction_kw"].astype(np.float64),f["site_ids"].tolist(),f["origins"].copy()


def global_job(c,job):
    return next(j for j in c["jobs"] if j["model"]==job["model"] and j["seed"]==job["seed"] and j["method"]=="global")


def predict_one(folder,pop,c,job,attempt,fit,role,keys,device=None):
    start=time.monotonic()
    good,hist,keep=pop.histories(c["sample"],keys,job["cluster"])
    ids=[x for x,k in zip(keys["ids"],keep) if k]
    if fit["status"]=="FALLBACK_GLOBAL":
        gj=global_job(c,job)
        gp,gids,gorig=load_prediction(folder,gj,c,role)
        if gids!=keys["ids"] or not np.array_equal(gorig,keys["origins"]): raise ForecastError("Global fallback key mismatch")
        prediction=gp[:,keep,:].copy()
    else:
        prediction=np.full((len(keys["origins"]),len(ids),24),np.nan,dtype=np.float64)
        if len(good):
            predicted=backend.predict_windows(attempt,job_spec(c,job,device),ids,hist,origins=keys["datetimes"][good])
            if predicted.shape != (len(good),len(ids),24): raise ForecastError("Backend returned wrong complete prediction shape")
            prediction[good]=predicted
    if not np.isfinite(prediction[keys["valid"][:,keep]]).all():
        raise ForecastError("Nonfinite prediction on predeclared common keys; failed support is not dropped")
    path=prediction_path(folder,job,role)
    save_npz(path,prediction_kw=prediction,site_ids=np.array(ids),origins=keys["origins"],
             common_valid=keys["valid"][:,keep],experiment_signature=np.array(c["experiment_signature"]))
    return {"seconds":time.monotonic()-start,"path":path,"ids":ids}


def execute_jobs(folder,pop,c,args):
    if (folder/"RESERVED_STARTED.json").exists():
        raise ForecastError("RESERVED already started: development training/specification changes are closed")
    verify_keys(folder,pop,c,"DEV")
    keys=expected_keys(pop,c,"DEV")
    selected_models=set(args.models.split(",")) if args.models else set(c["models"])
    selected_seeds=set(map(int,args.seeds.split(","))) if args.seeds else set(c["seeds"])
    if not selected_models.issubset(c["models"]) or not selected_seeds.issubset(c["seeds"]):
        raise ForecastError("Execution subset is outside frozen manifest")
    attempted=0;failed=0
    for job in c["jobs"]:
        if job["model"] not in selected_models or job["seed"] not in selected_seeds: continue
        if completed(folder,job,c): continue
        if args.max_jobs is not None and attempted>=args.max_jobs: break
        home=folder/"jobs"/job["job_id"]
        prior=read_json(home/"STATUS.json") if (home/"STATUS.json").exists() else None
        if prior and prior["status"] not in ("PENDING",) and not args.retry_failed:
            print("PRESERVED incomplete/failed job; use -RetryFailed for new attempt: "+job["job_id"],flush=True)
            failed+=1; continue
        if (folder/"DEV_COMPLETE.json").exists():
            raise ForecastError("DEV seal exists while a job is incomplete; original results preserved")
        home.mkdir(parents=True,exist_ok=True)
        attempts=sorted(p for p in home.glob("attempt_*") if p.is_dir())
        attempt=home/("attempt_%03d" % (len(attempts)+1));attempt.mkdir(exist_ok=False)
        state={"status":"RUNNING","attempt":attempt.name,"started_utc":utc(),"pid":os.getpid(),"host":socket.gethostname(),
               "restart_of_prior_attempt":bool(prior),"optimizer_continuation":False,"job":job}
        dump_json(home/"STATUS.json",state);dump_json(attempt/"ATTEMPT_CONTEXT.json",state)
        attempted+=1;print(f"JOB {job['job_id']} {attempt.name}",flush=True)
        try:
            gdir=None
            if job["method"] in ("full_ft","l2sp"):
                gd=completed(folder,global_job(c,job),c)
                if gd is None: raise ForecastError("Global dependency incomplete; no local fit or fallback can be claimed")
                gdir=folder/gd["attempt_directory"]
            ids,values,valid=pop.training_data(c["sample"],job["cluster"])
            if len(ids)!=job["n_training_sites"]: raise ForecastError("Actual local training site count changed")
            fit=backend.fit_job(attempt,job_spec(c,job,args.device),ids,values,valid,4368,global_job_dir=gdir)
            pred=predict_one(folder,pop,c,job,attempt,fit,"DEV",keys,args.device)
            # Only immutable fitted-state inputs are sealed. Runtime logs and the
            # last prediction audit are allowed to grow during later inference.
            files=[attempt/n for n in ("FIT_COMPLETE.json","effective_spec.json","series_ids.json","model_state.pt",
                 "INITIALIZATION.json","NATIVE_FIT_INITIALIZATION.json","constructor_audit.json","transfer_audit.json",
                 "runtime.json","training_audit.json") if (attempt/n).is_file()]
            files.append(pred["path"])
            done={"status":fit["status"],"job":job,"attempt":attempt.name,"attempt_directory":attempt.relative_to(folder).as_posix(),
                  "experiment_signature":c["experiment_signature"],"fit":fit,"prediction_seconds":pred["seconds"],
                  "artifacts":[artifact_record(p,folder) for p in files],"finished_utc":utc(),
                  "fallback_is_local_fit":False,"runtime":runtime(require=False)}
            dump_json(home/"DONE.json",done)
            state.update(status=fit["status"],fit=fit,finished_utc=utc())
        except BaseException as exc:
            failed+=1
            state.update(status="INTERRUPTED" if isinstance(exc,KeyboardInterrupt) else "FAILED",error_type=type(exc).__name__,
                         error=str(exc),traceback=traceback.format_exc(),finished_utc=utc())
            dump_json(attempt/"FAILURE.json",state)
            print(f"JOB FAILED {job['job_id']}: {type(exc).__name__}: {exc}",flush=True)
            if isinstance(exc,KeyboardInterrupt):
                dump_json(home/"STATUS.json",state);refresh(folder,c);raise
        finally:
            dump_json(home/"STATUS.json",state)
            refresh(folder,c)
            # A failed/OOM attempt must not keep its CUDA allocation alive and
            # contaminate the next independent cell's feasibility diagnostic.
            import gc
            gc.collect()
            try:
                import torch
                if torch.cuda.is_available(): torch.cuda.empty_cache()
            except ImportError:
                pass
    s=refresh(folder,c)
    print(json.dumps({"attempted_this_call":attempted,"failed_or_held_this_call":failed,"state":s},ensure_ascii=False),flush=True)
    return 2 if failed else 0


def require_complete(folder,c):
    results={}
    for job in c["jobs"]:
        d=completed(folder,job,c)
        if d is None: raise ForecastError("Incomplete frozen job matrix: "+job["job_id"]+". Complete/retry remaining cells before calibration/final.")
        results[job["job_id"]]=d
    return results


def find_job(c,model,seed,method,cluster=None):
    return next(j for j in c["jobs"] if j["model"]==model and j["seed"]==seed and j["method"]==method and j["cluster"]==cluster)


def read_for_keys(folder,job,c,role,keys,keep):
    p,ids,origins=load_prediction(folder,job,c,role)
    expected=[x for x,k in zip(keys["ids"],keep) if k]
    if ids!=expected or not np.array_equal(origins,keys["origins"]):
        raise ForecastError("Prediction does not match frozen exact site/origin support: "+job["job_id"])
    return p


def calibrate(folder,pop,c):
    if (folder/"RESERVED_STARTED.json").exists(): raise ForecastError("Calibration is frozen after RESERVED starts")
    if (folder/"DEV_COMPLETE.json").exists():
        require_complete(folder,c);verify_seal(folder,"DEV_COMPLETE.json")
        print("Verified existing DEV calibration and fitted/prediction artifacts; reused.");return
    require_complete(folder,c)
    keys=verify_keys(folder,pop,c,"DEV")
    truth=pop.targets(c["sample"],keys,authorized_role="DEV")
    records=[]
    for model in c["models"]:
        global_bank={seed:read_for_keys(folder,find_job(c,model,seed,"global"),c,"DEV",keys,np.ones(len(keys["ids"]),bool)) for seed in c["seeds"]}
        for cluster in c["clusters"]:
            keep=keys["clusters"]==cluster
            for method in ("full_ft","l2sp"):
                local_bank={seed:read_for_keys(folder,find_job(c,model,seed,method,cluster),c,"DEV",keys,keep) for seed in c["seeds"]}
                actual_ns={seed:int(completed(folder,find_job(c,model,seed,method,cluster),c,False)["fit"]["n_training_sites"]) for seed in c["seeds"]}
                if len(set(actual_ns.values()))!=1:
                    raise ForecastError("Actual trained local site counts differ across seeds; do not replace missing fits with planned n")
                actual_n=next(iter(actual_ns.values()))
                if actual_n not in (0,int(keep.sum())):
                    raise ForecastError("Unexpected actual local cohort size")
                rec=science.calibrate_cluster(truth[:,keep,:],{s:a[:,keep,:] for s,a in global_bank.items()},local_bank,
                    keys["valid"][:,keep],actual_n,expected_seeds=c["seeds"],model=model,method=method,cluster=cluster,technical=c["stage"]!="main")
                rec.update(experiment_signature=c["experiment_signature"],source_role="DEV",key_digest=keys["digest"],
                           actual_training_sites_by_seed=actual_ns,planned_cluster_sites=int(keep.sum()),
                           fallback_seed_count=sum(completed(folder,find_job(c,model,s,method,cluster),c,False)["status"]=="FALLBACK_GLOBAL" for s in c["seeds"]))
                records.append(rec)
    calibration={"schema":"JEET_VEA_CALIBRATION_V2","experiment_signature":c["experiment_signature"],"models":c["models"],
      "seeds":c["seeds"],"clusters":c["clusters"],"sample":c["sample"],"source_role":"DEV","technical":c["stage"]!="main",
      "one_seed_stability_evidence":False,"records":records,"created_utc":utc()}
    dump_json(folder/"CALIBRATION.json",calibration)
    dump_csv(folder/"CALIBRATION_SUMMARY.csv",[{k:v for k,v in r.items() if k not in ("grid_metrics","seed_grid_metrics","seed_metrics")} for r in records])
    summaries=report_metrics(folder,pop,c,"DEV",keys,calibration)
    if summaries["status"]!="COMPLETE":
        raise ForecastError("DEV metrics incomplete; no calibration completion seal was written")
    immutable=[folder/"CALIBRATION.json",folder/"CALIBRATION_SUMMARY.csv",folder/"DEV_SUMMARY.json",
               folder/"metrics/DEV_site_metrics.csv.gz",folder/"metrics/DEV_site_seed_means.csv.gz",
               folder/"metrics/DEV_summaries.csv",folder/"metrics/DEV_seed_summaries.csv"]
    immutable += [folder/"jobs"/j["job_id"]/"DONE.json" for j in c["jobs"]]
    dump_json(folder/"DEV_COMPLETE.json",{"schema":"JEET_VEA_DEV_SEAL_V2","experiment_signature":c["experiment_signature"],
       "calibration_sha256":sha256(folder/"CALIBRATION.json"),"created_utc":utc(),"artifacts":[artifact_record(p,folder) for p in immutable],
       "all_declared_jobs_included":True,"reserved_predictions_or_errors_used":False,
       "summary_status":summaries["status"]})
    refresh(folder,c)


def verify_seal(folder,name):
    seal=read_json(folder/name)
    verify_artifacts(folder,seal["artifacts"])
    c=read_contract(folder,verify_source=False)
    if seal["experiment_signature"]!=c["experiment_signature"]: raise ForecastError("Seal experiment mismatch")
    return seal


def report_metrics(folder,pop,c,role,keys,calibration):
    truth=pop.targets(c["sample"],keys,authorized_role=role)
    naive={season:pop.naive(c["sample"],keys,season) for season in (24,168)}
    lookup={(r["model"],int(r["cluster"]),r["method"]):r for r in calibration["records"]}
    rows=[]
    evaluation_ids=[site for site,cl in zip(keys["ids"],keys["clusters"]) if cl in c["clusters"]]
    for model in c["models"]:
        for seed in c["seeds"]:
            gp=read_for_keys(folder,find_job(c,model,seed,"global"),c,role,keys,np.ones(len(keys["ids"]),bool))
            for cluster in c["clusters"]:
                keep=keys["clusters"]==cluster
                ids=[site for site,k in zip(keys["ids"],keep) if k]
                outputs={"global":(gp[:,keep,:],"TRAINED_GLOBAL")}
                for method in ("scratch","full_ft","l2sp"):
                    job=find_job(c,model,seed,method,cluster)
                    lp=read_for_keys(folder,job,c,role,keys,keep)
                    d=completed(folder,job,c,False)
                    status="GLOBAL_FALLBACK_TRANSFER" if d["status"]=="FALLBACK_GLOBAL" else "TRAINED_LOCAL"
                    if method=="scratch": outputs["scratch"]=(lp,status)
                    else:
                        rec=lookup[(model,cluster,method)]
                        outputs[method+"_raw"]=(lp,status)
                        outputs[method+"_fixed"]=(science.blend_predictions(gp[:,keep,:],lp,rec["lambda_fixed"]),status)
                        outputs[method+"_hierarchical"]=(science.blend_predictions(gp[:,keep,:],lp,rec["lambda_hierarchical"]),status)
                for season in (24,168): outputs[f"seasonal_naive{season}h"]=(naive[season][:,keep,:],"DETERMINISTIC_AUXILIARY_NO_NEURAL_FIT")
                for method,(pred,status) in outputs.items():
                    rows.extend(science.metrics_by_site(truth[:,keep,:],pred,keys["valid"][:,keep],ids,keys["datetimes"],seed=seed,
                      model=model,method=method,clusters=keys["clusters"][keep],weights=keys["weights"][keep],split=role,
                      prediction_status=status,include_months=True))
    summary=science.summarize_site_seed_rows(rows,expected_seeds=c["seeds"],expected_site_ids=evaluation_ids,expected_methods=METHODS,expected_models=c["models"])
    dump_csv(folder/"metrics"/(role+"_site_metrics.csv.gz"),rows)
    dump_csv(folder/"metrics"/(role+"_site_seed_means.csv.gz"),summary["site_seed_means"])
    dump_csv(folder/"metrics"/(role+"_summaries.csv"),summary["summaries"])
    dump_csv(folder/"metrics"/(role+"_seed_summaries.csv"),summary["seed_summaries"])
    full=[r for r in summary["summaries"] if str(r.get("cluster"))=="ALL" and r.get("month")=="ALL"]
    summary_complete=all(r["status"] in ("COMPLETE","NO_COMMON_KEYS") for r in summary["summaries"])
    state={"schema":"JEET_VEA_METRICS_REPORT_V2","role":role,"experiment_signature":c["experiment_signature"],
      "stage":c["stage"],"sample":c["sample"],"models":c["models"],"seeds":c["seeds"],"training_sample_sites":len(keys["ids"]),
      "evaluated_cluster_ids":c["clusters"],"declared_evaluation_sites":len(evaluation_ids),"unit":"kW",
      "status":"COMPLETE" if summary_complete else "NOT_COMPLETE","scientific_main_comparison":c["stage"]=="main","support":keys["summary"],
      "calibration_source":"DEV","main_summary":full,"rows_site_seed_month":len(rows),
      "no_pvalues_or_confidence_intervals_generated":True,"company_times_seed_is_not_independent_sample":True,
      "scope_limitations":["fixed VEA TRAIN-eligible manufacturing profiles; not national/legal-company population",
         "Spectral only; alternative-partition forecasting not performed",
         "both sample designs omit observed TRAIN top10 mean-load/top10 peak profiles",
         "complete-panel history gate needed for fixed-channel multivariate Global input; extra support loss reported",
         "design-weighted summaries do not establish unbiased full-population learned-model performance"]}
    dump_json(folder/(role+"_SUMMARY.json"),state)
    return state


def verify_reserved_receipt(folder,job,c):
    p=folder/"reserved_jobs"/(job["job_id"]+".json")
    if not p.exists(): return None
    r=read_json(p)
    if r.get("status")!="COMPLETE": return None
    expected=prediction_path(folder,job,"RESERVED").relative_to(folder).as_posix()
    if (r.get("job")!=job or r.get("experiment_signature")!=c["experiment_signature"] or
        len(r.get("artifacts",[]))!=1 or r["artifacts"][0]["path"]!=expected):
        raise ForecastError("Wrong RESERVED job receipt: "+job["job_id"])
    verify_artifacts(folder,r["artifacts"])
    return r


def final_evaluation(folder,pop,c,args):
    if c["stage"]!="main" or c["models"]!=MODELS or c["seeds"]!=SEEDS or c["clusters"]!=list(range(5)) or len(c["jobs"])!=384:
        raise ForecastError("Final is available only for the frozen eight-model, three-seed, full K5 main matrix")
    require_complete(folder,c)
    verify_seal(folder,"DEV_COMPLETE.json")
    calibration=read_json(folder/"CALIBRATION.json")
    if calibration["experiment_signature"]!=c["experiment_signature"] or calibration["seeds"]!=SEEDS or calibration["technical"]:
        raise ForecastError("Incomplete/mismatched final calibration scope")
    if len(calibration["records"])!=80: raise ForecastError("Final requires model8 x cluster5 x method2 calibrations")
    if (folder/"RESERVED_COMPLETE.json").exists():
        verify_run(folder)
        print("RESERVED already complete and all linked predictions verified. No retuning or rerun.");return 0
    keys=verify_keys(folder,pop,c,"RESERVED")
    sealhash=sha256(folder/"DEV_COMPLETE.json")
    if (folder/"RESERVED_STARTED.json").exists():
        started=read_json(folder/"RESERVED_STARTED.json")
        if started["dev_seal_sha256"]!=sealhash: raise ForecastError("DEV/calibration changed after RESERVED start")
    else:
        dump_json(folder/"RESERVED_STARTED.json",{"experiment_signature":c["experiment_signature"],"dev_seal_sha256":sealhash,
            "started_utc":utc(),"calibration_sha256":sha256(folder/"CALIBRATION.json"),"manifest_frozen_before_first_reserved_prediction":True})
    calls=0;failures=0
    for job in c["jobs"]:
        receipt=folder/"reserved_jobs"/(job["job_id"]+".json")
        if verify_reserved_receipt(folder,job,c): continue
        if args.models and job["model"] not in args.models.split(","): continue
        if args.seeds and str(job["seed"]) not in args.seeds.split(","): continue
        if args.max_jobs is not None and calls>=args.max_jobs: break
        d=completed(folder,job,c)
        calls+=1
        try:
            # Global is first in every model/seed group. A fallback only reads
            # its exact parent Global prediction on the same frozen keys.
            if job["method"]!="global" and not prediction_path(folder,global_job(c,job),"RESERVED").exists():
                raise ForecastError("Parent Global RESERVED prediction missing")
            out=predict_one(folder,pop,c,job,folder/d["attempt_directory"],d["fit"],"RESERVED",keys,args.device)
            dump_json(receipt,{"status":"COMPLETE","job":job,"experiment_signature":c["experiment_signature"],
                "seconds":out["seconds"],"artifacts":[artifact_record(out["path"],folder)],"finished_utc":utc()})
        except BaseException as exc:
            failures+=1
            dump_json(receipt,{"status":"FAILED","job":job,"error":str(exc),"traceback":traceback.format_exc(),"updated_utc":utc()})
            if isinstance(exc,KeyboardInterrupt): refresh(folder,c);raise
    receipts=[folder/"reserved_jobs"/(j["job_id"]+".json") for j in c["jobs"]]
    if all(p.exists() and read_json(p).get("status")=="COMPLETE" for p in receipts):
        for job in c["jobs"]: verify_reserved_receipt(folder,job,c)
        report=report_metrics(folder,pop,c,"RESERVED",keys,calibration)
        if report["status"]!="COMPLETE": raise ForecastError("Final metrics incomplete; no RESERVED completion seal was written")
        finalfiles=[folder/"RESERVED_STARTED.json",folder/"RESERVED_SUMMARY.json",folder/"DEV_COMPLETE.json",folder/"CALIBRATION.json"]+receipts
        finalfiles += list((folder/"metrics").glob("RESERVED_*"))
        dump_json(folder/"RESERVED_COMPLETE.json",{"experiment_signature":c["experiment_signature"],"completed_utc":utc(),
           "calibration_sha256":sha256(folder/"CALIBRATION.json"),"artifacts":[artifact_record(p,folder) for p in finalfiles],
           "scope":"all frozen 384 model-state predictions and deterministic/shrinkage outputs","no_model_refit":True})
        print("RESERVED COMPLETE: "+str(folder),flush=True)
    else:
        count=sum(p.exists() and read_json(p).get("status")=="COMPLETE" for p in receipts)
        print(f"RESERVED PARTIAL {count}/384; repeat Final with this unchanged RunDirectory to finish.",flush=True)
    refresh(folder,c)
    return 2 if failures else 0


def budget_report(smoke,scout,hours=72,main_settings_override=None):
    smoke=Path(smoke).resolve();scout=Path(scout).resolve()
    cs=read_contract(smoke,require_runtime=False);cc=read_contract(scout,require_runtime=False)
    if cs["stage"]!="smoke" or cc["stage"]!="scout": raise ForecastError("Budget requires actual Smoke and Scout run directories")
    if cs["runtime_contract"]!=cc["runtime_contract"]: raise ForecastError("Smoke/scout runtimes differ; use one comparable cost basis")
    sd=require_complete(smoke,cs);cd=require_complete(scout,cc)
    verify_seal(smoke,"DEV_COMPLETE.json");verify_seal(scout,"DEV_COMPLETE.json")
    gpu=read_json(smoke/"CREATION_RUNTIME.json").get("gpu_total_memory_bytes")
    estimates=[]
    defaults=cs["model_settings"]
    # Main caps are supplied from the separate source config; not the smoke50/20.
    main_settings=main_settings_override or read_json(smoke/"CONFIG_SNAPSHOT.json")["model_settings"]
    for sample in ("S300","S600"):
        scale=int(sample[1:])/300
        total=0.;peak=0.;rows=[]
        for model in MODELS:
            if model=="dlinear":
                source=cd;contract=cc;source_clusters=list(range(5))
            else:
                source=sd;contract=cs;source_clusters=[1]
            g=source[find_job(contract,model,42,"global")["job_id"]]
            gm=g["fit"];gcost=float(gm["fit_seconds"])/max(1,int(gm["actual_steps"]))*main_settings[model]["global_cap"]*scale
            # Public one-origin inference has real framework overhead. Scale
            # measured DEV cost to all DEV+RESERVED origins, with no accuracy use.
            ndays=7 if contract["short_dev"] else 61
            gp=float(g["prediction_seconds"])*153/ndays*scale
            localcost=0.;localpred=0.
            for cl in range(5):
                srccl=cl if model=="dlinear" else 1
                nscale=SAMPLE_COUNTS[sample][cl]/SAMPLE_COUNTS["S300"][srccl]
                for method in ("scratch","full_ft","l2sp"):
                    j=find_job(contract,model,42,method,srccl);d=source[j["job_id"]];fit=d["fit"]
                    # A different cluster size may transfer even when the smoke
                    # cluster fell back. Budget a real local fit using Scratch
                    # cost rather than projecting zero future fit cost.
                    cost_source=source[find_job(contract,model,42,"scratch",srccl)["job_id"]] if d["status"]=="FALLBACK_GLOBAL" else d
                    cf=cost_source["fit"]
                    localcost+=float(cf["fit_seconds"])/max(1,int(cf["actual_steps"]))*main_settings[model]["local_cap"]*max(.25,nscale)
                    localpred+=float(cost_source["prediction_seconds"])*153/ndays*max(.25,nscale)
            raw3=(gcost+localcost+gp+localpred)*3
            buffered=raw3*1.5
            measured_peak=max(int(v["fit"].get("cuda_peak_allocated_bytes") or 0) for v in source.values() if v["job"]["model"]==model)
            projected_peak=measured_peak*(scale**2 if model in ("tsmixer","itransformer") else scale)
            peak=max(peak,projected_peak);total+=buffered
            rows.append({"model":model,"observed_from":str(scout if model=="dlinear" else smoke),"full_cap_forecast_hours_with_50pct_buffer":buffered/3600,
                "measured_peak_bytes":measured_peak,"projected_peak_bytes":projected_peak,"source_global_actual_steps":gm["actual_steps"],
                "source_local_cluster_sizes": [SAMPLE_COUNTS["S300"][x] for x in source_clusters]})
        memory_fits=(peak<=.8*gpu) if gpu else True
        estimates.append({"sample":sample,"estimate_hours":total/3600,"within_budget":total/3600<=hours,
            "projected_peak_bytes":peak,"gpu_total_memory_bytes":gpu,"within_memory_80pct":memory_fits,"models":rows})
    preferred=next(r for r in estimates if r["sample"]=="S600")
    chosen="S600" if preferred["within_budget"] and preferred["within_memory_80pct"] else "S300"
    return {"schema":"JEET_VEA_COST_DECISION_V2","budget_hours":hours,"recommended_sample":chosen,"estimates":estimates,
      "decision_inputs":["measured job fit time/actual steps","measured prediction time","GPU allocated peak","main max-step ceilings","declared time budget"],
      "forecast_accuracy_used":False,"guaranteed_wall_time":False,"method":"linear per-step/site extrapolation, multivariate quadratic memory, 50% time reserve",
      "limitations":["cold start/short-run cost and early stopping can make estimates conservative or inaccurate",
         "allocated GPU peak omits allocator reserve/other applications; S600 no-OOM is not guaranteed",
         "transfer fallback in a measured cluster is budgeted using Scratch fit cost for unmeasured cluster sizes",
         "S300 selected when S600 infeasible; S300 may itself exceed requested budget; inspect estimates"],
      "smoke_run":str(smoke),"scout_run":str(scout),"smoke_contract_sha256":sha256(smoke/"RUN_CONTRACT.json"),
      "scout_contract_sha256":sha256(scout/"RUN_CONTRACT.json"),"main_settings_used":main_settings,"created_utc":utc()}


def verify_run(folder, *, source=False):
    c=read_contract(folder,verify_source=source)
    verified=0
    for j in c["jobs"]:
        if completed(folder,j,c): verified+=1
    for name in ("DEV_COMPLETE.json","RESERVED_COMPLETE.json"):
        if (folder/name).exists(): verify_seal(folder,name)
    if (folder/"RESERVED_COMPLETE.json").exists():
        for j in c["jobs"]:
            if verify_reserved_receipt(folder,j,c) is None: raise ForecastError("Completed final has a missing job receipt")
    return {"status":"PASS","completed_job_artifacts_verified":verified,"expected_jobs":len(c["jobs"]),
      "scientific_complete":(folder/"RESERVED_COMPLETE.json").exists(),"partial_is_not_full_comparison":True,
      "experiment_signature":c["experiment_signature"]}


def collect(folder):
    folder=Path(folder).resolve()
    references=folder/"CONSOLE_LOG_REFERENCES.json"
    if references.exists():
        snapshots=[]
        for r in read_json(references):
            source=Path(r["source_path"])
            allowed=(folder.parents[3]/".local/forecast_console").resolve()
            if not source.resolve().is_relative_to(allowed):
                snapshots.append({**r,"status":"FOREIGN_HOST_OR_OUT_OF_SCOPE_REFERENCE_NOT_READ"});continue
            if not source.is_file():
                snapshots.append({**r,"status":"SOURCE_NOT_ON_THIS_HOST"});continue
            name=hashlib.sha256(str(source).encode()).hexdigest()[:12]+"_"+source.name
            target=folder/"console_logs"/name
            target.parent.mkdir(parents=True,exist_ok=True)
            try:
                shutil.copyfile(source,target)
                snapshots.append({**r,"status":"SNAPSHOT","snapshot_path":target.relative_to(folder).as_posix(),
                   "sha256":sha256(target),"captured_utc":utc(),"collection_log_may_still_be_running":True})
            except OSError as exc:
                snapshots.append({**r,"status":"SNAPSHOT_UNAVAILABLE","error":str(exc)})
        dump_json(folder/"CONSOLE_LOG_SNAPSHOT_INDEX.json",snapshots)
    if (folder/"RUN_CONTRACT.json").exists():
        c=read_contract(folder,verify_source=False);refresh(folder,c)
        receipt=verify_run(folder)
    else: receipt={"status":"CONTROL_STAGE_EXPORT","training_scope":None}
    files=[];excluded=[]
    for p in sorted(folder.rglob("*")):
        if not p.is_file(): continue
        rel=p.relative_to(folder).as_posix()
        if rel.startswith("predictions/") or p.suffix in (".pt",".ckpt",".npy") or ".tmp." in p.name or "__pycache__" in p.parts:
            excluded.append({"path":rel,"size":p.stat().st_size,"reason":"LOCAL_RESUME_OR_TEMP_ARTIFACT"})
            continue
        if p.stat().st_size>20*1024*1024:
            excluded.append({"path":rel,"size":p.stat().st_size,"reason":"EXCEEDS_COMPACT_FILE_LIMIT_20_MIB"})
            continue
        if p.suffix in (".json",".csv",".txt",".log",".npz") or p.name.endswith(".csv.gz"):
            files.append(p)
        else:
            excluded.append({"path":rel,"size":p.stat().st_size,"reason":"NOT_A_COMPACT_EVIDENCE_FORMAT"})
    dst=folder.parent/(folder.name+"_EVIDENCE.zip")
    temp=dst.with_name(dst.name+".tmp."+uuid.uuid4().hex)
    manifest={"schema":"JEET_VEA_FORECAST_COMPACT_V2","run_id":folder.name,"verification":receipt,
      "generated_utc":utc(),"files":[artifact_record(p,folder) for p in files],
      "omitted":["prediction tensors","trained neural weights/checkpoints","raw input arrays"],
      "excluded_files":excluded,"compact_file_size_limit_bytes":20*1024*1024,
      "full_resume_requires_run_folder_and_original_population_arrays":True}
    with zipfile.ZipFile(temp,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in files: z.write(p,p.relative_to(folder).as_posix())
        z.writestr("COMPACT_MANIFEST.json",json.dumps(manifest,ensure_ascii=False,indent=2,allow_nan=False))
    with zipfile.ZipFile(temp) as z:
        if z.testzip() is not None: raise ForecastError("Evidence ZIP CRC failed")
        for r in manifest["files"]:
            if hashlib.sha256(z.read(r["path"])).hexdigest()!=r["sha256"]: raise ForecastError("Evidence file changed during collection")
    os.replace(temp,dst)
    dst.with_suffix(dst.suffix+".sha256").write_text(sha256(dst)+"  "+dst.name+"\n",encoding="utf-8")
    print("UPLOAD THIS ZIP: "+str(dst),flush=True)
    return dst


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--action",required=True,choices=["preflight","selftest","shape","smoke","scout","budget","freeze","train","calibrate","final","collect","status","verify","unlock"])
    p.add_argument("--root",required=True)
    p.add_argument("--config")
    p.add_argument("--population-dir")
    p.add_argument("--run-dir")
    p.add_argument("--smoke-dir")
    p.add_argument("--scout-dir")
    p.add_argument("--models")
    p.add_argument("--seeds")
    p.add_argument("--sample",choices=["Auto","S300","S600"])
    p.add_argument("--max-jobs",type=int)
    p.add_argument("--device",choices=["auto","cpu","cuda"])
    p.add_argument("--budget-hours",type=float)
    p.add_argument("--reason",default="")
    p.add_argument("--retry-failed",action="store_true")
    return p


def dispatch(args):
    root=Path(args.root).resolve()
    if not (root/"vea").is_dir() or not (root/"tools/JEET.ps1").is_file():
        raise ForecastError("Use the existing D:\\jeet_vea workspace with tools/JEET.ps1")
    if args.max_jobs is not None and args.max_jobs<1: raise ForecastError("MaxJobs must be positive")
    if args.budget_hours is not None and args.budget_hours<=0: raise ForecastError("BudgetHours must be positive")
    action=args.action;folder=Path(args.run_dir).resolve() if args.run_dir else None
    if folder is not None and not folder.is_relative_to((root/"vea/results/forecast_v2").resolve()):
        raise ForecastError("RunDirectory must be under this VEA workspace's vea/results/forecast_v2. Import a complete run there before resuming on another PC")
    if folder is not None and action in ("smoke","scout","freeze","shape","preflight","selftest","budget"):
        raise ForecastError("This action creates a new stage. Resume an existing experiment with Train -RunDirectory; no implicit duplicate run was created")
    if action=="unlock": unlock(root);return 0
    if action=="status":
        marker=root/".local/vea-active-run.json"
        print("Active marker: "+(json.dumps(read_json(marker),ensure_ascii=False) if marker.exists() else "absent"))
        targets=[folder] if folder else sorted((root/"vea/results/forecast_v2").glob("VEA_FORECAST_*"))[-30:]
        for target in targets:
            if target.is_dir() and (target/"STATE.json").exists(): print(json.dumps(read_json(target/"STATE.json"),ensure_ascii=False))
        return 0
    if action in ("train","calibrate","final","collect","verify") and folder is None:
        raise ForecastError("RunDirectory is required; no implicit latest-run selection")
    with workspace_lock(root,action,folder):
        if folder is not None:
            if not folder.is_dir(): raise ForecastError("RunDirectory does not exist")
            record_console_reference(folder,root)
        if action=="collect": collect(folder);return 0
        if action=="verify": print(json.dumps(verify_run(folder),ensure_ascii=False,indent=2));return 0
        config_path=(folder/"CONFIG_SNAPSHOT.json" if action in ("train","calibrate","final") else
                     Path(args.config).resolve() if args.config else root/"vea/configs/vea_forecast_v2.json")
        cfg=load_config(config_path)
        if action=="selftest":
            folder=new_run(root,"selftest")
            try:
                result=backend.self_test(folder/"synthetic_runtime",device=accelerator(args.device or "auto"))
                dump_json(folder/"SELFTEST_RESULT.json",result)
            finally: collect(folder)
            return 0
        if action=="budget":
            if not args.smoke_dir or not args.scout_dir: raise ForecastError("Budget requires SmokeDirectory and ScoutDirectory")
            report=budget_report(args.smoke_dir,args.scout_dir,args.budget_hours or cfg["default_budget_hours"],cfg["model_settings"])
            folder=new_run(root,"budget");dump_json(folder/"BUDGET_REPORT.json",report);collect(folder)
            print(json.dumps(report,ensure_ascii=False,indent=2));return 0
        popdir=Path(args.population_dir).resolve() if args.population_dir else root/"vea/results/population"/POPULATION_RUN
        with heartbeat("verify accepted Population57 and read frozen sample metadata"):
            pop=Population(popdir)
        if action=="preflight":
            folder=new_run(root,"preflight")
            try:
                r=runtime()
                code=code_identity()
                info={"status":"PASS","data":pop.provenance,"runtime":r,"source_hashes":code,"git":git_state(root),
                      "config_sha256":sha256(config_path),"free_disk_bytes":shutil.disk_usage(root).free,
                      "model_training_tested":False,"new_packages_installed":False,
                      "small_cluster_minimum20_is_hard_failure":False}
                dump_json(folder/"PREFLIGHT.json",info)
                supports=[]
                for sample in ("S300","S600"):
                    pop.training_data(sample)
                    for role in ("MONITOR","DEV","RESERVED"):supports.append(pop.keys(sample,role)["summary"])
                dump_json(folder/"PREDECLARED_MASK_SUPPORT.json",supports)
                print("PREFLIGHT PASS; runtime learning is checked separately by SelfTest/Smoke.",flush=True)
            except BaseException as exc:
                dump_json(folder/"PREFLIGHT_FAILURE.json",{"error":str(exc),"traceback":traceback.format_exc()});raise
            finally: collect(folder)
            return 0
        if action=="shape":
            folder=new_run(root,"shape");sample=args.sample if args.sample in SAMPLE_COUNTS else "S300"
            rows=[];r=runtime();device=accelerator(args.device or "auto")
            for model in MODELS:
                spec={**cfg["training_policy"],"model":model,"seed":42,"accelerator":device,
                      **cfg["model_settings"][model].get("backend_options",{}),
                      "architecture_overrides":cfg["model_settings"][model].get("architecture_overrides",{}),
                      "base_learning_rate":cfg["model_settings"][model]["base_learning_rate"],
                      "max_steps":cfg["model_settings"][model]["global_cap"]}
                try:
                    result=backend.shape_preflight(spec,int(sample[1:]),SAMPLE_COUNTS[sample])
                    dump_json(folder/(model+"_shape.json"),result);rows.append({"model":model,"status":"PASS"})
                except Exception as exc:
                    dump_json(folder/(model+"_shape.json"),{"status":"FAIL","error":str(exc),"traceback":traceback.format_exc()});rows.append({"model":model,"status":"FAIL","error":str(exc)})
            dump_json(folder/"SHAPE_SUMMARY.json",{"sample":sample,"runtime":r,"models":rows,"data":pop.provenance,"training_performed":False})
            collect(folder);return 2 if any(x["status"]!="PASS" for x in rows) else 0
        if action in ("smoke","scout","freeze"):
            budget=None;sample="S300";stage=action;shape_results={}
            if action=="freeze":
                if not args.smoke_dir or not args.scout_dir: raise ForecastError("Freeze requires actual SmokeDirectory and ScoutDirectory cost evidence")
                budget=budget_report(args.smoke_dir,args.scout_dir,args.budget_hours or cfg["default_budget_hours"],cfg["model_settings"])
                smoke_cfg=read_json(Path(args.smoke_dir)/"CONFIG_SNAPSHOT.json")
                if (cfg["model_settings"]!=smoke_cfg["model_settings"] or cfg["training_policy"]!=smoke_cfg["training_policy"]) and not args.reason:
                    raise ForecastError("Record Reason for a changed development config. Actual caps/batches/alpha must be versioned before RESERVED.")
                sample=args.sample if args.sample in SAMPLE_COUNTS else budget["recommended_sample"]
                if sample!=budget["recommended_sample"] and not args.reason:
                    raise ForecastError("Record Reason for overriding the measured-cost sample recommendation; no additional approval is needed")
                budget["selected_sample"]=sample;budget["override_reason"]=args.reason
                for old in (root/"vea/results/forecast_v2").glob("VEA_FORECAST_MAIN_*"):
                    if (old/"RESERVED_STARTED.json").exists(): raise ForecastError("A main RESERVED evaluation already started. Do not choose a new sample/config from its performance.")
                    if (old/"RUN_CONTRACT.json").exists() and not args.reason:
                        raise ForecastError("A main manifest already exists. Resume it, or provide a concrete development Reason for a separate version before RESERVED.")
                stage="main"
                for model in MODELS:
                    shape_results[model]=backend.shape_preflight({**cfg["training_policy"],**cfg["model_settings"][model].get("backend_options",{}),
                        "architecture_overrides":cfg["model_settings"][model].get("architecture_overrides",{}),
                        "base_learning_rate":cfg["model_settings"][model]["base_learning_rate"],
                        "max_steps":cfg["model_settings"][model]["global_cap"],
                        "model":model,"seed":42,"accelerator":accelerator(args.device or "auto")},int(sample[1:]),SAMPLE_COUNTS[sample])
            folder,c=create_experiment(root,pop,cfg,config_path,stage,args.device or "auto",sample,budget,args.reason)
            if action=="freeze":
                for model,audit in shape_results.items(): dump_json(folder/"shape_preflight"/(model+".json"),audit)
                print("MAIN MANIFEST FROZEN; use Train with this RunDirectory. No RESERVED evaluation was run.");return 0
            return execute_jobs(folder,pop,c,args)
        if action in ("train","calibrate","final"):
            c=read_contract(folder,require_runtime=True)
            # Existing runs use their frozen config, regardless of later defaults.
            if args.sample and args.sample not in ("Auto",c["sample"]): raise ForecastError("Sample cannot change inside frozen run")
            if pop.sample(c["sample"])["ids"]!=c["site_ids"]: raise ForecastError("Frozen cohort changed")
            if action=="train": return execute_jobs(folder,pop,c,args)
            if action=="calibrate": calibrate(folder,pop,c);return 0
            return final_evaluation(folder,pop,c,args)
    raise ForecastError("Unhandled action")


def main():
    args=parser().parse_args()
    try:
        print(f"VEA K5 forecast tools {VERSION} | action={args.action} | utc={utc()}",flush=True)
        return dispatch(args)
    except KeyboardInterrupt:
        print("INTERRUPTED: preserved attempts. Completed jobs are reusable; use Train -RetryFailed for a fresh interrupted fit.",flush=True)
        return 130
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}",flush=True)
        traceback.print_exc()
        return 2


if __name__=="__main__":
    raise SystemExit(main())
