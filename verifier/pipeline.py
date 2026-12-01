"""Single GDS-only TSUMIKI grading entry: physical (DRC/LVS/structure/constraints/ALW) + optional RC-PEX."""
from __future__ import annotations

import hashlib
import json
import resource
import time
from pathlib import Path

from verifier.alw import DENSITY_POLICY, formula, score
from verifier.cache import GradeCache
from verifier.drc_coverage import check
from verifier.electrical import evaluate
from verifier.gradient import inject
from verifier.pdk_config import get_pdk_config
from verifier.pex_names import canonicalize
from verifier.resistance import extract as extract_RC
from verifier.solver_policy import POLICY as SOLVER_POLICY
from verifier.verify import gated_reward, verify

VERIFIER_DIR = Path(__file__).resolve().parent


def _cache_dependencies() -> list[Path]:
    cfg = get_pdk_config()
    deps = list(VERIFIER_DIR.rglob("*.py"))
    for p in (cfg.magic_tech, cfg.netgen_setup, cfg.spice_lib):
        if p is not None and p.is_file():
            deps.append(p)
    return sorted({p.resolve() for p in deps if p.is_file()})


def grade(
    gds,
    task,
    work,
    *,
    manifest=None,
    package=None,
    reference_area=None,
    cache_root=None,
    diagnostic=False,
):
    start = time.monotonic()
    cpu_start = time.process_time()
    children_start = resource.getrusage(resource.RUSAGE_CHILDREN)
    work = Path(work).absolute()
    if any(p.is_symlink() for p in [work, *work.parents]) or (
        work.exists() and any(p.is_symlink() for p in work.rglob("*"))
    ):
        raise ValueError("Grader destination must not contain symlinks")
    work.mkdir(parents=True, exist_ok=True)
    manifest = manifest or {"pex_mode": "C", "tests": []}
    package = Path(package) if package else None
    options = {
        "density_metric_version": DENSITY_POLICY["version"],
        "manifest": manifest,
        "reference_area": reference_area,
        "diagnostic": diagnostic,
        "solver_policy": SOLVER_POLICY,
        "public_tb": {},
    }
    if package:
        for test in manifest["tests"]:
            p = (package / test["tb"]).resolve()
            if not p.is_relative_to(package.resolve()):
                raise ValueError("TB outside package")
            options["public_tb"][test["tb"]] = hashlib.sha256(p.read_bytes()).hexdigest()

    cache = GradeCache(cache_root, _cache_dependencies()) if cache_root else None
    key = cache.key(gds, task, options) if cache else None
    if cache and cache.restore(key, work):
        original = (work / "pipeline.json").read_bytes()
        out = json.loads(original)
        elapsed = time.monotonic() - start
        if (work / "COMPLETE.json").exists():
            (work / "COMPLETE.json").rename(work / "CACHE_ENTRY_MANIFEST.json")
        (work / "cached_original_pipeline.json").write_bytes(original)
        previous = out["physical"].get("gds_sha256")
        current = hashlib.sha256(Path(gds).read_bytes()).hexdigest()
        out["physical"]["gds_sha256"] = current
        out["ALW_style"]["source_gds_sha256"] = current
        out["uncached_original_seconds"] = out["seconds"]
        out["seconds"] = elapsed
        out["stage_seconds"] = {"cache_lookup": elapsed}
        out["uncached_original_cpu_seconds"] = out.get("cpu_seconds")
        out["cpu_seconds"] = time.process_time() - cpu_start
        out["cache"] = {
            "hit": True,
            "key": key,
            "lookup_seconds": elapsed,
            "original_gds_sha256": previous,
            "current_gds_sha256": current,
        }
        (work / "pipeline.json").write_text(json.dumps(out, indent=2))
        return out

    physical = verify(gds, task, work, reference_area=reference_area, early_exit=not diagnostic)
    addendum = check(gds) if physical.get("precheck") else {"pass": False, "reason": "precheck_failed"}
    physical["drc_addendum"] = addendum
    physical["drc_pass"] = physical.get("drc_count") == 0 and addendum["pass"]
    physical["strict_pass"] = physical.get("strict_pass", False) and physical["drc_pass"]
    if not addendum["pass"]:
        physical["pass"] = False
    physical["reward"] = gated_reward(physical)
    physical["reward_scope"] = "physical stages; functional acceptance is the top-level accepted field"

    tick = time.monotonic()
    alw = score(gds, task, physical, work, manifest, work / "electrical", run_electrical=False)
    physical["stage_seconds"]["alw_geometry_quality"] = time.monotonic() - tick

    verified = (
        physical["drc_pass"]
        and physical.get("lvs_match")
        and physical.get("structure", {}).get("pass")
        and not physical.get("error")
    )
    if verified and manifest["tests"]:
        tick = time.monotonic()
        try:
            if package is None:
                raise ValueError("Functional manifest requires public task package")
            gradient_map = dict(physical["structure"]["netmap"])
            if manifest["pex_mode"] == "RC":
                original, rc_proof = extract_RC(
                    work / "grading_flattened.gds",
                    task,
                    work / "detailed_RC",
                    copied_tech=physical.get("corrected_extraction", {}).get("copied_tech_path"),
                )
                portmap = {p: physical["structure"]["netmap"].get(p, p) for p in task["ports"]}
                canonical, renaming = canonicalize(original, task, portmap)
                gradient_map.update(rc_proof["association_only_netmap"])
                physical["detailed_RC"] = rc_proof
            else:
                c_path = (
                    work / "corrected_C/capacitance.normalized.spice"
                    if physical.get("corrected_extraction")
                    else work / "capacitance.spice"
                )
                original = c_path.read_text()
                c_netmap = physical.get("corrected_extraction", {}).get("structure", physical["structure"])["netmap"]
                canonical, renaming = canonicalize(original, task, c_netmap)
            (work / "simulation.spice").write_text(canonical)
            (work / "simulation_names.json").write_text(json.dumps(renaming, indent=2))
            variants = {}
            if any(t.get("pex_variant", "nominal") != "nominal" for t in manifest["tests"]):
                if manifest.get("gradient_origin", "channel_area_weighted_centroid") != "channel_area_weighted_centroid":
                    raise ValueError("Unsupported gradient origin")
                pex = canonical
                ext = (work / "TOP.ext").read_text()
                for angle in [0, 90, 180, 270]:
                    shifted, meta = inject(gds, pex, ext, gradient_map, angle, manifest["gradient_V_per_um"])
                    variants["gradient_" + str(angle)] = shifted
                    (work / ("gradient_" + str(angle) + ".json")).write_text(json.dumps(meta, indent=2))
            alw["electrical"] = evaluate(
                task,
                work / "simulation.spice",
                manifest,
                package,
                work / "electrical",
                variants,
                verified_pex_mode=manifest["pex_mode"],
            )
        except Exception as error:
            denominator = (
                sum(len(t["measures"]) for t in manifest["tests"])
                if manifest.get("credit_unit", "test") == "metric"
                else len(manifest["tests"])
            )
            alw["electrical"] = {
                "credit": 0.0,
                "PEX": False,
                "pass": False,
                "passed": 0,
                "total": denominator,
                "items": [],
                "reason": "functional_stage_failed",
                "error": type(error).__name__ + ": " + str(error),
            }
        physical["stage_seconds"]["functional"] = time.monotonic() - tick

    f = alw["electrical"]["credit"]
    alw["score"] = formula(
        Path(gds).is_file(),
        physical.get("lvs_match"),
        physical["drc_pass"],
        alw["eligibility"],
        alw.get("rho", 0),
        alw.get("quality", {}).get("score", 0),
        f,
    )
    functional_ok = bool(alw["electrical"].get("PEX") and alw["electrical"].get("pass", False))
    alw["complete_acceptance"] = bool(alw["eligibility"] and physical["drc_pass"] and functional_ok)
    out = {
        "version": "tsumiki.verifier.1.0",
        "density_metric_version": DENSITY_POLICY["version"],
        "solver_policy": SOLVER_POLICY,
        "physical": physical,
        "ALW_style": alw,
        "functional_strict": bool(physical["strict_pass"] and functional_ok),
        "accepted": bool(physical["strict_pass"] and alw["eligibility"] and functional_ok),
        "cache": {"hit": False, "key": key},
        "seconds": time.monotonic() - start,
        "stage_seconds": physical["stage_seconds"],
    }
    children_end = resource.getrusage(resource.RUSAGE_CHILDREN)
    out["cpu_seconds"] = (
        time.process_time()
        - cpu_start
        + (children_end.ru_utime - children_start.ru_utime)
        + (children_end.ru_stime - children_start.ru_stime)
    )
    (work / "pipeline.json").write_text(json.dumps(out, indent=2))
    if cache:
        cache.put(key, work)
    return out
