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



def _assembly_reconstruction_report(a, input_path, output_step, backend, *, source_mesh_metrics=False):
    BACKEND=backend
    bodies=a["bodies"];audit=a["delivery_audit"];dev=audit.get("deviation",{})
    counts=Counter()
    for b in bodies:counts.update(b.get("primitive_counts",{}))
    warnings=[w for b in bodies for w in b.get("warnings",[])]
    # STL's legacy brep_rms_mm is the pre-export fit/evaluation metric,
    # not independent bidirectional STEP readback RMS. Keep that public
    # meaning across the component route; actual STEP acceptance is
    # exclusively delivery_audit. FBX already exposed readback metrics.
    if source_mesh_metrics:
        rms=max((float(b.get("brep_rms_mm",0.)) for b in bodies),default=0.)
        maximum=max((float(b.get("brep_max_mm",0.)) for b in bodies),default=0.)
        mode="assembly_component_preexport"
    else:
        rms=max(dev.get(k,{}).get("rms_mm",0.) for k in ("mesh_to_step","step_to_mesh"))
        maximum=max(dev.get(k,{}).get("max_mm",0.) for k in ("mesh_to_step","step_to_mesh"))
        mode="assembly_delivery_readback"
    return ReconstructionReport(input_path=str(input_path),output_step=str(output_step),occ_backend=BACKEND,
        num_vertices=sum(b.get("num_vertices",0) for b in bodies),num_faces_in=sum(b.get("num_faces_in",0) for b in bodies),
        num_regions=sum(b.get("num_regions",0) for b in bodies),primitive_counts=dict(counts),
        fit_rms_mm=max((b.get("fit_rms_mm",0.) for b in bodies),default=0.),
        fit_max_mm=max((b.get("fit_max_mm",0.) for b in bodies),default=0.),
        brep_rms_mm=rms,brep_max_mm=maximum,eval_mode=mode,
        brep_valid=bool(audit["brep_valid"]),is_solid=bool(audit["is_solid"]),volume_mm3=float(audit.get("volume_mm3",0.)),
        elapsed_sec=a["elapsed_sec"],warnings=warnings,delivery_audit=audit,quality_grade=a["quality_grade"],
        stage_seconds=a["stage_seconds"])


def _verified_positive_stl_components(mesh, input_path, cfg):
    """Recognize an unambiguous source assembly without guessing cavities.

    A fast normalized adjacency count avoids re-reading single-component
    STL. On multiple components, verify original raw winding independently;
    never classify inward shells or open pieces as positive material.
    """
    if (Path(input_path).suffix.lower()!=".stl" or not cfg.auto_split_positive_stl
            or not mesh.is_watertight or getattr(mesh,"preprocess_report",{}).get("geometry_repair_applied")
            or cfg.enable_denoising or cfg.fill_holes or cfg.enable_spike_removal):
        return None
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    adj=mesh.face_adjacency
    if not len(adj):return None
    graph=coo_matrix((np.ones(len(adj),np.int8),(adj[:,0],adj[:,1])),shape=(len(mesh.faces),len(mesh.faces))).tocsr()
    count=connected_components(graph,directed=False,return_labels=False)
    if not 2<=count<=1000:return None
    from .io.mesh_loader import _weld_and_split_stl_components_fast
    from .reconstructors.void_shells import oriented_source_shells
    parts=_weld_and_split_stl_components_fast(Path(input_path),cfg.input_unit)
    if parts is None or len(parts)!=count or sum(len(f) for _,f in parts)!=len(mesh.faces):
        return None
    for v,f in parts:
        shells=oriented_source_shells(v,f)
        if len(shells)!=1 or shells[0]["volume"]<=0:return None
    return parts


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
        from .reconstructors.multi_body import split_and_reconstruct_assembly
        a=split_and_reconstruct_assembly(input_path,output_step,cfg,stage_callback=stage_callback)
        return _assembly_reconstruction_report(a,input_path,output_step,BACKEND)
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
    positive_parts=_verified_positive_stl_components(mesh,input_path,cfg)
    if positive_parts is not None:
        from .reconstructors.multi_body import split_and_reconstruct_assembly
        a=split_and_reconstruct_assembly(input_path,output_step,cfg,use_instancing=False,
                            stage_callback=stage_callback,_verified_stl_parts=positive_parts)
        return _assembly_reconstruction_report(a,input_path,output_step,BACKEND,source_mesh_metrics=True)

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
    # Large disconnected STL with open source fragments is not a
    # recoverable closed assembly. Process its actual edge-connected
    # source groups independently before costly global reconstruction,
    # without inferring cavities or a source hierarchy. Preserve
    # positive closed components and exact open-reference boundaries.
    # The whole output remains C after actual XDE readback.
    if (not _scan_segmentation_trial and not cfg.safe_mode
            and cfg.auto_split_positive_stl and cfg.step_export_style=="single_solid"
            and Path(input_path).suffix.lower()==".stl" and not mesh.is_watertight
            and 12000<len(mesh.faces)<=60000):
        from .reconstructors.mixed_source_reference import build_mixed_stl_reference
        candidate=build_mixed_stl_reference(input_path,mesh,cfg,output_step,native_attempts=True)
        stage_done("mixed_source_connected_reference")
        if candidate is not None:
            candidate["preprocessing"]=mesh.preprocess_report or {}
            candidate["analytic_fit_performed"]=False
            dev=candidate["deviation"];fwd=dev["mesh_to_step"];rev=dev["step_to_mesh"]
            report=ReconstructionReport(input_path=str(input_path),output_step=str(output_step),occ_backend=BACKEND,
                num_vertices=len(mesh.vertices),num_faces_in=len(mesh.faces),num_regions=0,
                primitive_counts={},fit_rms_mm=0.,fit_max_mm=0.,
                brep_rms_mm=max(fwd["rms_mm"],rev["rms_mm"]),brep_max_mm=max(fwd["max_mm"],rev["max_mm"]),
                brep_valid=True,is_solid=False,volume_mm3=float(candidate.get("volume_mm3",0.)),
                elapsed_sec=time.perf_counter()-t0,eval_mode="mixed_source_component_reference_readback",
                warnings=["FACETED_REFERENCE: independent source-connected STL fragments verified by actual STEP readback; no original hierarchy inferred, incomplete source is not a recovered solid.",
                          "No global analytic fit metric is reported; the actual per-component geometry and topology results are authoritative."],
                delivery_audit=candidate,quality_grade="C",analytic_fit_area_ratio=0.,stage_seconds=stage_seconds)
            if qa_report_path:
                from .export.qa_report import export_qa_report_html
                export_qa_report_html(report,[],{},None,qa_report_path)
            return report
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

    # Preserve original measured fits only for a bounded, closed, dense
    # toroidal engineering source. If ordinary native/NURBS reconstruction
    # fails, raw measured fits can prove a compact source-indexed alternate
    # without inheriting snapped nominal dimensions.
    raw_large_fits=None
    if (50000<len(mesh.faces)<=80000 and 2<=len(regions)<=350
            and not cfg.safe_mode and not cfg.enable_denoising and cfg.enable_freeform_fallback
            and cfg.step_export_style=="single_solid"
            and getattr(mesh,"is_watertight",False)
            and not (mesh.preprocess_report or {}).get("geometry_repair_applied")
            and any(f.ptype==PrimitiveType.TORUS for f in fits.values())):
        import copy
        raw_large_fits=copy.deepcopy(fits)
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
    reconstruction_error = None
    dense_delivery = None
    dense_source_info = None
    dense_attempt = None
    # Native analytic fitting was already attempted above. A dense volume
    # with predominantly unsupported/freeform regions can take a bounded
    # measured-chart alternate instead of fragmenting into thousands of
    # unverified guessed patches. Select it only after actual STEP audit.
    analytic_area_ratio=total_area/max(sum(float(r.area) for r in regions),1e-12)
    if (100000<=len(mesh.faces)<=500000 and analytic_area_ratio<.7 and len(regions)>=96
            and not cfg.safe_mode and not cfg.enable_denoising
            and cfg.enable_freeform_fallback and cfg.step_export_style=="single_solid"):
        import os,tempfile
        from .reconstructors.dense_source_body import build_dense_measured_source_body
        from .export.step_audit import audit_delivery
        dense_attempt={"status":"declined","analytic_fit_area_ratio":float(analytic_area_ratio)}
        try:
            candidate=build_dense_measured_source_body(mesh,cfg,stage_callback=stage_callback)
            if candidate is not None:
                dense_shape,dense_source_info=candidate
                output_step.parent.mkdir(parents=True,exist_ok=True)
                with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                    alt=Path(root)/output_step.name
                    export_step(dense_shape,alt,export_style=cfg.step_export_style,step_schema=cfg.step_schema)
                    verified=audit_delivery(alt,mesh,cfg.rms_threshold_mm)
                    d=verified.get("deviation",{})
                    facets=int(dense_source_info.get("faceted_source_triangles",0))
                    strict_reference=(facets>0 and verified.get("is_solid") and verified.get("brep_valid")
                        and verified.get("num_solids")==1 and verified.get("free_edges")==0
                        and verified.get("invalid_faces")==0 and d.get("source_watertight")
                        and d.get("source_connected_components")==1
                        and d.get("volume_relative_difference",float("inf"))<=.01
                        and d.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm
                        and max(d.get(k,{}).get("max_mm",float("inf")) for k in ("mesh_to_step","step_to_mesh"))+d.get("brep_tessellation_deflection_mm",float("inf"))<=cfg.rms_threshold_mm)
                    if (verified["quality_grade"] in ("A","B") and not facets or strict_reference) and verified["is_solid"] and verified["num_faces"]==dense_source_info["native_faces"]:
                        if facets:
                            verified["quality_grade"]="C"
                            verified.setdefault("quality_reasons",[]).append("explicit bounded source facet residual; native reverse not complete")
                        os.replace(alt,output_step)
                        dense_delivery=verified
                        dense_attempt["status"]="verified"
                    else:
                        dense_attempt["status"]="rejected_readback"
                        dense_attempt["quality_grade"]=verified.get("quality_grade")
                        dense_attempt["quality_reasons"]=verified.get("quality_reasons",[])
        except Exception as exc:
            dense_attempt["status"]="error"
            dense_attempt["reason"]=f"{type(exc).__name__}: {exc}"
            dense_delivery=None
        stage_done("dense_measured_candidate")
    # A moderate, source-conformed high-detail volume may otherwise spend
    # minutes fragmenting native faces. Try a bounded source-native chart
    # transaction first, not global faceting. Only accept all-native A/B
    # or an explicitly marked C with <=0.5% source area of exact residual.
    # All actual readback and source identity tolerances stay unchanged.
    chart_early_attempt=None
    if (dense_delivery is None and 25000<len(mesh.faces)<=50000
            and 2<=len(regions)<=200 and not cfg.safe_mode and not cfg.enable_denoising
            and cfg.enable_freeform_fallback and cfg.step_export_style=="single_solid"
            and getattr(mesh,"is_watertight",False)
            and (mesh.preprocess_report or {}).get("source_topology_conformance")
            and not (mesh.preprocess_report or {}).get("geometry_repair_applied")):
        import os,tempfile
        from .reconstructors.source_analytic_charts import build_analytic_charts
        from .export.step_audit import audit_delivery
        chart_early_attempt={"status":"declined"}
        try:
            candidate=build_analytic_charts(mesh,regions,fits,tol=cfg.rms_threshold_mm*.7,
                compact=False,return_evidence=True,allow_reference_residual=True)
            if candidate is not None:
                chart_shape,chart_info=candidate
                facets=int(chart_info.get("faceted_source_triangles",0))
                if chart_info.get("faceted_source_area_ratio",1.)<=.005:
                    output_step.parent.mkdir(parents=True,exist_ok=True)
                    with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                        alt=Path(root)/output_step.name
                        export_step(chart_shape,alt,export_style=cfg.step_export_style,step_schema=cfg.step_schema)
                        verified=audit_delivery(alt,mesh,cfg.rms_threshold_mm)
                        d=verified.get("deviation",{})
                        deviation=max(d.get(k,{}).get("max_mm",float("inf")) for k in ("mesh_to_step","step_to_mesh"))
                        strict=(verified.get("is_solid") and verified.get("brep_valid")
                            and verified.get("num_solids")==1 and verified.get("free_edges")==0
                            and verified.get("invalid_faces")==0 and d.get("source_watertight")
                            and d.get("source_connected_components")==1
                            and d.get("volume_relative_difference") is not None and d["volume_relative_difference"]<=.01
                            and d.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm
                            and deviation+d.get("brep_tessellation_deflection_mm",float("inf"))+
                                d.get("source_topology_conformance_allowance_mm",0.)<=cfg.rms_threshold_mm
                            and verified.get("num_faces")==chart_info["native_faces"]
                            and chart_info["source_triangle_coverage"]==len(mesh.faces))
                        if strict and (facets or verified["quality_grade"] in ("A","B")):
                            if facets:
                                verified["quality_grade"]="C"
                                verified.setdefault("quality_reasons",[]).append("explicit source-indexed native charts with exact source residual; not reverse success")
                            os.replace(alt,output_step)
                            dense_shape=chart_shape;dense_delivery=verified;dense_source_info=chart_info
                            dense_delivery["source_indexed_mixed_reference" if facets else "source_indexed_native_reconstruction"]=chart_info
                            chart_early_attempt["status"]="verified"
                        else:chart_early_attempt["status"]="rejected_readback"
        except Exception as exc:
            chart_early_attempt={"status":"error","reason":f"{type(exc).__name__}: {exc}"}
        stage_done("bounded_source_indexed_candidate")
    from .reconstructors.feature_surfaces import ReferenceBudgetExceeded
    try:
        if dense_delivery is not None:
            shape=dense_shape
            d=dense_delivery["deviation"];f=d["mesh_to_step"];r=d["step_to_mesh"]
            brep_info={"brep_valid":True,"is_solid":True,"volume_mm3":dense_delivery["volume_mm3"],
                "brep_rms_mm":max(f["rms_mm"],r["rms_mm"]),"brep_max_mm":max(f["max_mm"],r["max_mm"]),
                "brep_stats":{"p95_mm":max(f["p95_mm"],r["p95_mm"]),"p99_mm":max(f["p99_mm"],r["p99_mm"])},
                "eval_mode":"dense_source_measured_step_readback","warnings":(["FACETED_REFERENCE: exact bounded source residual; not reverse success."] if dense_source_info.get("faceted_source_triangles") else [])}
            if chart_early_attempt and chart_early_attempt.get("status")=="verified":
                brep_info["eval_mode"]="bounded_source_indexed_native_step_readback"
            else:
                dense_delivery["dense_source_measured_reconstruction"]=dense_source_info
        else:
            shape, brep_info = reconstruct_brep(mesh, regions, fits, cfg, rag=rag)
    except ReferenceBudgetExceeded as exc:
        if (not getattr(mesh,"is_watertight",False)
                or (getattr(mesh,"preprocess_report",None) or {}).get("geometry_repair_applied")
                or cfg.step_export_style!="single_solid"
                or not 12000<len(mesh.faces)<=min(25000,int(cfg.max_speculative_region_faces))):
            raise
        # A rejected local region may exceed the legacy local faceting
        # budget even though the entire original source is a moderate-size
        # closed volume. Do not export a partial approximation. Submit the
        # original source to the strictly verified exact C-rescue transaction.
        reconstruction_error=exc
        shape=None
        output_step.parent.mkdir(parents=True,exist_ok=True)
        brep_info={"brep_valid":False,"is_solid":False,"volume_mm3":0.,
                   "brep_rms_mm":0.,"brep_max_mm":0.,
                   "warnings":["Analytic reconstruction exhausted a local reference budget: "+str(exc)]}
    stage_done("reconstruct")
    if recognized_features.get("error"):
        brep_info.setdefault("warnings", []).append("Feature recognition failed: " + recognized_features["error"])
    export_error = reconstruction_error
    if reconstruction_error is None and dense_delivery is None:
        try:
            export_step(shape, output_step, export_style=cfg.step_export_style, step_schema=cfg.step_schema)
        except Exception as exc:
            export_error = exc
    stage_done("export")
    # The sole public topology/solid verdict is the actual file audit.
    from .export.step_audit import audit_delivery, try_promote_closed_shell, try_repair_source_intersection_readback

    delivery = dense_delivery if dense_delivery is not None else (audit_delivery(output_step, mesh, cfg.rms_threshold_mm) if export_error is None else
                {"brep_valid": False, "is_solid": False, "readable": False, "quality_grade": "F",
                 "error": f"{type(export_error).__name__}: {export_error}"})
    if any(str(w).startswith("解析圆柱分片修剪") for w in brep_info.get("warnings", [])):
        repaired_delivery = try_repair_source_intersection_readback(output_step, mesh, cfg, delivery)
        if repaired_delivery is not None:
            delivery = repaired_delivery
            brep_info.setdefault("warnings", []).append("Source-supported exact cylinder intersection repair passed independent STEP readback.")
    # A closed measured analytic source can be reconstructed with original
    # boundary identity if conventional independent face trimming failed.
    # Do not disturb an already accepted native delivery.
    if (dense_delivery is None and delivery.get("quality_grade") in ("C","F")
            and 500<=len(mesh.faces)<=25000 and 2<=len(regions)<=200
            and not cfg.safe_mode and not cfg.enable_denoising
            and cfg.step_export_style=="single_solid"
            and all(f.ptype in (PrimitiveType.PLANE,PrimitiveType.CYLINDER,PrimitiveType.CONE) for f in fits.values())):
        import os,tempfile
        from .reconstructors.source_analytic_charts import build_analytic_charts
        initial={k:delivery.get(k) for k in ("quality_grade","num_faces","free_edges","invalid_faces","error")}
        for compact in (True,False):
            try:
                result=build_analytic_charts(mesh,regions,fits,tol=cfg.rms_threshold_mm*.7,
                                             compact=compact,return_evidence=True)
                if result is None:continue
                candidate_shape,evidence=result
                output_step.parent.mkdir(parents=True,exist_ok=True)
                with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                    alt=Path(root)/output_step.name
                    export_step(candidate_shape,alt,export_style=cfg.step_export_style,step_schema=cfg.step_schema)
                    verified=audit_delivery(alt,mesh,cfg.rms_threshold_mm)
                    if (verified.get("quality_grade") not in ("A","B")
                            or verified.get("num_faces")!=evidence["native_faces"]
                            or evidence["source_triangle_coverage"]!=len(mesh.faces)):
                        continue
                    os.replace(alt,output_step)
                    delivery=verified
                    delivery["source_indexed_analytic_reconstruction"]=evidence
                    delivery["initial_analytic_readback"]=initial
                    d=delivery["deviation"];f=d["mesh_to_step"];r=d["step_to_mesh"]
                    brep_info.update({"brep_valid":True,"is_solid":True,"volume_mm3":delivery["volume_mm3"],
                        "brep_rms_mm":max(f["rms_mm"],r["rms_mm"]),"brep_max_mm":max(f["max_mm"],r["max_mm"]),
                        "brep_stats":{"p95_mm":max(f["p95_mm"],r["p95_mm"]),"p99_mm":max(f["p99_mm"],r["p99_mm"])},
                        "eval_mode":"source_indexed_analytic_step_readback",
                        "warnings":["Source-indexed native analytic reconstruction passed independent STEP readback."]})
                    export_error=None
                    reconstruction_error=None
                    break
            except Exception:
                continue
        stage_done("source_indexed_analytic_candidate")
    # Native source charts with explicitly measured residual facets are
    # preferable to a wholly faceted reference when native recovery
    # failed. This is always C, not successful reverse engineering.
    mixed_reference_selected=False
    # A reference containing residual facets is not an upgrade over an
    # already closed native reconstruction, even if coarse source chords
    # prevent that native result from earning A/B. Preserve the native
    # alternative and let the existing delivery recovery reject any gross
    # mismatch rather than silently replacing native geometry with facets.
    has_reference_facets=any(str(w).startswith(("FACETED_REFERENCE","FACETED_REDUCED","FACETED_INCOMPLETE","REGION_UNREPRESENTED"))
                             for w in brep_info.get("warnings",[]))
    closed_native_candidate=(delivery.get("is_solid") and delivery.get("brep_valid")
                             and delivery.get("num_solids")==1 and delivery.get("free_edges")==0
                             and not has_reference_facets
                             and not any("triangular planar facets" in str(x) for x in delivery.get("quality_reasons",[])))
    if (dense_delivery is None and not closed_native_candidate and delivery.get("quality_grade") in ("C","F")
            and 500<=len(mesh.faces)<=25000 and 2<=len(regions)<=200
            and not cfg.safe_mode and not cfg.enable_denoising and cfg.step_export_style=="single_solid"
            and getattr(mesh,"is_watertight",False)
            and not (mesh.preprocess_report or {}).get("geometry_repair_applied")):
        import os,tempfile
        from .reconstructors.source_analytic_charts import build_analytic_charts
        initial={k:delivery.get(k) for k in ("quality_grade","num_faces","free_edges","invalid_faces","error")}
        skip_native_height_retry=False
        large_projected=bool(cfg.enable_freeform_fallback and 12000<=len(mesh.faces)<=25000 and
                             any(len(r.face_indices)>10000 for r in regions))
        # A continuously re-proven measured residual strip is an
        # alternate, not a replacement of previously good native charts.
        # If its final actual STEP readback fails, retry the unchanged
        # ordinary chart candidate. If no strip was accepted the retry
        # would be identical and is skipped.
        strip_possible=bool(cfg.enable_freeform_fallback and not large_projected and
                             500<=len(mesh.faces)<=25000 and
                             any(f.ptype==PrimitiveType.CYLINDER for f in fits.values()))
        candidates=([(True,True,True,False,False,False,False)] if large_projected else [])
        if strip_possible:
            candidates.extend([(True,True,False,True,True,True,True),(True,True,False,True,True,True,False),(True,True,False,True,True,False,False),(True,True,False,True,False,False,False)])
        candidates += [(True,True,False,False,False,False,True),(True,True,False,False,False,False,False),(True,False,False,False,False,False,False),(False,False,False,False,False,False,False)]
        skip_strip_retry=False
        skip_group_retry=False
        skip_terminal_retry=False
        candidates=[(*flags,frontier,shared,connected) for flags in candidates for frontier,shared,connected in (((True,True,True),(True,True,False),(True,False,False),(False,False,False)) if flags[-1] else ((False,False,False),))]
        skip_connected_retry=set()
        skip_shared_retry=set()
        skip_frontier_retry=set()
        skip_final_retry=set()
        for with_residual_recovery,with_height_extension,with_projected,with_strips,with_groups,with_terminal,with_final,with_frontier,with_shared,with_connected in candidates:
            retry_key=(with_residual_recovery,with_height_extension,with_projected,with_strips,with_groups,with_terminal)
            frontier_key=(*retry_key,with_final)
            shared_key=(*frontier_key,with_frontier)
            connected_key=(*shared_key,with_shared)
            if not with_connected and connected_key in skip_connected_retry:continue
            if not with_shared and shared_key in skip_shared_retry:continue
            if not with_frontier and frontier_key in skip_frontier_retry:continue
            if not with_final and retry_key in skip_final_retry:continue
            if skip_terminal_retry and with_groups and not with_terminal:continue
            if skip_group_retry and with_strips and not with_groups:continue
            if skip_strip_retry and with_residual_recovery and with_height_extension and not with_projected and not with_strips:continue
            if skip_native_height_retry and with_residual_recovery and not with_height_extension and not with_projected:continue
            try:
                result=build_analytic_charts(mesh,regions,fits,tol=cfg.rms_threshold_mm*.7,
                            compact=False,return_evidence=True,allow_reference_residual=True,recover_residual=with_residual_recovery,recover_heightfields=with_height_extension,recover_projected=with_projected,recover_measured_strips=with_strips,recover_heightfield_groups=with_groups,recover_terminal=with_terminal,recover_final_patches=with_final,recover_frontier=with_frontier,recover_shared_terminal_packets=with_shared,recover_connected_terminal_packets=with_connected)
                strip_changed=False
                group_changed=False
                terminal_changed=False
                final_changed=False
                frontier_changed=False
                shared_changed=False
                connected_changed=False
                if result is not None:
                    candidate_shape,evidence=result
                    strip_changed=any(p.get("kind") in ("measured_residual_cylindrical_strip","measured_residual_freeform_extrusion") for p in evidence.get("residual_analytic_proofs",[]))
                    connected_changed=any(p.get("kind") in ("frontier_residual_original_measured_cylinder","frontier_residual_refit_measured_cylinder","frontier_residual_measured_connected_terminal_heightfield") for p in evidence.get("residual_analytic_proofs",[]))
                    shared_changed=any(p.get("kind")=="frontier_residual_shared_owner_terminal_packet" for p in evidence.get("residual_analytic_proofs",[]))
                    frontier_changed=any(str(p.get("kind","")).startswith("frontier_residual_") for p in evidence.get("residual_analytic_proofs",[]))
                    final_changed=any(str(p.get("kind","")).startswith("final_residual_") for p in evidence.get("residual_analytic_proofs",[]))
                    terminal_changed=any(str(p.get("kind","")).startswith("terminal_") for p in evidence.get("residual_analytic_proofs",[]))
                    group_changed=any(p.get("kind")=="measured_heightfield_connected_group_extension" for p in evidence.get("residual_analytic_proofs",[]))
                    changed=bool(evidence.get('residual_analytic_proofs'))
                    extended_height=any(p.get('kind')=='measured_heightfield_extension' for p in evidence.get('residual_analytic_proofs',[]))
                    residual=int(evidence.get("faceted_source_triangles",0))
                    native_types=evidence["pre_export"]["surface_types"]
                    native_curves=sum(int(native_types.get(k,0)) for k in ("GeomAbs_Cylinder","GeomAbs_Cone","GeomAbs_Sphere","GeomAbs_Torus","GeomAbs_BSplineSurface"))
                    if native_curves>0:
                        output_step.parent.mkdir(parents=True,exist_ok=True)
                        with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                            alt=Path(root)/output_step.name
                            export_step(candidate_shape,alt,export_style=cfg.step_export_style,step_schema=cfg.step_schema)
                            verified=audit_delivery(alt,mesh,cfg.rms_threshold_mm)
                            d=verified.get("deviation",{})
                            deviation=max(d.get(k,{}).get("max_mm",float("inf")) for k in ("mesh_to_step","step_to_mesh"))
                            deflection=d.get("brep_tessellation_deflection_mm",float("inf"))
                            source_allowance=d.get("source_topology_conformance_allowance_mm",0.)
                            strict=(verified.get("is_solid") and verified.get("brep_valid")
                                    and verified.get("num_solids")==1 and verified.get("free_edges")==0
                                    and verified.get("invalid_faces")==0 and d.get("source_watertight")
                                    and d.get("source_connected_components")==1
                                    and d.get("volume_relative_difference",float("inf")) is not None
                                    and d["volume_relative_difference"]<=.01
                                    and d.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm
                                    and deviation+deflection+source_allowance<=cfg.rms_threshold_mm
                                    and verified.get("num_faces")==evidence["native_faces"]
                                    and evidence["source_triangle_coverage"]==len(mesh.faces))
                            prior=delivery.get("deviation",{})
                            prior_error=max(prior.get(k,{}).get("max_mm",float("inf")) for k in ("mesh_to_step","step_to_mesh"))+prior.get("brep_tessellation_deflection_mm",float("inf"))+prior.get("source_topology_conformance_allowance_mm",0.)
                            prior_good=(delivery.get("is_solid") and delivery.get("brep_valid") and prior_error<=cfg.rms_threshold_mm
                                        and delivery.get("num_faces",float("inf"))<=verified.get("num_faces",0))
                            if strict and ((residual and not prior_good) or (not residual and verified["quality_grade"] in ("A","B"))):
                                if residual:
                                    verified["quality_grade"]="C"
                                    verified.setdefault("quality_reasons",[]).append("explicit source-indexed native charts with exact source residual; not reverse success")
                                os.replace(alt,output_step);delivery=verified
                                delivery["source_indexed_mixed_reference" if residual else "source_indexed_native_reconstruction"]=evidence
                                delivery["initial_analytic_readback"]=initial
                                f=d["mesh_to_step"];r=d["step_to_mesh"]
                                brep_info.update({"brep_valid":True,"is_solid":True,"volume_mm3":delivery["volume_mm3"],
                                    "brep_rms_mm":max(f["rms_mm"],r["rms_mm"]),"brep_max_mm":deviation,
                                    "brep_stats":{"p95_mm":max(f["p95_mm"],r["p95_mm"]),"p99_mm":max(f["p99_mm"],r["p99_mm"])},
                                    "eval_mode":"source_indexed_mixed_reference_step_readback" if residual else "source_indexed_native_step_readback",
                                    "warnings":[f"FACETED_REFERENCE: source-indexed native charts with {residual} exact residual source triangles; not reverse success."] if residual else []})
                                mixed_reference_selected=True;export_error=None;reconstruction_error=None
                                break
                # A declined or poorly audited projected route does not
                # replace the previously available native/mixed search.
                if with_projected:
                    continue
                # On failed independent readback of a grouped extension,
                # retry the original strips without group absorption.
                if with_connected:
                    if connected_changed:continue
                    skip_connected_retry.add(connected_key)
                if with_shared:
                    if shared_changed:continue
                    skip_shared_retry.add(shared_key)
                if with_frontier:
                    if frontier_changed:continue
                    skip_frontier_retry.add(frontier_key)
                if with_final:
                    if final_changed:continue
                    skip_final_retry.add(retry_key)
                if with_terminal:
                    if terminal_changed:continue
                    skip_terminal_retry=True
                if with_groups:
                    if group_changed:continue
                    skip_group_retry=True
                if with_strips:
                    if strip_changed:continue
                    skip_strip_retry=True
                if result is None or not changed:
                    break
                if with_height_extension and not extended_height:
                    # The first candidate already had no height-field
                    # extension; the middle retry would be identical.
                    skip_native_height_retry=True
            except Exception:
                pass
        stage_done("source_indexed_mixed_reference_candidate")
    from .export.delivery_recovery import recover_source_reference
    freeform_fraction=1.-total_area/max(sum(float(r.area) for r in regions),1e-12)
    conflicts=recognized_features.get("source_resolution_conflicts",[])
    if conflicts:delivery["source_resolution_conflicts"]=conflicts
    if dense_delivery is None and not mixed_reference_selected:
        delivery=recover_source_reference(output_step,mesh,cfg,delivery,
                         brep_info.setdefault("warnings",[]),freeform_fraction)
    if export_error is not None and "initial_invalid_readback" not in delivery:
        raise export_error
    if reconstruction_error is not None:
        d=delivery.get("deviation",{})
        forward=d.get("mesh_to_step",{});reverse=d.get("step_to_mesh",{})
        brep_info["brep_rms_mm"]=max(float(forward.get("rms_mm",0.)),float(reverse.get("rms_mm",0.)))
        brep_info["brep_max_mm"]=max(float(forward.get("max_mm",0.)),float(reverse.get("max_mm",0.)))
        brep_info["eval_mode"]="independent_source_reference_readback"
    promoted = False
    if (delivery.get("brep_valid") and not delivery.get("is_solid")
            and delivery.get("free_edges")==0 and "initial_invalid_readback" not in delivery
            and not delivery.get("source_reference_unsafe")):
        verified_promotion={}
        promoted = try_promote_closed_shell(output_step, mesh, cfg,verified_audit=verified_promotion)
        if promoted:
            delivery = verified_promotion or audit_delivery(output_step, mesh, cfg.rms_threshold_mm)
    delivery["closed_shell_promoted"] = promoted
    if chart_early_attempt is not None:
        delivery["bounded_source_indexed_candidate"]=chart_early_attempt
    if dense_attempt is not None:
        delivery["dense_source_candidate"]=dense_attempt
    if brep_info.get("source_ring_meridian"):
        delivery["source_ring_meridian"] = brep_info["source_ring_meridian"]
    candidate_rejections=recognized_features.get("cylinder_candidate_rejections",[])
    if candidate_rejections:delivery["cylinder_candidate_rejections"]=candidate_rejections
    if conflicts:delivery["source_resolution_conflicts"]=conflicts
    degraded = [w for w in brep_info.get("warnings", [])
                if str(w).startswith(("FACETED_REFERENCE", "FACETED_REDUCED", "FACETED_INCOMPLETE", "REGION_UNREPRESENTED"))]
    if degraded:
        delivery["quality_grade"] = "C" if delivery.get("brep_valid") and not delivery.get("source_reference_unsafe") else "F"
        delivery.setdefault("quality_reasons", []).append("source region includes a faceted reference fallback, reduction or omission")
        delivery["degraded_regions"] = degraded

    from .export.delivery_recovery import compact_verified_planar_reference
    delivery=compact_verified_planar_reference(output_step,mesh,cfg,delivery,brep_info.setdefault("warnings",[]))
    # Only replace failed delivery, never a verified native or C reference.
    # The raw-source alternate proves all original indices, trim and
    # continuous geometry; every final STEP is independently read back.
    if delivery.get("quality_grade")=="F" and raw_large_fits is not None:
        import os,tempfile
        from .reconstructors.source_analytic_charts import build_analytic_charts
        attempt={"status":"declined"}
        for with_dense_terminal in (True,False):
            terminal_changed=False
            try:
                result=build_analytic_charts(mesh,regions,raw_large_fits,tol=cfg.rms_threshold_mm*.7,
                    compact=False,return_evidence=True,allow_reference_residual=True,
                    recover_torus=True,allow_large_measured=True,recover_measured_strips=True,
                    recover_heightfield_groups=True,recover_terminal=True,recover_final_patches=True,
                    recover_frontier=True,recover_shared_terminal_packets=True,recover_connected_terminal_packets=True,
                    recover_dense_terminal_groups=with_dense_terminal)
                if result is not None:
                    candidate_shape,evidence=result
                    terminal_changed=any(str(p.get("kind","")).startswith("dense_terminal_") for p in evidence.get("residual_analytic_proofs",[]))
                    facets=int(evidence["faceted_source_triangles"])
                    if evidence.get("faceted_source_area_ratio",1.)<=.005 and evidence["source_triangle_coverage"]==len(mesh.faces):
                        output_step.parent.mkdir(parents=True,exist_ok=True)
                        with tempfile.TemporaryDirectory(dir=output_step.parent) as temp:
                            alt=Path(temp)/output_step.name
                            export_step(candidate_shape,alt,export_style=cfg.step_export_style,step_schema=cfg.step_schema)
                            verified=audit_delivery(alt,mesh,cfg.rms_threshold_mm)
                            d=verified.get("deviation",{})
                            error=max(d.get(k,{}).get("max_mm",float("inf")) for k in ("mesh_to_step","step_to_mesh"))
                            total=error+d.get("brep_tessellation_deflection_mm",float("inf"))+d.get("source_topology_conformance_allowance_mm",0.)
                            strict=(verified.get("readable") and verified.get("brep_valid") and verified.get("is_solid")
                                    and verified.get("num_solids")==1 and verified.get("free_edges")==0
                                    and verified.get("invalid_faces")==0 and d.get("source_watertight")
                                    and d.get("source_connected_components")==1 and d.get("volume_relative_difference") is not None
                                    and d["volume_relative_difference"]<=.01 and d.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm
                                    and total<=cfg.rms_threshold_mm and verified.get("num_faces")==evidence["native_faces"])
                            if strict and (facets or verified["quality_grade"] in ("A","B")):
                                attempted={k:delivery.get(k) for k in ("quality_grade","num_faces","num_solids","free_edges","invalid_faces","quality_reasons","error")}
                                if facets:
                                    verified["quality_grade"]="C"
                                    verified.setdefault("quality_reasons",[]).append("explicit measured source charts with exact source residual; not reverse success")
                                os.replace(alt,output_step)
                                delivery=verified
                                delivery["source_indexed_mixed_reference" if facets else "source_indexed_native_reconstruction"]=evidence
                                delivery["initial_analytic_readback"]=attempted
                                f=d["mesh_to_step"];r=d["step_to_mesh"]
                                brep_info.update({"brep_valid":True,"is_solid":True,"volume_mm3":delivery["volume_mm3"],
                                    "brep_rms_mm":max(f["rms_mm"],r["rms_mm"]),"brep_max_mm":error,
                                    "brep_stats":{"p95_mm":max(f["p95_mm"],r["p95_mm"]),"p99_mm":max(f["p99_mm"],r["p99_mm"])},
                                    "eval_mode":"source_indexed_large_measured_step_readback",
                                    "warnings":(["FACETED_REFERENCE: exact residual of a verified measured source-chart solid; reference only."] if facets else
                                                ["Source-indexed native measured reconstruction passed independent STEP readback."])})
                                attempt={"status":"verified","used_unregularized_source_fits":True,"dense_terminal_groups":terminal_changed}
                                break
                            else:attempt={"status":"rejected_readback","quality_grade":verified.get("quality_grade")}
            except Exception as exc:
                attempt={"status":"error","reason":f"{type(exc).__name__}: {exc}"}
            if not terminal_changed:break
        delivery["large_measured_source_candidate"]=attempt
        stage_done("large_measured_source_candidate")
    # A failed native/NURBS conversion of an ambiguous, large STL soup
    # may still preserve the measured source surfaces as an honest C
    # reference. It must not become a positive material solid.
    if delivery.get("quality_grade")=="F":
        from .reconstructors.signed_shell_reference import build_signed_source_shell_reference
        candidate=build_signed_source_shell_reference(input_path,mesh,cfg,output_step,delivery)
        if candidate is not None:
            delivery=candidate;d=delivery["deviation"]
            brep_info.update({"brep_rms_mm":max(d[k]["rms_mm"] for k in ("mesh_to_step","step_to_mesh")),
                "brep_max_mm":max(d[k]["max_mm"] for k in ("mesh_to_step","step_to_mesh")),
                "eval_mode":"signed_source_shell_reference_step_readback",
                "warnings":["FACETED_REFERENCE: exact source shell reference, no inferred material solid; not reverse success."]})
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

    # A clean, genuinely closed small mechanical source may have been
    # over-merged by the default angular segmentation. One bounded
    # alternate at a sharper angle is allowed; never loosen tolerances
    # or promote C merely because it becomes a closed solid.
    if (not _scan_segmentation_trial and not requested_cfg.safe_mode
            and not requested_cfg.enable_denoising
            and abs(requested_cfg.sharp_angle_deg-PipelineConfig().sharp_angle_deg)<1e-9
            and 100<=len(mesh.faces)<=1500 and report.quality_grade=="C"
            and report.brep_valid and not report.is_solid
            and int(delivery.get("free_edges",0))>0
            and delivery.get("deviation",{}).get("source_watertight")
            and delivery.get("deviation",{}).get("source_connected_components")==1
            and (delivery.get("deviation",{}).get("source_volume_mm3") or 0)>0
            and elapsed<=75):
        import os,shutil,tempfile
        from .export.delivery_recovery import gross_source_mismatch
        try:
            with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                alt=Path(root)/output_step.name
                alt_qa=Path(root)/"source_audit.html" if qa_report_path else None
                alt_cfg=dataclasses.replace(requested_cfg,sharp_angle_deg=15.)
                candidate=convert_mesh_to_step(input_path,alt,alt_cfg,qa_report_path=alt_qa,
                    stage_callback=(lambda name,duration:stage_callback("topology_retry_"+name,duration))
                    if stage_callback is not None else None)
                old=report.delivery_audit;new=candidate.delivery_audit
                a=old.get("deviation",{});b=new.get("deviation",{})
                def worst(dev):
                    return max(dev.get(k,{}).get("max_mm",float("inf"))
                               for k in ("mesh_to_step","step_to_mesh"))
                tol=cfg.rms_threshold_mm
                better=(candidate.brep_valid and candidate.is_solid
                    and new.get("num_solids")==1 and new.get("free_edges")==0
                    and new.get("invalid_faces",0)==0
                    and (b.get("volume_relative_difference") if b.get("volume_relative_difference") is not None else 1.)<=.01
                    and not gross_source_mismatch(new,tol,candidate.warnings)
                    and worst(b)<=max(worst(a),tol)+1e-7
                    and b.get("bbox_max_difference_mm",float("inf"))<=max(a.get("bbox_max_difference_mm",0.),tol)+1e-7)
                if better and alt.is_file():
                    os.replace(alt,output_step)
                    feature=alt.with_suffix(".features.json")
                    if feature.is_file():shutil.copy2(feature,output_step.with_suffix(".features.json"))
                    if qa_report_path and alt_qa.is_file():shutil.copy2(alt_qa,qa_report_path)
                    candidate.output_step=str(output_step)
                    candidate.elapsed_sec=time.perf_counter()-t0
                    candidate.delivery_audit["initial_default_segmentation"]=old
                    candidate.delivery_audit["selected_sharp_angle_deg"]=15.
                    candidate.stage_seconds={"initial_"+k:v for k,v in stage_seconds.items()} | candidate.stage_seconds
                    candidate.warnings.append("Alternate source segmentation recovered closed topology; original strict QA grade retained.")
                    return candidate
        except Exception as exc:
            report.warnings.append("Bounded topology alternate declined: "+str(exc))
        report.elapsed_sec=time.perf_counter()-t0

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
