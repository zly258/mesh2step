"""OCCT free-edge (open shell / unstitched boundary) extractor for VTK viewport highlighting."""

from __future__ import annotations

import math

import numpy as np

from ..core.occ_compat import (
    BACKEND,
    BRep_Tool,
    TopAbs_EDGE,
    TopExp_Explorer,
    TopoDS_Shape,
    as_edge,
    is_null_handle,
)


def _is_degenerated_edge(edge) -> bool:
    """Safely check whether a TopoDS_Edge is degenerated across OCP and pythonocc-core."""
    try:
        if hasattr(BRep_Tool, "Degenerated_s"):
            return bool(BRep_Tool.Degenerated_s(edge))
        return bool(BRep_Tool.Degenerated(edge))
    except Exception:
        return False


def _discretize_edge(edge, linear_deflection: float) -> np.ndarray:
    """Discretize a single TopoDS_Edge into an ordered (P, 3) float64 polyline."""
    if _is_degenerated_edge(edge):
        return np.zeros((0, 3), dtype=np.float64)

    if BACKEND == "pythonocc-core":
        from OCC.Core.BRepAdaptor import BRepAdaptor_Curve
        from OCC.Core.GCPnts import GCPnts_QuasiUniformDeflection, GCPnts_UniformDeflection
    else:
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GCPnts import GCPnts_QuasiUniformDeflection, GCPnts_UniformDeflection

    try:
        curve = BRepAdaptor_Curve(edge)
        first = float(curve.FirstParameter())
        last = float(curve.LastParameter())
    except Exception:
        return np.zeros((0, 3), dtype=np.float64)

    if not (math.isfinite(first) and math.isfinite(last)) or abs(last - first) < 1e-12:
        return np.zeros((0, 3), dtype=np.float64)

    defl = max(float(linear_deflection), 1e-5)

    # Primary: adaptive quasi-uniform deflection discretization
    for cls in (GCPnts_QuasiUniformDeflection, GCPnts_UniformDeflection):
        try:
            disc = cls(curve, defl)
            if disc.IsDone():
                n_pts = int(disc.NbPoints())
                if n_pts >= 2:
                    pts = np.empty((n_pts, 3), dtype=np.float64)
                    for i in range(1, n_pts + 1):
                        p = curve.Value(float(disc.Parameter(i)))
                        pts[i - 1] = (p.X(), p.Y(), p.Z())
                    return pts
        except Exception:
            continue

    # Fallback: uniform parameter sampling
    try:
        n_samples = 16
        params = np.linspace(first, last, n_samples, dtype=np.float64)
        pts = np.empty((n_samples, 3), dtype=np.float64)
        for idx, u in enumerate(params):
            p = curve.Value(float(u))
            pts[idx] = (p.X(), p.Y(), p.Z())
        return pts
    except Exception:
        return np.zeros((0, 3), dtype=np.float64)


def _collect_compound_edges(compound, linear_deflection: float) -> tuple[list[np.ndarray], int]:
    """Iterate edges in a free-bounds wire compound, returning (segment_chunks, edge_count)."""
    if is_null_handle(compound):
        return [], 0

    chunks: list[np.ndarray] = []
    edge_count = 0

    exp = TopExp_Explorer(compound, TopAbs_EDGE)
    while exp.More():
        edge = as_edge(exp.Current())
        edge_count += 1
        pts = _discretize_edge(edge, linear_deflection=linear_deflection)
        if len(pts) >= 2:
            segs = np.stack([pts[:-1], pts[1:]], axis=1)  # (P-1, 2, 3)
            lengths = np.linalg.norm(segs[:, 1] - segs[:, 0], axis=1)
            valid = lengths > 1e-9
            if np.any(valid):
                chunks.append(segs[valid].astype(np.float32, copy=False))
        exp.Next()

    return chunks, edge_count


def extract_free_edge_segments(
    shape: TopoDS_Shape,
    linear_deflection: float = 0.1,
) -> tuple[np.ndarray, int, int]:
    """Extract open/unstitched free edges via OCCT ``ShapeAnalysis_FreeBounds``.

    Discretizes all free-boundary edges (both open chains and closed free loops on
    unclosed shells) into 3D line segments suitable for VTK viewport red thick-line
    overlay rendering. Fully compatible with OCP 8.0.1.1 and pythonocc-core.

    Args:
        shape: Input OCCT ``TopoDS_Shape`` (solid, shell, compound, or face).
        linear_deflection: Chordal deflection tolerance in mm for curve discretization.

    Returns:
        Tuple ``(segments, num_open_edges, num_closed_free_edges)`` where:
        - ``segments`` is a ``(K, 2, 3)`` ``np.float32`` array of 3D segment endpoints.
        - ``num_open_edges`` is the count of edges in open free-boundary wires.
        - ``num_closed_free_edges`` is the count of edges in closed free-boundary wires.
    """
    empty = np.zeros((0, 2, 3), dtype=np.float32)
    if is_null_handle(shape):
        return empty, 0, 0

    if BACKEND == "pythonocc-core":
        from OCC.Core.ShapeAnalysis import ShapeAnalysis_FreeBounds
    else:
        from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds

    fb = ShapeAnalysis_FreeBounds(shape)
    open_wires = fb.GetOpenWires()
    closed_wires = fb.GetClosedWires()

    defl = max(float(linear_deflection), 1e-5)
    open_chunks, num_open_edges = _collect_compound_edges(open_wires, defl)
    closed_chunks, num_closed_free_edges = _collect_compound_edges(closed_wires, defl)

    all_chunks = open_chunks + closed_chunks
    if not all_chunks:
        return empty, num_open_edges, num_closed_free_edges

    segments = np.ascontiguousarray(np.concatenate(all_chunks, axis=0), dtype=np.float32)
    return segments, num_open_edges, num_closed_free_edges


__all__ = ["extract_free_edge_segments"]
