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
) -> ReconstructionReport:
    """Run full reverse engineering pipeline from STL/OBJ/PLY/OFF/FBX to STEP AP214."""
    from .core.occ_compat import BACKEND
    from .export.step_exporter import export_step
    from .geometry.fitting import fit_region_primitive, merge_coplanar_regions
    from .geometry.regularization import regularize_primitives
    from .geometry.segmentation import segment_mesh
    from .io.mesh_loader import load_and_preprocess
    from .reconstructors.brep_builder import reconstruct_brep

    cfg = cfg or PipelineConfig()
    t0 = time.perf_counter()

    mesh = load_and_preprocess(input_path, cfg)
    regions, rag, _face_labels = segment_mesh(mesh, cfg)

    fits = {}
    for reg in regions:
        fit = fit_region_primitive(mesh, reg, cfg)
        if cfg.enable_freeform_fallback and fit.rms_error > cfg.rms_threshold_mm * 1.5:
            fit.ptype = PrimitiveType.FREEFORM
        fits[reg.region_id] = fit

    # Split compound high-RMS curved regions (coaxial cylinder+cone or intersecting cylinders)
    # 220: cross-drilled manifold blocks segment into ~160 regions and
    # still need compound splitting; cost is per high-RMS region only.
    if cfg.enable_compound_split and len(regions) <= 220:
        from .geometry.complex_topology import split_compound_curved_regions
        regions, fits, rag = split_compound_curved_regions(mesh, regions, fits, cfg)

    # Merge adjacent coplanar planar patches for cleaner, minimal-face CAD STEP topology
    if cfg.merge_coplanar_planes and len(regions) > 1:
        regions, fits = merge_coplanar_regions(
            mesh,
            regions,
            fits,
            angle_tol_deg=cfg.coplanar_angle_tol_deg,
            offset_tol_mm=cfg.coplanar_offset_tol_mm,
        )
        rag = {r.region_id: set(r.neighbor_ids) for r in regions}

    reg_summary = {}
    if cfg.enable_regularization:
        reg_stats = regularize_primitives(mesh, regions, fits, cfg)
        reg_summary = dataclasses.asdict(reg_stats)

    # Rule-based feature recognition (hole arrays / bolt circles / coaxial groups)
    recognized_features: dict[str, Any] = {}
    try:
        from .reconstructors.feature_recognizer import recognize_features

        recognized_features = recognize_features(regions, fits, mesh.bbox_diag)
    except Exception:
        recognized_features = {}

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

    shape, brep_info = reconstruct_brep(mesh, regions, fits, cfg, rag=rag)
    export_step(shape, output_step, export_style=cfg.step_export_style, step_schema=cfg.step_schema)
    # Validity must describe the delivered file, not the in-memory shape:
    # STEP round trips can invalidate sliver faces whose deviation was
    # masked by sewing tolerances.  Read back and override.
    try:
        from .export.step_exporter import _readback_invalid_faces

        _invalid = _readback_invalid_faces(output_step)
        if _invalid > 0:
            brep_info["brep_valid"] = False
            brep_info.setdefault("warnings", []).append(
                f"STEP 回读校验：{_invalid} 个面无效（内存判定与交付文件不一致）。"
            )
        elif _invalid == 0 and not brep_info.get("brep_valid"):
            brep_info["brep_valid"] = True
    except Exception:
        pass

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
    )

    if recognized_features.get("features"):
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
