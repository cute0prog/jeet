"""Additive, recorded recovery for the fixed S600 Budget display error.

The four original S600 extension files and four scientific V2 files stay intact.
Only one display string in the byte-pinned extension is corrected in memory.
The correction and this entry point are recorded separately in the existing
plan and in the new S600 run's signed budget before any production fit.
"""
from __future__ import annotations

import ast
import copy
import hashlib
import json
from pathlib import Path
import sys
import traceback
from types import ModuleType


VERSION = "1.0.0"
PATCH_ID = "S600_BUDGET_PERCENT_LITERAL_RECOVERY_V1"
PLAN_RELATIVE = "vea/results/s600_expansion_v1/VEA_S600_PLAN_20261206T045301Z_85472e23"
PLAN_SIGNATURE = "294cf00c3ca849c7709b93c1f78d5fc4b2bd3a1e8101ad13d3a8121e1b3dc515"
ORIGINAL_RELATIVE = "vea/code/vea_s600_expansion_v1.py"
ORIGINAL_SHA256 = "ad2868222b4a16a6c24b397fbd190e8a09ebc476b1ccae75b104e48948fcd661"
CORRECTED_SHA256 = "8db795b7705462d3b1bad0e108e020b1c6f1d6525e8bbf8afdb85269d7a70716"
LAUNCHER_RELATIVE = "vea/code/vea_s600_budget_recovery_v1.py"
RUNNER_RELATIVE = "vea/scripts/RUN_VEA_S600_RECOVERY_V1.ps1"
REPAIR_RELATIVE = "operational_repairs/BUDGET_DISPLAY_RECOVERY_V1"
FROZEN_FIELD = "s600_operational_hotfix"
OLD_LITERAL = "S600 planning hours with 25% allowance: %.3f; status=%s; finish(KST)=%s"
NEW_LITERAL = "S600 planning hours with 25%% allowance: %.3f; status=%s; finish(KST)=%s"
SUPPORTED_ACTIONS = (
    "budget", "freeze", "train", "calibrate", "final", "compare", "collect",
    "packtransfer", "status", "verify", "unlock", "alldev",
)


def sha_bytes(content):
    return hashlib.sha256(content).hexdigest()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def corrected_source(original):
    """Prove a single string-constant change; leave the on-disk source intact."""
    require(sha_bytes(original) == ORIGINAL_SHA256,
            "Original S600 controller differs. Preserve the file; this recovery only accepts the recorded version.")
    require(original.count(OLD_LITERAL.encode("ascii")) == 1, "Expected one Budget display literal.")
    corrected = original.replace(OLD_LITERAL.encode("ascii"), NEW_LITERAL.encode("ascii"), 1)
    require(sha_bytes(corrected) == CORRECTED_SHA256, "Corrected display source hash differs.")
    before = ast.parse(original.decode("utf-8-sig"), feature_version=(3, 10))
    after = ast.parse(corrected.decode("utf-8-sig"), feature_version=(3, 10))
    expected = copy.deepcopy(before)
    nodes = [node for node in ast.walk(expected)
             if isinstance(node, ast.Constant) and node.value == OLD_LITERAL]
    require(len(nodes) == 1, "Budget display must be exactly one AST string constant.")
    nodes[0].value = NEW_LITERAL
    require(ast.dump(expected, include_attributes=False) == ast.dump(after, include_attributes=False),
            "Recovery would change more than the Budget display literal.")
    return corrected


def load_controller(root):
    """Load the validated display correction; original scientific imports stay exact."""
    root = Path(root).resolve()
    launcher = root / LAUNCHER_RELATIVE
    require(Path(__file__).resolve() == launcher.resolve(),
            "Run the installed recovery launcher from this VEA workspace.")
    source_path = root / ORIGINAL_RELATIVE
    original = source_path.read_bytes()
    corrected = corrected_source(original)
    code_dir = source_path.parent
    sys.path.insert(0, str(code_dir))
    name = "_vea_s600_budget_display_recovered_v1"
    module = ModuleType(name)
    module.__file__ = str(source_path)
    module.__package__ = ""
    sys.modules[name] = module
    exec(compile(corrected, str(source_path), "exec"), module.__dict__)
    require(Path(module.v2.__file__).resolve() == (code_dir / "vea_forecast_v2.py").resolve(),
            "Scientific V2 module was imported from another workspace.")
    return module, corrected


def make_identity(root, controller, corrected):
    root = Path(root).resolve()
    sources = {}
    snapshot_content = {}
    for relative in (LAUNCHER_RELATIVE, RUNNER_RELATIVE):
        content = (root / relative).read_bytes()
        record = {"sha256": sha_bytes(content), "bytes": len(content)}
        sources[relative] = record
        snapshot_content["source/" + Path(relative).name] = content
    snapshot_content["source/vea_s600_expansion_v1_display_fixed.py"] = corrected
    identity = {
        "schema": "JEET_VEA_S600_OPERATIONAL_RECOVERY_V1",
        "patch_id": PATCH_ID,
        "version": VERSION,
        "plan_signature": PLAN_SIGNATURE,
        "plan_relative": PLAN_RELATIVE,
        "snapshot_relative_to_plan": REPAIR_RELATIVE,
        "original_controller_relative": ORIGINAL_RELATIVE,
        "original_controller_sha256": ORIGINAL_SHA256,
        "executed_controller_sha256": CORRECTED_SHA256,
        "transformation": {
            "kind": "ONE_AST_STRING_CONSTANT_ONLY",
            "old": OLD_LITERAL,
            "new": NEW_LITERAL,
            "calculation_or_fit_change": False,
            "original_controller_overwritten": False,
        },
        "recovery_sources": sources,
        "snapshot_files": [{"path": path, "bytes": len(content), "sha256": sha_bytes(content)}
                           for path, content in sorted(snapshot_content.items())],
        "original_source_checks_retained": True,
        "plan_preparation_and_probe_contracts_rewritten": False,
        "budget_and_freeze_require_this_recovery": True,
        "legacy_runner_enforces_recovery_identity": False,
    }
    identity["recovery_signature"] = controller.v2.object_sha(identity)
    return identity, snapshot_content


def install_recovery_bindings(root, controller, corrected):
    """Keep original controls; additionally bind recovery provenance at each action."""
    root = Path(root).resolve()
    identity, snapshot_content = make_identity(root, controller, corrected)
    original_get_plan = controller.get_plan
    original_verify = controller.verify_plan_code
    original_budget = controller.budget
    original_frozen_run = controller.frozen_run
    original_collect = controller.safe_collect

    def check_plan(plan):
        require(Path(plan).resolve() == (root / PLAN_RELATIVE).resolve(),
                "This recovery is for the exact completed S600 technical plan, not another plan.")
        pc = controller.read_json(Path(plan) / "PLAN_CONTRACT.json")
        require(pc.get("plan_signature") == PLAN_SIGNATURE,
                "S600 plan signature differs from the uploaded completed Probe plan.")
        require(controller.v2.object_sha({k: value for k, value in pc.items() if k != "plan_signature"})
                == PLAN_SIGNATURE, "The original S600 plan contract was modified.")

    def ensure_recovery(plan, *, create):
        check_plan(plan)
        require(controller.sha256(root / ORIGINAL_RELATIVE) == ORIGINAL_SHA256,
                "Original controller changed after recovery startup.")
        for relative, expected in identity["recovery_sources"].items():
            current = (root / relative).read_bytes()
            require(len(current) == expected["bytes"] and sha_bytes(current) == expected["sha256"],
                    "Recovery source changed during this action: " + relative)
        destination = Path(plan) / REPAIR_RELATIVE
        contract_path = destination / "RECOVERY_IDENTITY.json"
        if contract_path.is_file():
            require(controller.read_json(contract_path) == identity,
                    "Installed recovery differs from the one already recorded for this plan.")
        else:
            require(create, "Recovery receipt is missing. Run Budget with the recovery entry point first.")
        for relative, content in snapshot_content.items():
            target = destination / relative
            if target.exists():
                require(target.is_file() and target.read_bytes() == content,
                        "Recorded recovery source snapshot differs: " + relative)
            else:
                require(create and not contract_path.exists(),
                        "Sealed recovery source snapshot is missing: " + relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(content)
        if not contract_path.exists():
            # Called only under the original VEA workspace lock. The receipt is
            # sealed last, so a partial snapshot copy can be completed identically.
            controller.v2.dump_json(contract_path, identity)
        return identity

    def get_plan(working_root, args, *, required=True):
        plan = original_get_plan(working_root, args, required=required)
        if plan is not None:
            check_plan(plan)
        return plan

    def verify_plan_code(working_root, plan, cfg):
        pc = original_verify(working_root, plan, cfg)
        check_plan(plan)
        state = controller.read_json(Path(plan) / "PLAN_STATE.json")
        ensure_recovery(plan, create=not bool(state.get("run_relative")))
        return pc

    def budget(plan, working_root, cfg, refs):
        verify_plan_code(working_root, plan, cfg)
        require(not controller.read_json(Path(plan) / "PLAN_STATE.json").get("run_relative"),
                "A frozen S600 budget cannot be rewritten. Use the existing run.")
        # This is the complete original function, including all seal verification,
        # budget arithmetic, PASS/HOLD rules and new-attempt directory creation.
        report = original_budget(plan, working_root, cfg, refs)
        report[FROZEN_FIELD] = copy.deepcopy(identity)
        state = controller.read_json(Path(plan) / "PLAN_STATE.json")
        budget_folder = controller.safe_child(Path(plan), state["budget_relative"])
        require(budget_folder.parent == Path(plan) / "budgets", "Unexpected Budget output directory.")
        controller.v2.dump_json(budget_folder / "BUDGET_REPORT.json", report)
        print("Budget display recovery recorded; original Prepare and Probe reused.", flush=True)
        return report

    def frozen_run(working_root, plan, cfg, *, runtime=False):
        run, contract = original_frozen_run(working_root, plan, cfg, runtime=runtime)
        ensure_recovery(plan, create=False)
        require(contract["budget_report"].get(FROZEN_FIELD) == identity,
                "Frozen S600 run does not bind this exact operational recovery. Preserve the run; do not recreate it.")
        return run, contract

    def safe_collect(working_root, plan, cfg):
        verify_plan_code(working_root, plan, cfg)
        if controller.read_json(Path(plan) / "PLAN_STATE.json").get("run_relative"):
            frozen_run(working_root, plan, cfg)
        return original_collect(working_root, plan, cfg)

    controller.get_plan = get_plan
    controller.verify_plan_code = verify_plan_code
    controller.budget = budget
    controller.frozen_run = frozen_run
    controller.safe_collect = safe_collect
    # Kept available for focused, non-training regression checks and evidence review.
    controller.recovery_identity = identity
    controller.verify_recovery_identity = ensure_recovery
    return controller


def main():
    # Parse only the workspace location before loading the original parser.
    import argparse
    locator = argparse.ArgumentParser(add_help=False)
    locator.add_argument("--root", required=True)
    early, _ = locator.parse_known_args()
    root = Path(early.root).resolve()
    try:
        controller, corrected = load_controller(root)
        args = controller.parser().parse_args()
        require(args.action in SUPPORTED_ACTIONS,
                "Recovery resumes at Budget. Completed Prepare and Probe must not be rerun.")
        if not args.plan_dir and not args.run_dir:
            args.plan_dir = str(root / PLAN_RELATIVE)
        controller = install_recovery_bindings(root, controller, corrected)
        print("VEA S600 Budget display recovery " + VERSION + " | action=" + args.action
              + " | original extension=" + controller.VERSION + " | utc=" + controller.v2.utc(), flush=True)
        return controller.dispatch(args)
    except KeyboardInterrupt:
        print("Interrupted. Preserve completed work. Use Status, then Unlock only for this runner's dead local process.", flush=True)
        return 130
    except Exception as exc:
        print("ERROR: " + type(exc).__name__ + ": " + str(exc), flush=True)
        traceback.print_exc()
        print("Preserve this log and the existing plan/run. No completed Probe or S300 fit needs to be repeated.", flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
