"""Bounded per-prototype preflight for explicit assembly reference recovery.

The final STEP still requires independent per-placement readback. This
preflight prevents exporting expensive assemblies whose components already
violate the source gate; it never labels a fallback a reconstructed solid.
"""
from __future__ import annotations
import numpy as np


def prototype_geometry_evidence(shape, mesh, tolerance_mm):
    """Native sampled bidirectional fidelity and bounds, without changing tolerances."""
    from ..export.step_audit import audit_shape,_sample_surface,_surface_distances,_stats
    from ..geometry.brep_sampling import _extract_brep_triangulation
    tol=float(tolerance_mm)
    if not np.isfinite(tol) or tol<=0:return None
    try:
        native=audit_shape(shape)
        if not native["brep_valid"] or native["nonmanifold_edges"]:return None
        v=np.asarray(mesh.vertices);f=np.asarray(mesh.faces)
        d=max(.0005,min(.005,tol/10))
        witness=[] if native["num_faces"]<=300 else None
        tv,tf=_extract_brep_triangulation(shape,linear_deflection=d,angular_deflection=.12,face_witnesses=witness)
        if not len(tf):return None
        reverse=_sample_surface(tv,tf,count=128)
        if witness:reverse=np.vstack([reverse,np.asarray(witness)])
        forward=_stats(_surface_distances(_sample_surface(v,f,count=128),tv,tf))
        backward=_stats(_surface_distances(reverse,v,f))
        bounds=float(np.max(np.abs(np.r_[v.min(axis=0),v.max(axis=0)]-np.asarray(native["bbox_mm"]))))
        strict=max(forward["max_mm"],backward["max_mm"])+d<=tol and bounds<=tol
        return {"sampled_geometry_within_tolerance":bool(strict),"mesh_to_step":forward,
                "step_to_mesh":backward,"bbox_max_difference_mm":bounds,
                "tessellation_deflection_mm":d,"topology":native}
    except Exception:
        return None


def recover_explicit_prototype_reference(shape, info, mesh, cfg):
    """Try exact/reduced source recovery only for failed explicit preflight.

    The original is kept when it passes (including smooth open surfaces),
    or when no bounded source reference can independently pass. Exact
    faceted recovery preserves every original triangle; reduced reference
    is positive closed source only and requires its dense witness gate.
    """
    if (not cfg.safe_mode or not cfg.enable_verified_reduced_reference
            or (getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied")
            or not 1<=len(mesh.faces)<=150000):
        return shape,info
    # Reduced candidates already underwent complete source-witness checks.
    # Their actual independent STEP geometry is still audited.
    if info.get("reduced_reference_evidence"):
        return shape,info
    initial=prototype_geometry_evidence(shape,mesh,cfg.rms_threshold_mm)
    passing=initial is not None and initial["sampled_geometry_within_tolerance"]
    # In deliberately requested safe reference mode, an already mostly
    # faceted open candidate is inferior to a complete exact closed
    # source solid. Retain smooth analytic/NURBS open candidates; do
    # not trade away genuine curve recovery merely to gain a C solid.
    prefer_exact_closed=False
    if passing:
        native=initial["topology"]
        prefer_exact_closed=(1<=len(mesh.faces)<=12000 and not native["is_solid"]
            and native["num_faces"]>8 and native["triangular_planar_faces"]>.8*native["num_faces"]
            and not native["surface_types"].get("GeomAbs_BSplineSurface"))
        if not prefer_exact_closed:return shape,info
    from ..export.step_audit import mesh_source_metrics
    try:
        source=mesh_source_metrics(mesh.vertices,mesh.faces)
        if source["components"]!=1 or (prefer_exact_closed and not source["is_volume"]):return shape,info
        if len(mesh.faces)<=12000:
            from .brep_builder import build_ultra_safe_faceted_shape
            alternative,alt_info=build_ultra_safe_faceted_shape(mesh,max_tris=len(mesh.faces),max_source_tris=12000,
                    preserve_small_source_triangles=True)
            if alt_info.get("source_triangle_coverage")!=len(mesh.faces):return shape,info
            if source["is_volume"] and not alt_info.get("exact_faceted_reference_solid"):return shape,info
            alt_info["warnings"]=[("FACETED_REFERENCE: mostly faceted open prototype replaced by complete exact closed source C reference."
                if prefer_exact_closed else "FACETED_REFERENCE: explicit assembly prototype failed native source preflight; every original triangle retained as a C reference.")]
        else:
            from .reduced_reference import build_verified_reduced_reference
            reduced=build_verified_reduced_reference(mesh,cfg)
            if reduced is not None:
                alternative,alt_info=reduced
            elif len(mesh.faces)<=25000 and source["is_volume"]:
                # A reduction that cannot meet the configured source
                # tolerance must not be forced. Preserve every original
                # triangle under a bounded explicitly requested budget.
                from .brep_builder import build_ultra_safe_faceted_shape
                alternative,alt_info=build_ultra_safe_faceted_shape(mesh,max_tris=len(mesh.faces),
                        max_source_tris=25000,max_exact_solid_tris=25000,
                        preserve_small_source_triangles=True)
                if (alt_info.get("source_triangle_coverage")!=len(mesh.faces)
                        or not alt_info.get("exact_faceted_reference_solid")):return shape,info
                alt_info["warnings"]=["FACETED_REFERENCE: explicit assembly reduction rejected; every original triangle retained in a bounded exact closed C reference."]
            else:return shape,info
        final=prototype_geometry_evidence(alternative,mesh,cfg.rms_threshold_mm)
        if final is None or not final["sampled_geometry_within_tolerance"]:return shape,info
        native=final["topology"]
        if source["is_volume"]:
            if not native["is_solid"]:return shape,info
            if abs(native["volume_mm3"]-source["volume_mm3"])>.01*source["volume_mm3"]:return shape,info
        alt_info["assembly_reference_preflight"]={"original":initial,"replacement":final,
            "preferred_exact_closed_over_open_facets":bool(prefer_exact_closed)}
        return alternative,alt_info
    except Exception:
        return shape,info
