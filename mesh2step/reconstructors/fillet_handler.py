"""Fillet/blend strip detection, stripping, and crash-hardened BRepFilletAPI_MakeFillet reconstruction."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..core.occ_compat import (
    BACKEND,
    BRepBuilderAPI_MakeVertex,
    BRepCheck_Analyzer,
    BRepExtrema_DistShapeShape,
    BRepFilletAPI_MakeFillet,
    GProp_GProps,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopExp_Explorer,
    TopoDS_Shape,
    as_edge,
    gp_Pnt,
    is_null_handle,
)
from ..core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType


@dataclass
class FilletCandidate:
    region_id: int
    radius: float
    primary_a: int
    primary_b: int
    midpoint: np.ndarray  # approximate 3D point on the sharp intersection edge A ∩ B


def detect_fillet_strips(
    mesh: MeshData,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    rag: dict[int, set[int]],
    cfg: PipelineConfig,
) -> list[FilletCandidate]:
    """Identify narrow cylindrical constant-radius fillet strips connecting two primary faces."""
    if not cfg.enable_fillet_stripping or cfg.safe_mode:
        return []

    candidates: list[FilletCandidate] = []

    for reg in regions:
        fit = fits[reg.region_id]
        if fit.ptype != PrimitiveType.CYLINDER:
            continue
        radius = float(fit.params["radius"])
        if radius > cfg.fillet_max_radius_mm or radius < 0.2:
            continue

        # Check angular span: a 90-deg edge fillet spans ~25..135 deg
        v_idx = np.unique(mesh.faces[reg.face_indices].ravel())
        if len(v_idx) < 4:
            continue
        pts = mesh.vertices[v_idx]
        origin = fit.params["origin"]
        axis = fit.params["axis"]
        ref = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        x_ax = np.cross(ref, axis)
        x_ax /= np.linalg.norm(x_ax) + 1e-12
        y_ax = np.cross(axis, x_ax)
        rel = pts - origin
        u = np.unwrap(np.sort(np.arctan2(rel @ y_ax, rel @ x_ax)))
        gaps = np.diff(np.concatenate([u, [u[0] + 2.0 * np.pi]]))
        span_deg = float(np.rad2deg(2.0 * np.pi - np.max(gaps)))
        if span_deg > 135.0 or span_deg < 25.0:
            continue

        # Find adjacent primary planar faces whose normals are nearly perpendicular to cylinder axis
        tangent_planes = []
        for nb_id in rag.get(reg.region_id, set()):
            nb_fit = fits.get(nb_id)
            if nb_fit is not None and nb_fit.ptype == PrimitiveType.PLANE:
                n = nb_fit.params["normal"]
                if abs(float(np.dot(n, axis))) < 0.15:
                    tangent_planes.append(nb_id)

        if len(tangent_planes) != 2:
            continue

        pa, pb = tangent_planes[0], tangent_planes[1]
        fa, fb = fits[pa], fits[pb]
        na, nb = fa.params["normal"], fb.params["normal"]
        if abs(float(np.dot(na, nb))) > 0.95:
            continue

        c_mid = pts.mean(axis=0)
        A_mat = np.vstack([na, nb])
        rhs = np.array(
            [
                float(np.dot(fa.params["origin"] - c_mid, na)),
                float(np.dot(fb.params["origin"] - c_mid, nb)),
            ]
        )
        delta, _, _, _ = np.linalg.lstsq(A_mat, rhs, rcond=None)
        edge_mid = c_mid + delta

        candidates.append(
            FilletCandidate(
                region_id=reg.region_id,
                radius=radius,
                primary_a=pa,
                primary_b=pb,
                midpoint=edge_mid,
            )
        )

    return candidates


def _is_edge_degenerated(edge) -> bool:
    try:
        if BACKEND == "pythonocc-core":
            from OCC.Core.BRep import BRep_Tool
            return bool(BRep_Tool.Degenerated(edge))
        from OCP.BRep import BRep_Tool
        return bool(BRep_Tool.Degenerated_s(edge))
    except Exception:
        return False


def _edge_length(edge) -> float:
    try:
        props = GProp_GProps()
        if BACKEND == "pythonocc-core":
            from OCC.Core.BRepGProp import brepgprop_LinearProperties
            brepgprop_LinearProperties(edge, props)
        else:
            from OCP.BRepGProp import BRepGProp
            BRepGProp.LinearProperties_s(edge, props)
        return float(abs(props.Mass()))
    except Exception:
        return 0.0


def _collect_manifold_sharp_edges(solid: TopoDS_Shape) -> list[tuple[object, float]]:
    """Collect unique, non-degenerated, 2-face manifold edges with their arc lengths."""
    unique_edges: list[object] = []

    # Build edge -> incident faces map when available to reject free/seam/non-manifold edges
    edge_face_counts: list[int] | None = None
    try:
        if BACKEND == "pythonocc-core":
            from OCC.Core.TopExp import topexp
            from OCC.Core.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
            ef_map = TopTools_IndexedDataMapOfShapeListOfShape()
            topexp.MapShapesAndAncestors(solid, TopAbs_EDGE, TopAbs_FACE, ef_map)
        else:
            from OCP.TopExp import TopExp
            from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
            ef_map = TopTools_IndexedDataMapOfShapeListOfShape()
            TopExp.MapShapesAndAncestors_s(solid, TopAbs_EDGE, TopAbs_FACE, ef_map)

        edge_face_counts = []
        for idx in range(1, ef_map.Extent() + 1):
            ed = as_edge(ef_map.FindKey(idx))
            unique_edges.append(ed)
            edge_face_counts.append(int(ef_map.FindFromIndex(idx).Extent()))
    except Exception:
        # Fallback: deduplicate via IsSame
        exp = TopExp_Explorer(solid, TopAbs_EDGE)
        while exp.More():
            ed = as_edge(exp.Current())
            if not any(ed.IsSame(prev) for prev in unique_edges):
                unique_edges.append(ed)
            exp.Next()

    valid: list[tuple[object, float]] = []
    for i, ed in enumerate(unique_edges):
        if _is_edge_degenerated(ed):
            continue
        if edge_face_counts is not None and edge_face_counts[i] != 2:
            # Skip seam edges (1 face) or non-manifold edges (>2 faces) that crash ChFi3d
            continue
        length = _edge_length(ed)
        if length < 0.1:
            continue
        valid.append((ed, length))
    return valid


def _try_build_fillet_set(
    base_solid: TopoDS_Shape,
    matched_pairs: list[tuple[float, object]],
) -> TopoDS_Shape | None:
    """Attempt BRepFilletAPI_MakeFillet on a validated set of (radius, edge) pairs."""
    if not matched_pairs:
        return None
    try:
        fillet_op = BRepFilletAPI_MakeFillet(base_solid)
        for radius, edge in matched_pairs:
            fillet_op.Add(float(radius), edge)
        fillet_op.Build()
        if fillet_op.IsDone():
            res = fillet_op.Shape()
            if not is_null_handle(res) and BRepCheck_Analyzer(res).IsValid():
                return res
    except Exception:
        return None
    return None


def apply_fillets_to_solid(
    sharp_solid: TopoDS_Shape,
    fillets: list[FilletCandidate],
) -> tuple[TopoDS_Shape, int]:
    """Apply crash-hardened BRepFilletAPI_MakeFillet on validated sharp edges.

    Protections against OCCT C++ ChFi3d_Builder access violations:
      1. Requires `BRepCheck_Analyzer(sharp_solid).IsValid()` before filleting.
      2. Filters out degenerated, zero-length, seam, and non-manifold edges.
      3. Deduplicates matched edges via `IsSame()` so no edge is added twice.
      4. Guards fillet radius against edge geometry scale.
      5. Falls back to sequential one-by-one application if batch filleting fails.
    """
    if not fillets or is_null_handle(sharp_solid):
        return sharp_solid, 0
    if not BRepCheck_Analyzer(sharp_solid).IsValid():
        return sharp_solid, 0

    edge_infos = _collect_manifold_sharp_edges(sharp_solid)
    if not edge_infos or len(edge_infos) > 80:
        return sharp_solid, 0

    matched_pairs: list[tuple[float, object]] = []
    used_edge_indices: set[int] = set()

    for fc in fillets:
        radius = float(fc.radius)
        if not np.isfinite(radius) or radius < 0.15:
            continue
        if not np.all(np.isfinite(fc.midpoint)):
            continue

        vtx = BRepBuilderAPI_MakeVertex(
            gp_Pnt(float(fc.midpoint[0]), float(fc.midpoint[1]), float(fc.midpoint[2]))
        ).Vertex()

        best_idx = -1
        best_dist = float("inf")
        for idx, (edge, length) in enumerate(edge_infos):
            if idx in used_edge_indices:
                continue
            ext = BRepExtrema_DistShapeShape(vtx, edge)
            ext.Perform()
            if ext.IsDone():
                d = float(ext.Value())
                if d < best_dist:
                    best_dist = d
                    best_idx = idx

        if best_idx >= 0 and best_dist <= max(2.0, radius * 0.75):
            edge, length = edge_infos[best_idx]
            # Avoid oversized radius relative to edge length (common ChFi3d crash trigger)
            if radius > max(length * 2.0, 0.5):
                continue
            used_edge_indices.add(best_idx)
            matched_pairs.append((radius, edge))

    if not matched_pairs:
        return sharp_solid, 0

    # Fast path: apply all validated fillets in one batch
    batch_res = _try_build_fillet_set(sharp_solid, matched_pairs)
    if batch_res is not None:
        return batch_res, len(matched_pairs)

    # Graceful fallback: apply sequentially one edge at a time if multiple fillets were requested
    if len(matched_pairs) > 1:
        current = sharp_solid
        applied = 0
        for fc in fillets:
            cur_edges = _collect_manifold_sharp_edges(current)
            if not cur_edges or len(cur_edges) > 120:
                break
            vtx = BRepBuilderAPI_MakeVertex(
                gp_Pnt(float(fc.midpoint[0]), float(fc.midpoint[1]), float(fc.midpoint[2]))
            ).Vertex()
            best_edge = None
            best_dist = float("inf")
            for edge, length in cur_edges:
                ext = BRepExtrema_DistShapeShape(vtx, edge)
                ext.Perform()
                if ext.IsDone():
                    d = float(ext.Value())
                    if d < best_dist:
                        best_dist = d
                        best_edge = edge
            if best_edge is not None and best_dist <= max(2.0, float(fc.radius) * 0.75):
                step_res = _try_build_fillet_set(current, [(float(fc.radius), best_edge)])
                if step_res is not None:
                    current = step_res
                    applied += 1
        if applied > 0:
            return current, applied

    return sharp_solid, 0
