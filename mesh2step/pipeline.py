"""End-to-end triangle mesh to editable STEP AP214 reverse engineering pipeline."""

from __future__ import annotations

import dataclasses
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
from typing import Any

from .core.types import PipelineConfig, PrimitiveType, ReconstructionReport


def _compute_vertex_fit_errors(mesh, regions, fits) -> np.ndarray:
    """Compute per-vertex fitting deviation (mm) for QA report generation."""
    errors = np.zeros(len(mesh.vertices), dtype=np.float64)
    for reg in regions:
        fit = fits.get(reg.region_id)
        if fit is None:
            continue
        v_idx = np.unique(mesh.faces[reg.face_indices].ravel())
        pts = mesh.vertices[v_idx]
        if fit.ptype == PrimitiveType.PLANE:
            d = np.abs((pts - fit.params["origin"]) @ fit.params["normal"])
        elif fit.ptype == PrimitiveType.SPHERE:
            d = np.abs(np.linalg.norm(pts - fit.params["center"], axis=1) - float(fit.params["radius"]))
        elif fit.ptype == PrimitiveType.CYLINDER:
            rel = pts - fit.params["origin"]
            ax = fit.params["axis"]
            proj = (rel @ ax)[:, None] * ax[None, :]
            d = np.abs(np.linalg.norm(rel - proj, axis=1) - float(fit.params["radius"]))
        elif fit.ptype == PrimitiveType.CONE:
            rel = pts - fit.params["origin"]
            ax = fit.params["axis"]
            h = rel @ ax
            r_perp = np.linalg.norm(rel - h[:, None] * ax[None, :], axis=1)
            r_ref = float(fit.params["ref_radius"])
            ha = float(fit.params["half_angle"])
            d = np.abs((r_perp - (r_ref + h * np.tan(ha))) * np.cos(ha))
        elif fit.ptype == PrimitiveType.TORUS:
            rel = pts - fit.params["center"]
            ax = fit.params["axis"]
            h = rel @ ax
            r_rad = np.linalg.norm(rel - h[:, None] * ax[None, :], axis=1)
            d = np.abs(np.hypot(r_rad - float(fit.params["major_radius"]), h) - float(fit.params["minor_radius"]))
        else:
            d = np.full(len(v_idx), float(fit.rms_error), dtype=np.float64)
        errors[v_idx] = np.maximum(errors[v_idx], d)
    return errors



def convert_mesh_to_step(
    input_path: str | Path,
    output_step: str | Path,
    cfg: PipelineConfig | None = None,
    qa_report_path: str | Path | None = None,
    stage_callback=None,
    *,
    _scan_segmentation_trial=False,
) -> ReconstructionReport:
    """Run full reverse engineering pipeline from STL/OBJ/PLY/OFF/FBX to STEP AP214."""
    from .core.occ_compat import BACKEND
    from .export.step_exporter import export_step
    from .geometry.fitting import fit_region_primitive
    from .geometry.regularization import regularize_primitives
    from .geometry.segmentation import segment_mesh
    from .io.mesh_loader import load_and_preprocess,effective_geometry_config
    from .reconstructors.brep_builder import reconstruct_brep

    cfg = cfg or PipelineConfig()
    if Path(input_path).suffix.lower()==".fbx":
        output_step=Path(output_step)
        if output_step.suffix.lower() not in (".stp",".step"):output_step=output_step.with_suffix(".stp")
        # The public Python API and batch worker must preserve the same
        # explicit FBX scene as the CLI, not reinterpret a flattened mesh.
        from .reconstructors.multi_body import split_and_reconstruct_assembly
        a=split_and_reconstruct_assembly(input_path,output_step,cfg,stage_callback=stage_callback)
        bodies=a["bodies"];audit=a["delivery_audit"];dev=audit.get("deviation",{})
        counts=Counter()
        for b in bodies:counts.update(b.get("primitive_counts",{}))
        warnings=[w for b in bodies for w in b.get("warnings",[])]
        return ReconstructionReport(input_path=str(input_path),output_step=str(output_step),occ_backend=BACKEND,
            num_vertices=sum(b.get("num_vertices",0) for b in bodies),num_faces_in=sum(b.get("num_faces_in",0) for b in bodies),
            num_regions=sum(b.get("num_regions",0) for b in bodies),primitive_counts=dict(counts),
            fit_rms_mm=max((b.get("fit_rms_mm",0.) for b in bodies),default=0.),
            fit_max_mm=max((b.get("fit_max_mm",0.) for b in bodies),default=0.),
            brep_rms_mm=max(dev.get(k,{}).get("rms_mm",0.) for k in ("mesh_to_step","step_to_mesh")),
            brep_max_mm=max(dev.get(k,{}).get("max_mm",0.) for k in ("mesh_to_step","step_to_mesh")),
            brep_valid=bool(audit["brep_valid"]),is_solid=bool(audit["is_solid"]),volume_mm3=float(audit.get("volume_mm3",0.)),
            elapsed_sec=a["elapsed_sec"],warnings=warnings,delivery_audit=audit,quality_grade=a["quality_grade"],
            stage_seconds=a["stage_seconds"])
    requested_cfg=cfg
    output_step = Path(output_step)
    if output_step.suffix.lower() not in (".stp", ".step"):
        output_step = output_step.with_suffix(".stp")
    t0 = time.perf_counter()
    stage_seconds: dict[str,float] = {}
    last_stage=t0
    def stage_done(name):
        nonlocal last_stage
        now=time.perf_counter()
        stage_seconds[name]=now-last_stage
        last_stage=now
        if stage_callback is not None:
            stage_callback(name,stage_seconds[name])

    mesh = load_and_preprocess(input_path, cfg)
    stage_done("load_preprocess")
    # Scan-specific region pruning and regularization are more permissive
    # than the clean-CAD path. If the denoiser declined to change the
    # source, do not silently switch the segmentation algorithm anyway.
    # The original request is retained in mesh.preprocess_report.
    if not _scan_segmentation_trial:
        cfg=effective_geometry_config(mesh,cfg)
    # Explicit safe mode plus explicit verified reduction opt-in may
    # request a large reference before the previously expensive analytic
    # path. Otherwise the normal analytic-first pipeline is unchanged.
    if (cfg.safe_mode and cfg.enable_verified_reduced_reference and not qa_report_path
            and not _scan_segmentation_trial and 30000<=len(mesh.faces)<=150000
            and cfg.step_export_style=="single_solid"):
        from .export.delivery_recovery import recover_source_reference
        explicit_warnings=[]
        output_step.parent.mkdir(parents=True,exist_ok=True)
        reference=recover_source_reference(output_step,mesh,cfg,
            {"quality_grade":"F","brep_valid":False,"explicit_reference_first":True},
            explicit_warnings)
        stage_done("verified_reduced_candidate")
        if reference.get("reduced_reference_evidence") and reference.get("quality_grade")=="C":
            reference["analytic_fit_performed"]=False
            dev=reference["deviation"];fwd=dev["mesh_to_step"];rev=dev["step_to_mesh"]
            return ReconstructionReport(input_path=str(input_path),output_step=str(output_step),occ_backend=BACKEND,
                num_vertices=len(mesh.vertices),num_faces_in=len(mesh.faces),num_regions=0,
                primitive_counts={"reduced_reference_facets":reference["num_faces"]},
                fit_rms_mm=0.,fit_max_mm=0.,brep_rms_mm=fwd["rms_mm"],
                brep_max_mm=max(fwd["max_mm"],rev["max_mm"]),
                brep_valid=True,is_solid=True,volume_mm3=reference["volume_mm3"],
                elapsed_sec=time.perf_counter()-t0,brep_p95_mm=fwd["p95_mm"],brep_p99_mm=fwd["p99_mm"],
                eval_mode="verified_reduced_reference",warnings=explicit_warnings,
                delivery_audit=reference,quality_grade="C",analytic_fit_area_ratio=0.,
                stage_seconds=stage_seconds)
    regions, rag, _face_labels = segment_mesh(mesh, cfg)
    stage_done("segment")

    fits = {}
    for reg in regions:
        fit = fit_region_primitive(mesh, reg, cfg)
        if cfg.enable_freeform_fallback and fit.rms_error > cfg.rms_threshold_mm * 1.5:
            fit.ptype = PrimitiveType.FREEFORM
        fits[reg.region_id] = fit

    stage_done("fit")
    from .geometry.region_refinement import refine_automatic_regions
    regions, fits, rag, _face_labels = refine_automatic_regions(mesh, regions, fits, cfg)
    stage_done("region_refinement")

    reg_summary = {}
    if cfg.enable_regularization:
        reg_stats = regularize_primitives(mesh, regions, fits, cfg)
        reg_summary = dataclasses.asdict(reg_stats)

    # Rule-based feature recognition (hole arrays / bolt circles / coaxial groups)
    recognized_features: dict[str, Any] = {}
    try:
        from .reconstructors.feature_recognizer import recognize_features

        recognized_features = recognize_features(regions, fits, mesh.bbox_diag, mesh=mesh,tolerance_mm=cfg.rms_threshold_mm)
    except Exception as exc:
        recognized_features = {"error": f"{type(exc).__name__}: {exc}"}

    weighted_sq_err = 0.0
    total_area = 0.0
    max_fit_err = 0.0
    for reg in regions:
        fit = fits[reg.region_id]
        if fit.ptype != PrimitiveType.FREEFORM:
            weighted_sq_err += (fit.rms_error ** 2) * reg.area
            total_area += reg.area
            max_fit_err = max(max_fit_err, fit.max_error)

    fit_rms_mm = float(np.sqrt(weighted_sq_err / (total_area + 1e-12))) if total_area > 0 else 0.0

    stage_done("regularize_features")
    shape, brep_info = reconstruct_brep(mesh, regions, fits, cfg, rag=rag)
    stage_done("reconstruct")
    if recognized_features.get("error"):
        brep_info.setdefault("warnings", []).append("Feature recognition failed: " + recognized_features["error"])
    export_error = None
    try:
        export_step(shape, output_step, export_style=cfg.step_export_style, step_schema=cfg.step_schema)
    except Exception as exc:
        export_error = exc
    stage_done("export")
    # The sole public topology/solid verdict is the actual file audit.
    from .export.step_audit import audit_delivery, try_promote_closed_shell, try_repair_source_intersection_readback

    delivery = (audit_delivery(output_step, mesh, cfg.rms_threshold_mm) if export_error is None else
                {"brep_valid": False, "is_solid": False, "readable": False, "quality_grade": "F",
                 "error": f"{type(export_error).__name__}: {export_error}"})
    if any(str(w).startswith("解析圆柱分片修剪") for w in brep_info.get("warnings", [])):
        repaired_delivery = try_repair_source_intersection_readback(output_step, mesh, cfg, delivery)
        if repaired_delivery is not None:
            delivery = repaired_delivery
            brep_info.setdefault("warnings", []).append("Source-supported exact cylinder intersection repair passed independent STEP readback.")
    from .export.delivery_recovery import recover_source_reference
    freeform_fraction=1.-total_area/max(sum(float(r.area) for r in regions),1e-12)
    conflicts=recognized_features.get("source_resolution_conflicts",[])
    if conflicts:delivery["source_resolution_conflicts"]=conflicts
    delivery=recover_source_reference(output_step,mesh,cfg,delivery,
                         brep_info.setdefault("warnings",[]),freeform_fraction)
    if export_error is not None and "initial_invalid_readback" not in delivery:
        raise export_error
    promoted = False
    if (delivery.get("brep_valid") and not delivery.get("is_solid")
            and delivery.get("free_edges")==0 and "initial_invalid_readback" not in delivery
            and not delivery.get("source_reference_unsafe")):
        verified_promotion={}
        promoted = try_promote_closed_shell(output_step, mesh, cfg,verified_audit=verified_promotion)
        if promoted:
            delivery = verified_promotion or audit_delivery(output_step, mesh, cfg.rms_threshold_mm)
    delivery["closed_shell_promoted"] = promoted
    candidate_rejections=recognized_features.get("cylinder_candidate_rejections",[])
    if candidate_rejections:delivery["cylinder_candidate_rejections"]=candidate_rejections
    if conflicts:delivery["source_resolution_conflicts"]=conflicts
    degraded = [w for w in brep_info.get("warnings", [])
                if str(w).startswith(("FACETED_REFERENCE", "FACETED_REDUCED", "FACETED_INCOMPLETE", "REGION_UNREPRESENTED"))]
    if degraded:
        delivery["quality_grade"] = "C" if delivery.get("brep_valid") and not delivery.get("source_reference_unsafe") else "F"
        delivery.setdefault("quality_reasons", []).append("source region includes a faceted reference fallback, reduction or omission")
        delivery["degraded_regions"] = degraded

    delivery["pre_export"] = {k: brep_info[k] for k in
                              ("brep_valid", "is_solid", "volume_mm3") if k in brep_info}
    brep_info["brep_valid"] = bool(delivery.get("brep_valid"))
    brep_info["is_solid"] = bool(delivery.get("is_solid"))
    brep_info["volume_mm3"] = float(delivery.get("volume_mm3", 0.0))
    if delivery["quality_grade"] not in ("A", "B"):
        brep_info.setdefault("warnings", []).append(
            "STEP 交付等级 " + delivery["quality_grade"] + ": " +
            "; ".join(delivery.get("quality_reasons", [delivery.get("error", "readback failed")]))
        )

    stage_done("delivery_audit")
    elapsed = time.perf_counter() - t0
    prim_counts = dict(Counter(f.ptype.value for f in fits.values()))

    report = ReconstructionReport(
        input_path=str(input_path),
        output_step=str(output_step),
        occ_backend=BACKEND,
        num_vertices=len(mesh.vertices),
        num_faces_in=len(mesh.faces),
        num_regions=len(regions),
        primitive_counts=prim_counts,
        fit_rms_mm=fit_rms_mm,
        fit_max_mm=max_fit_err,
        brep_rms_mm=brep_info["brep_rms_mm"],
        brep_max_mm=brep_info["brep_max_mm"],
        brep_p95_mm=float(brep_info.get("brep_stats", {}).get("p95_mm", 0.0) or 0.0),
        brep_p99_mm=float(brep_info.get("brep_stats", {}).get("p99_mm", 0.0) or 0.0),
        eval_mode=str(brep_info.get("eval_mode", "hotspot")),
        brep_valid=brep_info["brep_valid"],
        is_solid=brep_info["is_solid"],
        volume_mm3=brep_info["volume_mm3"],
        elapsed_sec=elapsed,
        regularization_summary=reg_summary,
        fillets_rebuilt=brep_info.get("fillets_rebuilt", 0),
        freeform_faces=prim_counts.get(PrimitiveType.FREEFORM.value, 0),
        recognized_features_summary=dict(recognized_features.get("feature_counts", {})),
        warnings=brep_info["warnings"],
        delivery_audit=delivery,
        quality_grade=delivery["quality_grade"],
        analytic_fit_area_ratio=total_area / max(sum(float(r.area) for r in regions), 1e-12),
        stage_seconds=stage_seconds,
    )

    # When scan denoising was explicitly requested but declined, the
    # clean-CAD path is always tried first. A rejected/reference result on
    # a small noisy mesh may still benefit from scan-style segmentation.
    # Evaluate that alternative in a separate file and only keep it when
    # independent source evidence shows an improvement; never regress a
    # verified A/B or use an unverified shape to save time.
    if (not _scan_segmentation_trial and requested_cfg.enable_denoising
            and not cfg.enable_denoising and not requested_cfg.safe_mode
            and report.quality_grade not in ("A","B") and len(mesh.faces)<=3000):
        import tempfile,os,shutil
        from .export.delivery_recovery import gross_source_mismatch
        def metrics(q):
            d=q.delivery_audit.get("deviation",{})
            worst=max(d.get("mesh_to_step",{}).get("max_mm",float("inf")),
                      d.get("step_to_mesh",{}).get("max_mm",float("inf")))
            return worst,d.get("bbox_max_difference_mm",float("inf"))
        try:
            with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                alt=Path(root)/output_step.name
                alt_qa=Path(root)/"source_audit.html" if qa_report_path else None
                candidate=convert_mesh_to_step(input_path,alt,requested_cfg,qa_report_path=alt_qa,
                                                _scan_segmentation_trial=True)
                old_max,old_box=metrics(report);new_max,new_box=metrics(candidate)
                a,b=report.delivery_audit,candidate.delivery_audit
                tol=cfg.rms_threshold_mm
                better=(candidate.quality_grade in ("A","B") or
                        (candidate.quality_grade=="C" and candidate.brep_valid and not
                         gross_source_mismatch(b,tol) and
                         (report.quality_grade=="F" or
                          (new_max<=max(old_max,tol) and new_box<=max(old_box,tol) and
                           (not report.is_solid and candidate.is_solid or
                            (candidate.is_solid==report.is_solid and
                            b.get("analytic_area_ratio",0)>a.get("analytic_area_ratio",0)+.15 and
                            b.get("num_faces",0)<a.get("num_faces",0)))))))
                # For an explicitly requested scan reconstruction, a
                # completely analytic closed C candidate can be preferable
                # to a triangulated closed C reference despite a small
                # increase within the documented scan-noise band. Keep all
                # source A/B thresholds unchanged and require broad error
                # and volume to remain bounded; this choice stays grade C.
                dev=b.get("deviation",{})
                scan_analytic=(candidate.quality_grade=="C" and report.quality_grade=="C"
                    and candidate.is_solid and report.is_solid and candidate.brep_valid
                    and not gross_source_mismatch(b,tol)
                    and new_max<=2.*tol and new_box<=2.*tol
                    and max(dev.get("mesh_to_step",{}).get("p95_mm",float("inf")),
                            dev.get("step_to_mesh",{}).get("p95_mm",float("inf")))<=tol
                    and (dev.get("volume_relative_difference") if dev.get("volume_relative_difference") is not None else 1.)<=.01
                    and b.get("analytic_area_ratio",0)>0.999
                    and b.get("num_faces",0)<a.get("num_faces",0)*.5
                    and not any(str(w).startswith(("FACETED_REFERENCE","FACETED_REDUCED","FACETED_INCOMPLETE","REGION_UNREPRESENTED")) for w in candidate.warnings))
                if (better or scan_analytic) and alt.is_file():
                    initial=report.delivery_audit
                    os.replace(alt,output_step)
                    feature=alt.with_suffix(".features.json")
                    if feature.is_file():shutil.copy2(feature,output_step.with_suffix(".features.json"))
                    if qa_report_path and alt_qa.is_file():shutil.copy2(alt_qa,qa_report_path)
                    candidate.output_step=str(output_step)
                    candidate.elapsed_sec=time.perf_counter()-t0
                    candidate.delivery_audit["initial_clean_segmentation"]=initial
                    candidate.warnings.append("Explicit scan segmentation alternate passed independent source fidelity and topology comparison.")
                    return candidate
        except Exception as exc:
            report.warnings.append("Scan segmentation alternate declined: "+str(exc))
        report.elapsed_sec=time.perf_counter()-t0

    if (recognized_features.get("features") or recognized_features.get("source_resolution_conflicts")
            or recognized_features.get("cylinder_candidate_rejections")):
        try:
            sidecar = Path(output_step).with_suffix(".features.json")
            sidecar.write_text(
                json.dumps(recognized_features, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    if qa_report_path:
        from .export.qa_report import export_qa_report_html
        errs = _compute_vertex_fit_errors(mesh, regions, fits)
        export_qa_report_html(report, regions, fits, errs, qa_report_path)

    return report
