"""Multi-body assembly splitting, parallel B-Rep reconstruction, and KDTree deviation evaluation."""

from __future__ import annotations

from collections import Counter
import dataclasses
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from scipy.spatial import cKDTree

from ..core.occ_compat import (
    BACKEND,
    BRepCheck_Analyzer,
    BRepMesh_IncrementalMesh,
    BRep_Tool,
    GProp_GProps,
    TopAbs_FACE,
    TopAbs_SOLID,
    TopExp_Explorer,
    TopoDS_Shape,
    as_face as _as_face,
    volume_properties,
)

from OCP.BRep import BRep_Builder
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound


def _get_triangulation(face, loc):
    if hasattr(BRep_Tool, "Triangulation_s"):
        return BRep_Tool.Triangulation_s(face, loc)
    return BRep_Tool.Triangulation(face, loc)

from ..core.types import MeshData, PipelineConfig, PrimitiveType
from ..export.step_exporter import export_step
from ..geometry.fitting import fit_region_primitive
from ..geometry.regularization import regularize_primitives
from ..geometry.segmentation import segment_mesh
from ..io.mesh_loader import (
    FBXBackendNotFoundError,
    _build_meshdata_from_vf_fast,
    _coerce_to_trimesh,
    _trimesh_to_meshdata,
    _weld_and_split_stl_components_fast,
    detect_fbx_backend,
    load_mesh_with_fbx_bridge,
)
from .brep_builder import reconstruct_brep


def _extract_brep_triangulation(
    shape: TopoDS_Shape,
    linear_deflection: float = 0.05,
    angular_deflection: float = 0.18,
) -> tuple[np.ndarray, np.ndarray]:
    """Tessellate an OCCT shape and return concatenated (vertices, triangles) arrays."""
    mesher = BRepMesh_IncrementalMesh(
        shape, float(linear_deflection), False, float(angular_deflection), True
    )
    mesher.Perform()

    all_verts: list[np.ndarray] = []
    all_tris: list[np.ndarray] = []
    vert_offset = 0

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = _as_face(exp.Current())
        loc = TopLoc_Location()
        tri = _get_triangulation(face, loc)
        if tri is not None and tri.NbNodes() > 0 and tri.NbTriangles() > 0:
            n_nodes = tri.NbNodes()
            n_tris = tri.NbTriangles()
            _node = tri.Node
            if loc.IsIdentity():
                pts = np.array(
                    [_node(i).Coord() for i in range(1, n_nodes + 1)],
                    dtype=np.float64,
                )
            else:
                trsf = loc.Transformation()
                pts = np.array(
                    [_node(i).Transformed(trsf).Coord() for i in range(1, n_nodes + 1)],
                    dtype=np.float64,
                )

            _tri = tri.Triangle
            tris = (
                np.array([_tri(j).Get() for j in range(1, n_tris + 1)], dtype=np.int64)
                - 1
                + vert_offset
            )

            all_verts.append(pts)
            all_tris.append(tris)
            vert_offset += n_nodes
        exp.Next()

    if not all_verts:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    return np.vstack(all_verts), np.vstack(all_tris)


def _point_to_triangles_dist_vec(
    p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray
) -> np.ndarray:
    """Vectorized exact Euclidean distance from points p to triangles (a, b, c).

    All inputs have shape (..., 3). Returns distances of shape (...).
    Uses the standard Voronoi-region projection (Ericson, Real-Time Collision Detection).
    """
    ab = b - a
    ac = c - a
    ap = p - a

    d1 = np.einsum("...i,...i->...", ab, ap)
    d2 = np.einsum("...i,...i->...", ac, ap)

    bp = p - b
    d3 = np.einsum("...i,...i->...", ab, bp)
    d4 = np.einsum("...i,...i->...", ac, bp)

    cp = p - c
    d5 = np.einsum("...i,...i->...", ab, cp)
    d6 = np.einsum("...i,...i->...", ac, cp)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    denom_face = va + vb + vc
    safe_denom_face = np.where(np.abs(denom_face) < 1e-18, 1.0, denom_face)
    v_face = vb / safe_denom_face
    w_face = vc / safe_denom_face
    closest = a + ab * v_face[..., None] + ac * w_face[..., None]

    # Edge BC
    m_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    denom_bc = (d4 - d3) + (d5 - d6)
    w_bc = np.where(
        np.abs(denom_bc) < 1e-18,
        0.0,
        (d4 - d3) / np.where(np.abs(denom_bc) < 1e-18, 1.0, denom_bc),
    )
    closest = np.where(m_bc[..., None], b + (c - b) * w_bc[..., None], closest)

    # Edge AC
    m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    denom_ac = d2 - d6
    w_ac = np.where(
        np.abs(denom_ac) < 1e-18,
        0.0,
        d2 / np.where(np.abs(denom_ac) < 1e-18, 1.0, denom_ac),
    )
    closest = np.where(m_ac[..., None], a + ac * w_ac[..., None], closest)

    # Edge AB
    m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    denom_ab = d1 - d3
    v_ab = np.where(
        np.abs(denom_ab) < 1e-18,
        0.0,
        d1 / np.where(np.abs(denom_ab) < 1e-18, 1.0, denom_ab),
    )
    closest = np.where(m_ab[..., None], a + ab * v_ab[..., None], closest)

    # Vertex C, B, A
    closest = np.where(((d6 >= 0.0) & (d5 <= d6))[..., None], c, closest)
    closest = np.where(((d3 >= 0.0) & (d4 <= d3))[..., None], b, closest)
    closest = np.where(((d1 <= 0.0) & (d2 <= 0.0))[..., None], a, closest)

    diff = p - closest
    return np.sqrt(np.einsum("...i,...i->...", diff, diff))



def _extract_brep_triangulation_with_faces(
    shape: TopoDS_Shape,
    linear_deflection: float = 0.05,
    angular_deflection: float = 0.18,
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    list[Any],
    list[bool],
    list[bool],
]:
    """Tessellate an OCCT shape and return vertices, UVs, triangles, owning face IDs, and face metadata."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane

    mesher = BRepMesh_IncrementalMesh(
        shape, float(linear_deflection), False, float(angular_deflection), True
    )
    mesher.Perform()

    all_verts: list[np.ndarray] = []
    all_uvs: list[np.ndarray] = []
    all_tris: list[np.ndarray] = []
    all_tri_faces: list[np.ndarray] = []
    face_list: list[Any] = []
    face_is_planar: list[bool] = []
    face_has_uv: list[bool] = []
    vert_offset = 0

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = _as_face(exp.Current())
        loc = TopLoc_Location()
        tri = _get_triangulation(face, loc)
        if tri is not None and tri.NbNodes() > 0 and tri.NbTriangles() > 0:
            fid = len(face_list)
            face_list.append(face)
            try:
                is_pln = BRepAdaptor_Surface(face, False).GetType() == GeomAbs_Plane
            except Exception:
                is_pln = False
            face_is_planar.append(is_pln)
            has_uv = bool(tri.HasUVNodes())
            face_has_uv.append(has_uv)

            n_nodes = tri.NbNodes()
            n_tris = tri.NbTriangles()
            _node = tri.Node
            if loc.IsIdentity():
                pts = np.array(
                    [_node(i).Coord() for i in range(1, n_nodes + 1)],
                    dtype=np.float64,
                )
            else:
                trsf = loc.Transformation()
                pts = np.array(
                    [_node(i).Transformed(trsf).Coord() for i in range(1, n_nodes + 1)],
                    dtype=np.float64,
                )

            if has_uv:
                _uv = tri.UVNode
                uvs = np.array(
                    [_uv(i).Coord() for i in range(1, n_nodes + 1)],
                    dtype=np.float64,
                )
            else:
                uvs = np.zeros((n_nodes, 2), dtype=np.float64)

            _tri = tri.Triangle
            tris = (
                np.array([_tri(j).Get() for j in range(1, n_tris + 1)], dtype=np.int64)
                - 1
                + vert_offset
            )

            all_verts.append(pts)
            all_uvs.append(uvs)
            all_tris.append(tris)
            all_tri_faces.append(np.full(n_tris, fid, dtype=np.int64))
            vert_offset += n_nodes
        exp.Next()

    if not all_verts:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0, 2), dtype=np.float64),
            np.zeros((0, 3), dtype=np.int64),
            np.zeros((0,), dtype=np.int64),
            face_list,
            face_is_planar,
            face_has_uv,
        )
    return (
        np.vstack(all_verts),
        np.vstack(all_uvs),
        np.vstack(all_tris),
        np.concatenate(all_tri_faces),
        face_list,
        face_is_planar,
        face_has_uv,
    )


def _refine_kdtree_distances_hybrid(
    shape: TopoDS_Shape,
    pts: np.ndarray,
    per_vertex_dists: np.ndarray,
    best_tri: np.ndarray,
    cand_tris: np.ndarray,
    tri_verts: np.ndarray,
    tri_uvs: np.ndarray,
    tri_faces: np.ndarray,
    tri_face_ids: np.ndarray,
    face_list: list[Any],
    face_is_planar: list[bool],
    face_has_uv: list[bool],
    *,
    refine_top_k: int = 8,
) -> np.ndarray:
    """Deterministic two-stage exact refinement for KDTree distances on curved/freeform B-Reps.

    Stage 2a: Local UV Newton projection (``Extrema_GenLocateExtPS`` seeded from the
    closest triangulation vertex UV) validated by cached ``BRepTopAdaptor_TopolTool``
    trimming classification across all curved-face samples. Because every accepted
    surface projection ``S(u, v)`` (verified ``IN``/``ON``) and every triangulation
    vertex lies on the B-Rep boundary, taking ``min(d_surf, dv_min)`` on acceptance and
    ``dv_min`` on fallback guarantees ``dists[i] >= d_exact[i]`` (zero under-reporting)
    while removing chord-sagitta bias deterministically.

    Stage 2b: Deterministic ``BRepExtrema_DistShapeShape.LoadS2(shape)`` verification on
    the Top-K largest distances plus P99/P95 tail representatives (no wall-clock cutoffs).
    """
    import math
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepTopAdaptor import BRepTopAdaptor_TopolTool
    from OCP.Extrema import Extrema_GenLocateExtPS
    from OCP.gp import gp_Pnt, gp_Pnt2d
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON

    dists = per_vertex_dists.copy()
    n_pts = len(pts)
    if n_pts == 0:
        return dists

    # Stage 2a: Deterministic local UV projection on all curved-face samples
    best_fid = tri_face_ids[best_tri]
    curved_mask = np.array([not face_is_planar[int(fid)] for fid in best_fid], dtype=bool)
    curved_idx = np.flatnonzero(curved_mask)

    if len(curved_idx) > 0:
        t_nodes = tri_faces[best_tri[curved_idx]]
        c_pts = pts[curved_idx]
        d0 = np.sum((c_pts - tri_verts[t_nodes[:, 0]]) ** 2, axis=1)
        d1 = np.sum((c_pts - tri_verts[t_nodes[:, 1]]) ** 2, axis=1)
        d2 = np.sum((c_pts - tri_verts[t_nodes[:, 2]]) ** 2, axis=1)
        d_stack = np.stack([d0, d1, d2], axis=1)
        near_v = np.argmin(d_stack, axis=1)
        dv_min = np.sqrt(d_stack[np.arange(len(curved_idx)), near_v])
        init_uvs = tri_uvs[t_nodes[np.arange(len(curved_idx)), near_v]]

        # Keep (adp, le, topol_tool) alive together — Extrema_GenLocateExtPS holds a reference to adp
        face_cache: dict[int, tuple[Any, Any, Any]] = {}

        def _get_face_tools(fid_val: int) -> tuple[Any, Any, Any]:
            entry = face_cache.get(fid_val)
            if entry is None:
                try:
                    adp = BRepAdaptor_Surface(face_list[fid_val], True)
                    le = Extrema_GenLocateExtPS(adp, 1e-6, 1e-6)
                    tt = BRepTopAdaptor_TopolTool(adp)
                    entry = (adp, le, tt)
                except Exception:
                    entry = (None, None, None)
                face_cache[fid_val] = entry
            return entry

        for m_i, pt_idx in enumerate(curved_idx):
            fid = int(best_fid[pt_idx])
            v_floor = float(dv_min[m_i])
            if not face_has_uv[fid]:
                dists[pt_idx] = v_floor
                continue

            _, le, tt = _get_face_tools(fid)
            p = pts[pt_idx]
            gp_p = gp_Pnt(float(p[0]), float(p[1]), float(p[2]))
            best_valid = v_floor
            accepted = False

            if le is not None:
                try:
                    le.Perform(gp_p, float(init_uvs[m_i, 0]), float(init_uvs[m_i, 1]))
                    if le.IsDone():
                        u_opt, v_opt = le.Point().Parameter()
                        if tt.Classify(gp_Pnt2d(float(u_opt), float(v_opt)), 1e-7) in (
                            TopAbs_IN,
                            TopAbs_ON,
                        ):
                            d_surf = math.sqrt(max(0.0, float(le.SquareDistance())))
                            if d_surf < best_valid:
                                best_valid = d_surf
                            accepted = True
                except Exception:
                    pass

            # Near a seam between curved patches, try at most 1 neighboring curved face from Stage-1 candidates
            if not accepted and cand_tris is not None:
                for c_tri in cand_tris[pt_idx]:
                    alt_fid = int(tri_face_ids[int(c_tri)])
                    if alt_fid == fid or face_is_planar[alt_fid] or not face_has_uv[alt_fid]:
                        continue
                    _, alt_le, alt_tt = _get_face_tools(alt_fid)
                    if alt_le is not None:
                        try:
                            alt_nodes = tri_faces[int(c_tri)]
                            ad0 = float(np.sum((p - tri_verts[alt_nodes[0]]) ** 2))
                            ad1 = float(np.sum((p - tri_verts[alt_nodes[1]]) ** 2))
                            ad2 = float(np.sum((p - tri_verts[alt_nodes[2]]) ** 2))
                            if ad0 <= ad1 and ad0 <= ad2:
                                alt_uv = tri_uvs[alt_nodes[0]]
                                alt_v_dist = math.sqrt(max(0.0, ad0))
                            elif ad1 <= ad2:
                                alt_uv = tri_uvs[alt_nodes[1]]
                                alt_v_dist = math.sqrt(max(0.0, ad1))
                            else:
                                alt_uv = tri_uvs[alt_nodes[2]]
                                alt_v_dist = math.sqrt(max(0.0, ad2))
                            if alt_v_dist < best_valid:
                                best_valid = alt_v_dist
                            alt_le.Perform(gp_p, float(alt_uv[0]), float(alt_uv[1]))
                            if alt_le.IsDone():
                                u_opt, v_opt = alt_le.Point().Parameter()
                                if alt_tt.Classify(gp_Pnt2d(float(u_opt), float(v_opt)), 1e-7) in (
                                    TopAbs_IN,
                                    TopAbs_ON,
                                ):
                                    d_surf = math.sqrt(max(0.0, float(alt_le.SquareDistance())))
                                    if d_surf < best_valid:
                                        best_valid = d_surf
                        except Exception:
                            pass
                    break

            dists[pt_idx] = best_valid

    # Stage 2b: Deterministic exact BRepExtrema_DistShapeShape.LoadS2(shape) on Top-K + P99/P95
    if refine_top_k > 0 and n_pts > 0:
        order_desc = np.argsort(-dists, kind="mergesort")
        k_top = min(int(refine_top_k), n_pts)
        cand_list = [int(x) for x in order_desc[:k_top]]
        for q_frac in (0.01, 0.05):
            q_pos = int(n_pts * q_frac)
            if k_top <= q_pos < n_pts:
                cand_list.append(int(order_desc[q_pos]))
        seen: set[int] = set()
        cand_idx: list[int] = []
        for idx in cand_list:
            if idx not in seen and dists[idx] > 1e-6:
                seen.add(idx)
                cand_idx.append(idx)

        if cand_idx:
            try:
                ext = BRepExtrema_DistShapeShape()
                ext.LoadS2(shape)
                for idx in cand_idx:
                    p = pts[idx]
                    vtx = BRepBuilderAPI_MakeVertex(
                        gp_Pnt(float(p[0]), float(p[1]), float(p[2]))
                    ).Vertex()
                    ext.LoadS1(vtx)
                    ext.Perform()
                    if ext.IsDone():
                        dists[idx] = float(ext.Value())
            except Exception:
                pass

    return dists


def fast_brep_deviation_kdtree(
    shape: TopoDS_Shape,
    vertices: np.ndarray,
    linear_deflection: float = 0.05,
    *,
    refine_tail: bool = False,
    refine_top_k: int = 8,
) -> tuple[float, float, np.ndarray]:
    """Compute fast vectorized RMS, Max, and per-vertex Euclidean distance to a B-Rep via cKDTree.

    Tessellates ``shape`` at ``linear_deflection``, extracts triangulation vertices and face
    centroids (plus extra interior/edge samples only on large planar triangles), queries
    ``scipy.spatial.cKDTree`` for candidate triangles, and evaluates exact vectorized
    point-to-triangle distance. Achieves >10x speedup over point-by-point
    ``BRepExtrema_DistShapeShape`` on tens of thousands of vertices while remaining accurate
    on both curved and large planar faces.

    Returns
    -------
    tuple[float, float, np.ndarray]
        ``(rms_mm, max_mm, per_vertex_dists)`` where ``per_vertex_dists`` has shape ``(N,)``.
    """
    pts = np.asarray(vertices, dtype=np.float64)
    if pts.ndim == 1:
        pts = pts.reshape(-1, 3)
    n_pts = len(pts)
    if n_pts == 0:
        return 0.0, 0.0, np.zeros((0,), dtype=np.float64)

    if refine_tail:
        (
            tri_verts,
            tri_uvs,
            tri_faces,
            tri_face_ids,
            face_list,
            face_is_planar,
            face_has_uv,
        ) = _extract_brep_triangulation_with_faces(shape, linear_deflection=linear_deflection)
    else:
        tri_verts, tri_faces = _extract_brep_triangulation(shape, linear_deflection=linear_deflection)
    if len(tri_verts) == 0 or len(tri_faces) == 0:
        nan_arr = np.full((n_pts,), np.nan, dtype=np.float64)
        return float("nan"), float("nan"), nan_arr

    a = tri_verts[tri_faces[:, 0]]
    b = tri_verts[tri_faces[:, 1]]
    c = tri_verts[tri_faces[:, 2]]
    n_tris = len(tri_faces)
    tri_ids = np.arange(n_tris, dtype=np.int64)

    # Extract face centroids and triangulation vertices mapped to an owning triangle
    centroids = (a + b + c) / 3.0
    vert_owner = np.empty(len(tri_verts), dtype=np.int64)
    vert_owner[tri_faces[:, 0]] = tri_ids
    vert_owner[tri_faces[:, 1]] = tri_ids
    vert_owner[tri_faces[:, 2]] = tri_ids

    ref_chunks = [centroids, tri_verts]
    owner_chunks = [tri_ids, vert_owner]

    # Add dense barycentric samples on long/large triangles (e.g. planar caps & axial cylinder strips)
    e1 = np.linalg.norm(b - a, axis=1)
    e2 = np.linalg.norm(c - b, axis=1)
    e3 = np.linalg.norm(a - c, axis=1)
    max_edge = np.maximum(np.maximum(e1, e2), e3)
    bbox_diag = float(np.linalg.norm(tri_verts.max(axis=0) - tri_verts.min(axis=0)))
    large_thresh = max(linear_deflection * 20.0, bbox_diag * 0.025)
    large_idx = np.flatnonzero(max_edge > large_thresh)
    if len(large_idx) > 0:
        la, lb, lc = a[large_idx], b[large_idx], c[large_idx]
        # Adaptive uniform barycentric lattice so large planar faces never miss nearby queries
        max_large_e = float(np.max(max_edge[large_idx]))
        steps = int(min(12, max(6, np.ceil(max_large_e / max(bbox_diag * 0.04, 1e-3)))))
        for i in range(steps + 1):
            for j in range(steps + 1 - i):
                k_idx = steps - i - j
                if (i == steps) or (j == steps) or (k_idx == steps):
                    continue
                w0, w1, w2 = i / steps, j / steps, k_idx / steps
                ref_chunks.append(w0 * la + w1 * lb + w2 * lc)
                owner_chunks.append(large_idx)

    ref_pts = np.vstack(ref_chunks)
    ref_owners = np.concatenate(owner_chunks)

    tree = cKDTree(ref_pts)
    k = min(8, len(ref_pts))
    _, nn_idx = tree.query(pts, k=k, workers=1)
    if k == 1:
        nn_idx = nn_idx[:, None]

    cand_tris = np.clip(ref_owners[nn_idx], 0, len(a) - 1)  # (N, k)
    dists_k = _point_to_triangles_dist_vec(
        pts[:, None, :], a[cand_tris], b[cand_tris], c[cand_tris]
    )
    if refine_tail:
        best_k = np.argmin(dists_k, axis=1)
        per_vertex_dists = dists_k[np.arange(n_pts), best_k]
        best_tri = cand_tris[np.arange(n_pts), best_k]
    else:
        per_vertex_dists = np.min(dists_k, axis=1)

    # Exact fallback check against large triangles for points above linear_deflection
    # so dense curved-edge samples never starve huge planar faces out of top-k.
    # Exact fallback check against truly huge planar-like triangles (e.g. box/pad caps)
    # so dense curved-edge samples never starve large faces out of top-k.
    if len(large_idx) > 0:
        huge_thresh = max(linear_deflection * 40.0, bbox_diag * 0.10)
        huge_idx = large_idx[max_edge[large_idx] > huge_thresh]
        if len(huge_idx) > 0 and len(huge_idx) <= 200:
            suspect = np.flatnonzero(per_vertex_dists > max(linear_deflection, 1e-3))
            if len(suspect) > 0:
                la, lb, lc = a[huge_idx], b[huge_idx], c[huge_idx]
                chunk_s = max(1, min(len(suspect), 200_000 // max(1, len(huge_idx))))
                for s0 in range(0, len(suspect), chunk_s):
                    si = suspect[s0 : s0 + chunk_s]
                    d_large = _point_to_triangles_dist_vec(
                        pts[si, None, :], la[None, :, :], lb[None, :, :], lc[None, :, :]
                    )
                    if refine_tail:
                        min_j = np.argmin(d_large, axis=1)
                        min_d = d_large[np.arange(len(si)), min_j]
                        better = min_d < per_vertex_dists[si]
                        if np.any(better):
                            per_vertex_dists[si[better]] = min_d[better]
                            best_tri[si[better]] = huge_idx[min_j[better]]
                    else:
                        per_vertex_dists[si] = np.minimum(per_vertex_dists[si], np.min(d_large, axis=1))

    if refine_tail:
        per_vertex_dists = _refine_kdtree_distances_hybrid(
            shape,
            pts,
            per_vertex_dists,
            best_tri,
            cand_tris,
            tri_verts,
            tri_uvs,
            tri_faces,
            tri_face_ids,
            face_list,
            face_is_planar,
            face_has_uv,
            refine_top_k=refine_top_k,
        )

    rms_mm = float(np.sqrt(np.mean(per_vertex_dists * per_vertex_dists)))
    max_mm = float(np.max(per_vertex_dists))
    return rms_mm, max_mm, per_vertex_dists


def split_and_reconstruct_assembly(
    input_path: str | Path,
    output_step: str | Path,
    cfg: PipelineConfig | None = None,
    min_component_faces: int = 4,
    min_component_area_ratio: float = 1e-4,
    use_instancing: bool = True,
    instance_tol_mm: float = 0.5,
) -> dict[str, Any]:
    """Split a multi-body mesh into connected components, reconstruct each Solid, and export STEP Compound.

    Parameters
    ----------
    input_path:
        Input mesh file path (STL/OBJ/PLY/OFF/GLB/GLTF/FBX).
    output_step:
        Output STEP AP214 assembly file path.
    cfg:
        Optional :class:`PipelineConfig` applied to each component.
    min_component_faces:
        Minimum triangle count to keep a connected component (filters tiny noise fragments).
    min_component_area_ratio:
        Minimum surface-area ratio relative to total mesh area to keep a connected component.

    Returns
    -------
    dict[str, Any]
        Assembly-level summary and per-body reconstruction statistics.
    """
    cfg = cfg or PipelineConfig()
    t0 = time.perf_counter()

    def _vf_surface_area(v: np.ndarray, f: np.ndarray) -> float:
        if len(f) == 0:
            return 0.0
        a = v[f[:, 0]]
        e1 = v[f[:, 1]] - a
        e2 = v[f[:, 2]] - a
        cx = e1[:, 1] * e2[:, 2] - e1[:, 2] * e2[:, 1]
        cy = e1[:, 2] * e2[:, 0] - e1[:, 0] * e2[:, 2]
        cz = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        return float(0.5 * np.sum(np.sqrt(cx * cx + cy * cy + cz * cz)))

    # Fast pure-NumPy/SciPy STL splitting (avoids trimesh load/split & networkx overhead)
    raw_vf_components = _weld_and_split_stl_components_fast(Path(input_path))
    if raw_vf_components is None:
        raw_mesh = load_mesh_with_fbx_bridge(input_path, cfg.input_unit)
        # STL/OBJ files may store unshared per-triangle vertices; merge before splitting
        raw_mesh.merge_vertices()
        raw_tm_components = list(raw_mesh.split(only_watertight=False, repair=False))
        if not raw_tm_components:
            raw_tm_components = [raw_mesh]
        raw_vf_components = [
            (
                np.ascontiguousarray(c.vertices, dtype=np.float64),
                np.ascontiguousarray(c.faces, dtype=np.int64),
            )
            for c in raw_tm_components
        ]

    comp_areas = [max(_vf_surface_area(v, f), 0.0) for v, f in raw_vf_components]
    total_area = float(sum(comp_areas))
    area_cutoff = total_area * float(min_component_area_ratio)

    kept_items: list[tuple[float, np.ndarray, np.ndarray]] = []
    for (v, f), area in zip(raw_vf_components, comp_areas):
        if len(f) >= min_component_faces and area >= area_cutoff:
            kept_items.append((area, v, f))

    if not kept_items:
        best_i = int(np.argmax(comp_areas))
        kept_items = [(comp_areas[best_i], raw_vf_components[best_i][0], raw_vf_components[best_i][1])]

    # Deterministic ordering: largest surface area first
    kept_items.sort(key=lambda item: item[0], reverse=True)
    kept_components: list[tuple[np.ndarray, np.ndarray]] = [(v, f) for _, v, f in kept_items]
    raw_components = raw_vf_components
    filtered_noise = len(raw_components) - len(kept_components)

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)

    # Optional mesh-level rigid-body prototype deduplication (reconstruct identical parts once)
    proto_groups: list[tuple[int, list[tuple[int, np.ndarray, np.ndarray]]]] = []
    if use_instancing and len(kept_components) >= 2:
        try:
            from .mesh_instancer import (
                _ComponentRecord,
                _align_components,
                _fingerprints_compatible,
                compute_component_record_from_vf,
            )

            records: list[_ComponentRecord] = [
                compute_component_record_from_vf(cid, verts, faces)
                for cid, (verts, faces) in enumerate(kept_components)
            ]

            assigned = [False] * len(records)
            I3 = np.eye(3, dtype=np.float64)
            Z3 = np.zeros(3, dtype=np.float64)
            for i in range(len(records)):
                if assigned[i]:
                    continue
                proto = records[i]
                assigned[i] = True
                insts: list[tuple[int, np.ndarray, np.ndarray]] = [(i, I3.copy(), Z3.copy())]
                max_area_diff_cutoff = max(
                    1.0,
                    0.02 * proto.area,
                    instance_tol_mm * max(proto.sorted_obb_dims[2], 1.0) * 0.5,
                )
                for j in range(i + 1, len(records)):
                    if assigned[j]:
                        continue
                    cand = records[j]
                    # Early exit since kept_components is sorted descending by area
                    if proto.area - cand.area > max_area_diff_cutoff:
                        break
                    if not _fingerprints_compatible(proto, cand, instance_tol_mm):
                        continue
                    aligned = _align_components(proto, cand, instance_tol_mm)
                    if aligned is not None:
                        R, t, _err = aligned
                        assigned[j] = True
                        insts.append((j, R, t))
                proto_groups.append((i, insts))
        except Exception:
            proto_groups = []

    if not proto_groups:
        I3 = np.eye(3, dtype=np.float64)
        Z3 = np.zeros(3, dtype=np.float64)
        proto_groups = [(i, [(i, I3.copy(), Z3.copy())]) for i in range(len(kept_components))]

    body_reports_map: dict[int, dict[str, Any]] = {}
    total_volume = 0.0
    xde_groups: list[tuple[TopoDS_Shape, list[Any]]] = []

    from .mesh_instancer import to_gp_trsf
    from OCP.gp import gp_Trsf

    for proto_idx, inst_list in proto_groups:
        tb0 = time.perf_counter()
        p_verts, p_faces = kept_components[proto_idx]
        mesh_data = _build_meshdata_from_vf_fast(p_verts, p_faces, cfg, weld=False)
        if mesh_data is None:
            comp_mesh = trimesh.Trimesh(vertices=p_verts, faces=p_faces, process=False)
            mesh_data = _trimesh_to_meshdata(comp_mesh, cfg)

        regions, rag, _face_labels = segment_mesh(mesh_data, cfg)

        fits = {}
        for reg in regions:
            fit = fit_region_primitive(mesh_data, reg, cfg)
            if cfg.enable_freeform_fallback and fit.rms_error > cfg.rms_threshold_mm * 1.5:
                fit.ptype = PrimitiveType.FREEFORM
            fits[reg.region_id] = fit

        reg_summary: dict[str, Any] = {}
        if cfg.enable_regularization:
            reg_stats = regularize_primitives(mesh_data, regions, fits, cfg)
            reg_summary = dataclasses.asdict(reg_stats)

        weighted_sq_err = 0.0
        comp_area = 0.0
        max_fit_err = 0.0
        for reg in regions:
            fit = fits[reg.region_id]
            if fit.ptype != PrimitiveType.FREEFORM:
                weighted_sq_err += (fit.rms_error ** 2) * reg.area
                comp_area += reg.area
                max_fit_err = max(max_fit_err, fit.max_error)
        fit_rms_mm = float(np.sqrt(weighted_sq_err / (comp_area + 1e-12))) if comp_area > 0 else 0.0

        try:
            proto_shape, brep_info = reconstruct_brep(mesh_data, regions, fits, cfg, rag=rag)
        except Exception as exc:
            safe_cfg = dataclasses.replace(cfg, safe_mode=True)
            proto_shape, brep_info = reconstruct_brep(mesh_data, regions, fits, safe_cfg, rag=rag)
            brep_info.setdefault("warnings", []).append(f"Body {proto_idx} isolated fallback: {exc}")

        body_elapsed = time.perf_counter() - tb0
        prim_counts = dict(Counter(f.ptype.value for f in fits.values()))
        vol = float(brep_info["volume_mm3"])
        group_trsfs: list[Any] = []

        for inst_idx, R_mat, t_vec in inst_list:
            if inst_idx == proto_idx:
                inst_shape = proto_shape
                inst_elapsed = body_elapsed
                group_trsfs.append(gp_Trsf())
            else:
                trsf = to_gp_trsf(R_mat, t_vec)
                group_trsfs.append(trsf)
                inst_shape = proto_shape.Moved(TopLoc_Location(trsf))
                inst_elapsed = 0.0
            builder.Add(compound, inst_shape)
            total_volume += vol
            body_reports_map[inst_idx] = {
                "body_index": inst_idx,
                "prototype_index": proto_idx,
                "is_reused_instance": inst_idx != proto_idx,
                "num_vertices": len(mesh_data.vertices),
                "num_faces_in": len(mesh_data.faces),
                "num_regions": len(regions),
                "primitive_counts": prim_counts,
                "fit_rms_mm": fit_rms_mm,
                "fit_max_mm": max_fit_err,
                "brep_rms_mm": float(brep_info["brep_rms_mm"]),
                "brep_max_mm": float(brep_info["brep_max_mm"]),
                "brep_valid": bool(brep_info["brep_valid"]),
                "is_solid": bool(brep_info["is_solid"]),
                "volume_mm3": vol,
                "fillets_rebuilt": int(brep_info.get("fillets_rebuilt", 0)),
                "regularization_summary": reg_summary,
                "warnings": list(brep_info.get("warnings", [])),
                "elapsed_sec": inst_elapsed,
            }
        xde_groups.append((proto_shape, group_trsfs))

    body_reports = [body_reports_map[i] for i in range(len(kept_components))]

    solid_exp = TopExp_Explorer(compound, TopAbs_SOLID)
    num_solids = 0
    while solid_exp.More():
        num_solids += 1
        solid_exp.Next()

    assembly_valid = bool(BRepCheck_Analyzer(compound).IsValid())
    export_step(
        compound,
        output_step,
        export_style=cfg.step_export_style,
        step_schema=cfg.step_schema,
        prebuilt_xde_groups=xde_groups if len(body_reports) >= 2 else None,
    )
    total_elapsed = time.perf_counter() - t0

    return {
        "input_path": str(input_path),
        "output_step": str(output_step),
        "occ_backend": BACKEND,
        "raw_components": len(raw_components),
        "filtered_noise_components": filtered_noise,
        "num_bodies": len(body_reports),
        "unique_prototypes": len(proto_groups),
        "reuse_ratio": round(1.0 - len(proto_groups) / max(1, len(body_reports)), 4),
        "num_solids": num_solids,
        "assembly_valid": assembly_valid,
        "total_volume_mm3": total_volume,
        "elapsed_sec": total_elapsed,
        "bodies": body_reports,
    }


__all__ = [
    "FBXBackendNotFoundError",
    "SUPPORTED_BRIDGE_FORMATS",
    "SUPPORTED_DIRECT_FORMATS",
    "SUPPORTED_FORMATS",
    "detect_fbx_backend",
    "fast_brep_deviation_kdtree",
    "load_mesh_with_fbx_bridge",
    "split_and_reconstruct_assembly",
]
