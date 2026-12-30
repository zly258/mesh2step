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


from ..geometry.brep_sampling import _extract_brep_triangulation, _point_to_triangles_dist_vec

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


def _complete_sphere_distances(shape, points):
    """Exact distance for a single untrimmed spherical boundary.

    Refuse trimmed hemispheres, hollow solids, extra faces and incomplete
    domains. This avoids tessellation sagitta and nearest-neighbour work
    for the exact analytic case, including offcentre/transformed spheres.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Sphere
    from OCP.BRepGProp import BRepGProp
    try:
        exp=TopExp_Explorer(shape,TopAbs_FACE)
        if not exp.More():
            return None
        face=_as_face(exp.Current());exp.Next()
        if exp.More():
            return None
        surf=BRepAdaptor_Surface(face)
        if surf.GetType()!=GeomAbs_Sphere:
            return None
        if (surf.LastUParameter()-surf.FirstUParameter()<2*np.pi-1e-7 or
                surf.LastVParameter()-surf.FirstVParameter()<np.pi-1e-7):
            return None
        sphere=surf.Sphere()
        radius=float(sphere.Radius())
        props=GProp_GProps()
        BRepGProp.SurfaceProperties_s(face,props)
        area=4*np.pi*radius**2
        if abs(float(props.Mass())-area)>max(1e-9,area*1e-7):
            return None
        center=np.asarray(sphere.Location().Coord(),dtype=float)
        return np.abs(np.linalg.norm(points-center,axis=1)-radius)
    except Exception:
        return None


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
    sphere_distances = _complete_sphere_distances(shape, pts)
    if sphere_distances is not None:
        return float(np.sqrt(np.mean(sphere_distances**2))), float(np.max(sphere_distances)), sphere_distances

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
    if refine_tail:
        dists_k = _point_to_triangles_dist_vec(
            pts[:, None, :], a[cand_tris], b[cand_tris], c[cand_tris]
        )
        best_k = np.argmin(dists_k, axis=1)
        per_vertex_dists = dists_k[np.arange(n_pts), best_k]
        best_tri = cand_tris[np.arange(n_pts), best_k]
    else:
        # Multiple barycentric reference samples may point to the same
        # triangle, especially on big planar caps. Evaluate each unique
        # point/triangle pair only once. The candidate set is unchanged.
        ordered = np.sort(cand_tris, axis=1)
        keep = np.ones_like(ordered, dtype=bool)
        keep[:,1:] = ordered[:,1:] != ordered[:,:-1]
        row,col = np.nonzero(keep)
        ids = ordered[row,col]
        distances = _point_to_triangles_dist_vec(pts[row],a[ids],b[ids],c[ids])
        per_vertex_dists = np.full(n_pts, np.inf)
        np.minimum.at(per_vertex_dists,row,distances)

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


_ASSEMBLY_AGGREGATE_TRIANGLE_BUDGET=500000


def _bounded_closed_occurrence_reference(identity, component_count, tolerance):
    """Distinguish complete low-fidelity native reference from missing geometry.

    Does not change a failed strict occurrence audit to verified. Only a
    bounded, closed positive source with complete native-face witnesses
    may remain a C reference; open/missing/invalid occurrences stay F.
    """
    if (identity.get("expected")!=component_count or identity.get("actual")!=component_count
            or len(identity.get("matches",[]))!=component_count):
        return False
    if any(e.get("reason")!="geometry_or_topology_mismatch" for e in identity.get("errors",[])):
        return False
    for p in identity["matches"]:
        if ("error" in p or not p.get("source_is_volume") or p.get("num_solids")!=1
            or p.get("valid_solids")!=1 or p.get("free_edges")!=0 or p.get("invalid_faces")!=0
            or p.get("native_face_witness_count")!=p.get("num_faces")
            or p.get("volume_relative_difference") is None or p["volume_relative_difference"]>.01
            or not np.isfinite(p.get("bbox_max_error_mm",np.inf))
            or p["bbox_max_error_mm"]>2*tolerance
            or max(p.get("mesh_to_step_max_mm",np.inf),p.get("step_to_mesh_max_mm",np.inf))+p.get("tessellation_deflection_mm",np.inf)>2*tolerance):
            return False
    return True


def _accept_verified_occurrence_assembly(delivery, identity, body_reports, component_count, tolerance, *, reference_only=False):
    """Certify a large assembly by exhaustive per-occurrence witnesses.

    The 500k aggregate sampling cap must not reject a complete assembly
    solely because concatenating all source triangles is expensive. Every
    occurrence must independently match its source geometry/volume, and
    assembly-level topology/volume must be consistent. References, open
    shells, missing parts and any repaired/unknown source stay outside A/B.
    """
    if (not identity.get("verified") or identity.get("expected")!=component_count
            or identity.get("actual")!=component_count or len(body_reports)!=component_count
            or not delivery.get("brep_valid") or not delivery.get("is_solid")
            or delivery.get("num_solids")!=component_count or delivery.get("free_edges")!=0
            or delivery.get("invalid_faces")!=0):
        return False
    parts=identity.get("matches",[])
    if len(parts)!=component_count or any(
        not p.get("verified") or not p.get("source_is_volume") or p.get("num_solids")!=1
        or p.get("valid_solids")!=1 or p.get("free_edges")!=0 or p.get("invalid_faces")!=0
        or p.get("native_face_witness_count")!=p.get("num_faces")
        or p.get("volume_relative_difference") is None or p["volume_relative_difference"]>.01
        or max(p["mesh_to_step_max_mm"],p["step_to_mesh_max_mm"])+p["tessellation_deflection_mm"]>tolerance
        for p in parts):
        return False
    permitted=("A","B","C") if reference_only else ("A","B")
    if any(b.get("part_delivery_grade") not in permitted or b.get("preprocessing",{}).get("geometry_repair_applied")
           or b.get("inward_source_reference") for b in body_reports):
        return False
    src_volume=sum(float(p["source_volume_mm3"]) for p in parts)
    native_volume=sum(float(p["step_volume_mm3"]) for p in parts)
    if src_volume<=0 or abs(native_volume-src_volume)/src_volume>.01 or abs(float(delivery["volume_mm3"])-native_volume)/src_volume>1e-5:
        return False
    delivery["deviation"]={"method":"per-occurrence bidirectional samples; every source occurrence and native face verified",
        "reference":"source occurrence geometry in original positions",
        "mesh_to_step":{"max_mm":max(p["mesh_to_step_max_mm"] for p in parts)},
        "step_to_mesh":{"max_mm":max(p["step_to_mesh_max_mm"] for p in parts)},
        "native_face_witness_count":sum(p["native_face_witness_count"] for p in parts),
        "bbox_max_difference_mm":max(p["bbox_max_error_mm"] for p in parts),
        "brep_tessellation_deflection_mm":max(p["tessellation_deflection_mm"] for p in parts),
        "source_watertight":True,"source_connected_components":component_count,
        "source_volume_mm3":src_volume,"volume_relative_difference":abs(native_volume-src_volume)/src_volume}
    if reference_only:
        delivery["quality_grade"]="C"
        delivery["quality_reasons"]=["Complete independently verified occurrences include reference-grade geometry; not reverse success."]
        delivery["occurrence_only_reference_verification"]=True
    else:
        delivery["quality_grade"]="B" if any(b["part_delivery_grade"]=="B" for b in body_reports) else "A"
        delivery["quality_reasons"]=[]
        delivery["occurrence_only_assembly_acceptance"]=True
    return True


def split_and_reconstruct_assembly(
    input_path: str | Path,
    output_step: str | Path,
    cfg: PipelineConfig | None = None,
    min_component_faces: int = 1,
    min_component_area_ratio: float = 0.0,
    use_instancing: bool = True,
    instance_tol_mm: float = 0.01,
    stage_callback=None,
    _verified_stl_parts=None,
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
    stage_seconds = {}
    stage_started = t0

    def stage_done(name):
        nonlocal stage_started
        now = time.perf_counter()
        stage_seconds[name] = now - stage_started
        stage_started = now
        if stage_callback is not None:
            stage_callback(name, stage_seconds[name])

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

    # Explicit FBX occurrences take priority over geometric connectivity.
    # Two distinct model nodes can touch or even share identical boundary
    # coordinates; welding them together would destroy source identity.
    raw_component_meta=[];structure_source="mesh_connectivity"
    raw_vf_components=None
    if _verified_stl_parts is not None:
        raw_vf_components=_verified_stl_parts
        structure_source="stl_positive_closed_components"
        for k in range(len(raw_vf_components)):
            raw_component_meta.append({"source_geometry_id":k,"source_model_id":k,
                "source_node_ids":[k],"source_node_path":[f"Component_{k+1:04d}"],
                "source_subcomponent_index":0,"source_world_transform_mm":np.eye(4).tolist()})
        # STL has no source instancing/scene identity. Initially preserve
        # every detected positive shell as an independent named occurrence.
        use_instancing=False
    if Path(input_path).suffix.lower()==".fbx":
        from ..io.fbx_loader import load_fbx_parts
        from ..io.mesh_loader import length_scale_for_unit
        try:
            parts=load_fbx_parts(input_path,length_scale_for_unit(input_path,cfg.input_unit))
        except ValueError as exc:
            if "Legacy FBX has no explicit model identity" not in str(exc):raise
            parts=[]
        if parts:
            raw_vf_components=[];structure_source="fbx_model_occurrences"
            for part in parts:
                # Only weld inside this explicit source occurrence.
                local=trimesh.Trimesh(vertices=part.vertices,faces=part.faces,process=False)
                local.merge_vertices()
                pieces=list(local.split(only_watertight=False,repair=False)) or [local]
                for k,c in enumerate(pieces):
                    raw_vf_components.append((np.ascontiguousarray(c.vertices,dtype=np.float64),
                                              np.ascontiguousarray(c.faces,dtype=np.int64)))
                    raw_component_meta.append({"source_geometry_id":part.geometry_id,
                        "source_model_id":part.model_id,"source_node_path":list(part.model_path),
                        "source_node_ids":list(part.model_path_ids),
                        "source_subcomponent_index":k,
                        "source_world_transform_mm":part.world_transform_mm.tolist()})
    # Fast pure-NumPy/SciPy STL splitting (avoids trimesh load/split & networkx overhead)
    if raw_vf_components is None:
        raw_vf_components = _weld_and_split_stl_components_fast(Path(input_path), cfg.input_unit)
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

    kept_items=[]
    for idx,((v, f), area) in enumerate(zip(raw_vf_components, comp_areas)):
        if len(f) >= min_component_faces and area >= area_cutoff:
            kept_items.append((area, v, f,idx))

    if not kept_items:
        best_i = int(np.argmax(comp_areas))
        kept_items = [(comp_areas[best_i], raw_vf_components[best_i][0], raw_vf_components[best_i][1],best_i)]

    # Deterministic ordering: largest surface area first; source node
    # identity follows the index through sorting and reconstruction.
    kept_items.sort(key=lambda item: item[0], reverse=True)
    kept_components: list[tuple[np.ndarray, np.ndarray]] = [(v, f) for _, v, f,_ in kept_items]
    kept_source_meta=[raw_component_meta[i] if raw_component_meta else {} for _,_,_,i in kept_items]
    raw_components = raw_vf_components
    filtered_noise = len(raw_components) - len(kept_components)
    # Explicit assembly splitting must not silently turn inward source
    # shells into independent positive material. The raw signed volume
    # is only a prefilter; confirm closed consistent orientation.
    from .void_shells import oriented_source_shells
    inward_indices=set()
    for i,(v,f) in enumerate(kept_components):
        p=v[f]-v.mean(axis=0)
        signed=float(np.einsum("ij,ij->",p[:,0],np.cross(p[:,1],p[:,2]))/6.)
        if signed<0:
            shells=oriented_source_shells(v,f)
            if len(shells)==1 and shells[0]["volume"]<0:inward_indices.add(i)
    stage_done("assembly_split")

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)

    # Optional mesh-level rigid-body prototype deduplication (reconstruct identical parts once)
    proto_groups: list[tuple[int, list[tuple[int, np.ndarray, np.ndarray]]]] = []
    if use_instancing and structure_source=="fbx_model_occurrences":
        # Source-assigned geometry identities, not near-equal bounding boxes.
        # Reuse only a proper rigid transform verified against every vertex
        # and triangle. Mirrored/scaled variants remain separate prototypes.
        assigned=set()
        for i,(v,f) in enumerate(kept_components):
            if i in assigned:continue
            a=kept_source_meta[i];assigned.add(i)
            inst=[(i,np.eye(3),np.zeros(3))]
            for j,(w,g) in enumerate(kept_components):
                if j<=i or j in assigned or i in inward_indices or j in inward_indices:continue
                b=kept_source_meta[j]
                if a["source_geometry_id"]!=b["source_geometry_id"] or a["source_subcomponent_index"]!=b["source_subcomponent_index"]:continue
                if v.shape!=w.shape or f.shape!=g.shape or not np.array_equal(f,g):continue
                transform=np.asarray(b["source_world_transform_mm"])@np.linalg.inv(np.asarray(a["source_world_transform_mm"]))
                R,t=transform[:3,:3],transform[:3,3]
                if not np.allclose(R.T@R,np.eye(3),rtol=0,atol=1e-9) or abs(np.linalg.det(R)-1)>1e-9:continue
                if np.max(np.linalg.norm(v@R.T+t-w,axis=1))>1e-7:continue
                assigned.add(j);inst.append((j,R,t))
            proto_groups.append((i,inst))
    elif use_instancing and len(kept_components) >= 2:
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
                    # Inward shells are exact signed source references,
                    # not positive repeated material. Even tiny source
                    # variations can change their small signed volumes;
                    # preserve each original shell instead of instancing.
                    if assigned[j] or i in inward_indices or j in inward_indices:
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

    stage_done("assembly_instances")
    body_reports_map: dict[int, dict[str, Any]] = {}
    total_volume = 0.0
    xde_groups: list[tuple[TopoDS_Shape, list[Any]]] = []
    xde_occurrences=[];xde_expected={}

    from .mesh_instancer import to_gp_trsf
    from OCP.gp import gp_Trsf

    for proto_idx, inst_list in proto_groups:
        tb0 = time.perf_counter()
        p_verts, p_faces = kept_components[proto_idx]
        prefix = f"body_{proto_idx}_{len(p_faces)}tri_{len(inst_list)}instances"
        mesh_data = _build_meshdata_from_vf_fast(p_verts, p_faces, cfg, weld=False)
        if mesh_data is None:
            comp_mesh = trimesh.Trimesh(vertices=p_verts, faces=p_faces, process=False)
            mesh_data = _trimesh_to_meshdata(comp_mesh, cfg)

        from ..io.mesh_loader import effective_geometry_config
        body_cfg=effective_geometry_config(mesh_data,cfg)
        proto_shape=None
        part_report=None
        if structure_source in ("fbx_model_occurrences","stl_positive_closed_components") and proto_idx not in inward_indices:
            # Explicit objects use the complete production conversion per
            # prototype, including the same independent STEP readback and
            # repair as a standalone model. Assemble read-back topology,
            # not unverified pre-export shapes.
            import tempfile
            from ..pipeline import convert_mesh_to_step
            from ..export.step_audit import read_step_shape
            with tempfile.TemporaryDirectory(prefix="mesh2step_source_part_") as directory:
                source=Path(directory)/"part.obj"
                target=Path(directory)/"part.step"
                with source.open("w",encoding="ascii") as stream:
                    np.savetxt(stream,p_verts,fmt="v %.17g %.17g %.17g")
                    np.savetxt(stream,p_faces+1,fmt="f %d %d %d")
                part_report=convert_mesh_to_step(source,target,dataclasses.replace(
                    body_cfg,input_unit="mm",step_export_style="single_solid"),
                    stage_callback=(lambda name,elapsed:stage_callback(prefix+"_"+name,elapsed)) if stage_callback else None)
                if not target.exists():
                    raise RuntimeError(f"Structured source part {proto_idx} produced no readable STEP")
                proto_shape=read_step_shape(target)
                if proto_shape.IsNull():
                    raise RuntimeError(f"Structured source part {proto_idx} returned null STEP")
                # Last-resort exact reference is local to a *failed* part,
                # not an excuse to replace valid neighboring prototypes.
                # The complete production path (analytic and NURBS) has
                # already been tried. Preserve strict source fidelity even
                # when the original mesh cannot justify smooth recovery.
                from ..export.xde_step_writer import audit_source_occurrence_shape
                decision=audit_source_occurrence_shape(proto_shape,p_verts,p_faces,body_cfg.rms_threshold_mm)
                # Do not destroy an already closed, native analytic body
                # only because a stricter per-occurrence sampling pass
                # disagrees with the first audit. Keep honest strict grade
                # rejection, but use exact facets only as a real last resort
                # (open, grossly mismatched or already faceted result).
                from ..export.delivery_recovery import gross_source_mismatch
                existing=part_report.delivery_audit
                preserve_native=(part_report.is_solid and part_report.brep_valid
                    and existing.get("analytic_area_ratio",0.)>=.999
                    and not any(str(w).startswith(("FACETED_REFERENCE","FACETED_REDUCED","FACETED_INCOMPLETE","REGION_UNREPRESENTED")) for w in part_report.warnings)
                    and not gross_source_mismatch(existing,body_cfg.rms_threshold_mm,part_report.warnings))
                source_shells=(oriented_source_shells(p_verts,p_faces) if not decision["verified"]
                               and not preserve_native
                               and len(p_faces)<=min(25000,int(body_cfg.max_speculative_region_faces)) else [])
                if len(source_shells)==1 and source_shells[0]["volume"]>0:
                    from .brep_builder import build_ultra_safe_faceted_shape
                    from ..export.step_audit import audit_delivery
                    from types import SimpleNamespace
                    try:
                        reference,ref_info=build_ultra_safe_faceted_shape(mesh_data,max_tris=len(p_faces),
                            max_source_tris=len(p_faces),max_exact_solid_tris=len(p_faces),preserve_small_source_triangles=True)
                        if ref_info.get("source_triangle_coverage")==len(p_faces) and ref_info.get("exact_faceted_reference_solid"):
                            ref_path=Path(directory)/"exact_source_reference.step"
                            export_step(reference,ref_path,use_xde=False,step_schema=body_cfg.step_schema)
                            ref_audit=audit_delivery(ref_path,SimpleNamespace(vertices=p_verts,faces=p_faces),body_cfg.rms_threshold_mm)
                            ref_shape=read_step_shape(ref_path)
                            verified=audit_source_occurrence_shape(ref_shape,p_verts,p_faces,body_cfg.rms_threshold_mm)
                            if (verified["verified"] and ref_audit["is_solid"] and ref_audit["num_faces"]==len(p_faces)
                                    and ref_audit["num_solids"]==1 and ref_audit["free_edges"]==0):
                                initial=part_report.delivery_audit
                                proto_shape=ref_shape;part_report.quality_grade="C"
                                part_report.brep_valid=True;part_report.is_solid=True;part_report.volume_mm3=ref_audit["volume_mm3"]
                                part_report.brep_rms_mm=max(ref_audit["deviation"]["mesh_to_step"]["rms_mm"],ref_audit["deviation"]["step_to_mesh"]["rms_mm"])
                                part_report.brep_max_mm=max(ref_audit["deviation"]["mesh_to_step"]["max_mm"],ref_audit["deviation"]["step_to_mesh"]["max_mm"])
                                ref_audit["quality_grade"]="C";ref_audit["initial_part_delivery"]=initial
                                ref_audit["exact_source_component_reference"]=True
                                ref_audit.setdefault("quality_reasons",[]).append("exact source component reference, not analytic recovery")
                                part_report.delivery_audit=ref_audit
                                part_report.warnings.append("FACETED_REFERENCE: independently verified exact source component after strict native part geometry failed; not reverse success.")
                    except Exception as exc:
                        part_report.warnings.append(f"Exact component reference declined: {exc}")
            brep_info={"brep_valid":part_report.brep_valid,"is_solid":part_report.is_solid,
                       "volume_mm3":part_report.volume_mm3,"brep_rms_mm":part_report.brep_rms_mm,
                       "brep_max_mm":part_report.brep_max_mm,"warnings":part_report.warnings,
                       "fillets_rebuilt":part_report.fillets_rebuilt}
            regions=[];fits={};reg_summary=part_report.regularization_summary
            fit_rms_mm=part_report.fit_rms_mm;max_fit_err=part_report.fit_max_mm
            stage_done(prefix+"_full_production_readback")
        elif proto_idx in inward_indices:
            # Keep exact source orientation as a reference shell. No
            # containment or subtraction is guessed. Preserve raw winding.
            from .feature_surfaces import _build_indexed_triangle_faces,_pack_connected_reference_patches
            from ..export.step_audit import audit_shape
            if len(p_faces)>12000:
                raise RuntimeError("Inward source shell exceeds exact reference budget; no positive solid was invented")
            fs=_build_indexed_triangle_faces(p_verts,p_faces)
            if fs.represented_triangles!=len(p_faces):
                raise RuntimeError("Incomplete inward source shell reference")
            bb_in=BRep_Builder();proto_shape=TopoDS_Compound();bb_in.MakeCompound(proto_shape)
            for patch in _pack_connected_reference_patches(fs):bb_in.Add(proto_shape,patch)
            check=audit_shape(proto_shape)
            if not check["brep_valid"] or check["num_faces"]!=len(p_faces) or check["num_solids"]:
                raise RuntimeError("Invalid inward source shell reference")
            brep_info={"brep_valid":True,"is_solid":False,"volume_mm3":0.,"brep_rms_mm":0.,
                       "source_triangle_coverage":len(p_faces),"source_triangles":len(p_faces),
                       "brep_max_mm":0.,"warnings":["INWARD_SOURCE_SHELL_REFERENCE: original inward shell preserved; parent material not inferred."]}
            regions=[];fits={};reg_summary={};fit_rms_mm=0.;max_fit_err=0.
            stage_done(prefix + "_inward_reference")
        elif (body_cfg.safe_mode and body_cfg.enable_verified_reduced_reference
                and 30000<=len(mesh_data.faces)<=150000):
            # Safe mode + explicit reduction opt-in permits a large
            # prototype reference before expensive native fitting.
            from .reduced_reference import build_verified_reduced_reference
            alternative=build_verified_reduced_reference(mesh_data,body_cfg)
            if alternative is not None:
                proto_shape,brep_info=alternative
                regions=[];fits={};reg_summary={};fit_rms_mm=0.;max_fit_err=0.
            stage_done(prefix + "_verified_reduced_candidate")
        if proto_shape is None:
            regions, rag, _face_labels = segment_mesh(mesh_data, body_cfg)
            stage_done(prefix + "_segment")

            fits = {}
            for reg in regions:
                fit = fit_region_primitive(mesh_data, reg, body_cfg)
                if body_cfg.enable_freeform_fallback and fit.rms_error > body_cfg.rms_threshold_mm * 1.5:
                    fit.ptype = PrimitiveType.FREEFORM
                fits[reg.region_id] = fit

            stage_done(prefix + "_fit")
            from ..geometry.region_refinement import refine_automatic_regions
            regions, fits, rag, _face_labels = refine_automatic_regions(mesh_data, regions, fits, body_cfg)
            reg_summary: dict[str, Any] = {}
            if body_cfg.enable_regularization:
                reg_stats = regularize_primitives(mesh_data, regions, fits, body_cfg)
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
                proto_shape, brep_info = reconstruct_brep(mesh_data, regions, fits, body_cfg, rag=rag)
            except Exception as exc:
                safe_cfg = dataclasses.replace(body_cfg, safe_mode=True)
                proto_shape, brep_info = reconstruct_brep(mesh_data, regions, fits, safe_cfg, rag=rag)
                brep_info.setdefault("warnings", []).append(f"Body {proto_idx} isolated fallback: {exc}")

        stage_done(prefix + "_reconstruct")
        if (part_report is None and proto_idx not in inward_indices and body_cfg.safe_mode
                and body_cfg.enable_verified_reduced_reference):
            from .assembly_reference import recover_explicit_prototype_reference
            proto_shape,brep_info=recover_explicit_prototype_reference(proto_shape,brep_info,mesh_data,body_cfg)
            stage_done(prefix + "_source_preflight")
        body_elapsed = time.perf_counter() - tb0
        prim_counts = part_report.primitive_counts if part_report else dict(Counter(f.ptype.value for f in fits.values()))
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
            if structure_source in ("fbx_model_occurrences","stl_positive_closed_components"):
                from ..export.xde_step_writer import XdeOccurrenceSpec,CATEGORY_COLORS
                meta=kept_source_meta[inst_idx]
                leaf=f"Geometry_{meta['source_geometry_id']}_{meta['source_model_id']}_{meta['source_subcomponent_index']}"
                xde_expected[tuple(meta["source_node_path"])+(leaf,)]=kept_components[inst_idx]
                xde_occurrences.append(XdeOccurrenceSpec(proto_idx,proto_shape,
                    tuple(zip(meta["source_node_ids"],meta["source_node_path"])),leaf,
                    group_trsfs[-1],CATEGORY_COLORS["solid"]))
            total_volume += vol
            body_reports_map[inst_idx] = {
                "body_index": inst_idx,
                **kept_source_meta[inst_idx],
                "prototype_index": proto_idx,
                "is_reused_instance": inst_idx != proto_idx,
                "num_vertices": len(mesh_data.vertices),
                "num_faces_in": len(mesh_data.faces),
                "num_regions": part_report.num_regions if part_report else len(regions),
                "part_delivery_grade":part_report.quality_grade if part_report else None,
                "part_delivery_audit":part_report.delivery_audit if part_report else None,
                # Primitive counts describe the attempted fitting stage,
                # not the final STEP when a source-reference rescue wins.
                "primitive_counts": prim_counts,
                "analytic_fit_performed":bool(regions) or bool(part_report and part_report.num_regions),
                "reference_kind":("inward_source_shell" if inst_idx in inward_indices else
                    "reduced_source_facets" if brep_info.get("reduced_reference_evidence") else
                    "exact_source_facets" if brep_info.get("assembly_reference_preflight") and
                        brep_info.get("source_triangle_coverage")==len(mesh_data.faces) else None),
                "source_triangle_coverage":brep_info.get("source_triangle_coverage"),
                "exact_faceted_reference_solid":bool(brep_info.get("exact_faceted_reference_solid")),
                "fit_rms_mm": fit_rms_mm,
                "fit_max_mm": max_fit_err,
                "brep_rms_mm": float(brep_info["brep_rms_mm"]),
                "brep_max_mm": float(brep_info["brep_max_mm"]),
                "brep_valid": bool(brep_info["brep_valid"]),
                "is_solid": bool(brep_info["is_solid"]),
                "volume_mm3": vol,
                "fillets_rebuilt": int(brep_info.get("fillets_rebuilt", 0)),
                "regularization_summary": reg_summary,
                "preprocessing": dict(getattr(mesh_data,"preprocess_report",{}) or {}),
                "warnings": list(brep_info.get("warnings", [])),
                "reduced_reference_evidence":brep_info.get("reduced_reference_evidence"),
                "assembly_reference_preflight":brep_info.get("assembly_reference_preflight"),
                "inward_source_reference":inst_idx in inward_indices,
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
    if xde_occurrences:
        from ..export.xde_step_writer import export_xde_step
        # Do not use the generic shape-similarity grouping for a source
        # assembly. Explicit occurrence identities must survive STEP export.
        export_xde_step([],output_step,assembly_name=Path(output_step).stem,
                        step_schema=cfg.step_schema,occurrences=xde_occurrences)
    else:
        export_step(
            compound, output_step, export_style=cfg.step_export_style,
            step_schema=cfg.step_schema,
            prebuilt_xde_groups=xde_groups if len(body_reports) >= 2 else None,
        )
    stage_done("assembly_export")
    from ..export.step_audit import audit_delivery
    from ..export.delivery_recovery import gross_source_mismatch
    from types import SimpleNamespace
    # Reuse exact, unit-normalized source components, including any
    # explicitly filtered ones. Never certify an assembly on BRep validity
    # alone; even valid solids can have misplaced/missing instances.
    source_triangles=sum(len(f) for _,f in raw_components)
    source_ref=None
    if source_triangles<=_ASSEMBLY_AGGREGATE_TRIANGLE_BUDGET:
        vertices=[];faces=[];offset=0
        for v,f in raw_components:
            vertices.append(v);faces.append(f+offset);offset+=len(v)
        vv=np.vstack(vertices);ff=np.vstack(faces)
        repaired=any(b["preprocessing"].get("geometry_repair_applied") for b in body_reports)
        source_ref=SimpleNamespace(vertices=vv,faces=ff,
                preprocess_report={"geometry_repair_applied":repaired,"source_component_count":len(raw_components),
                                   "explicit_mixed_reference":bool((cfg.safe_mode and cfg.enable_verified_reduced_reference) or inward_indices or any(b.get("reduced_reference_evidence") or b.get("assembly_reference_preflight") for b in body_reports))})
        if repaired:
            source_ref.source_vertices=vv;source_ref.source_faces=ff
    delivery = audit_delivery(output_step,source_ref,cfg.rms_threshold_mm)
    source_audit_key="fbx_occurrence_audit" if structure_source=="fbx_model_occurrences" else "stl_component_audit"
    if xde_occurrences:
        from ..export.xde_step_writer import audit_xde_occurrences
        try:
            source_identity=audit_xde_occurrences(output_step,xde_expected,cfg.rms_threshold_mm)
        except Exception as exc:
            source_identity={"verified":False,"error":str(exc)}
        delivery[source_audit_key]=source_identity
        if not source_identity["verified"]:
            bounded_reference=(structure_source=="stl_positive_closed_components"
                and delivery.get("is_solid") and delivery.get("brep_valid")
                and _bounded_closed_occurrence_reference(source_identity,len(raw_components),cfg.rms_threshold_mm))
            if bounded_reference:
                delivery["quality_grade"]="C"
                delivery["bounded_closed_occurrence_reference"]=True
                delivery.setdefault("quality_reasons",[]).append("Complete positive STL components preserved as closed reference; strict occurrence geometry not verified")
            else:
                delivery["quality_grade"]="F"
                delivery.setdefault("quality_reasons",[]).append("Source occurrence hierarchy or geometry failed independent STEP readback")
    delivery["input_component_count"] = len(raw_components)
    delivery["requested_filtered_components"] = filtered_noise
    if source_ref is None:
        delivery.setdefault("quality_reasons", []).append("assembly source audit exceeds bounded triangle budget")
    degraded=[w for b in body_reports for w in b.get("warnings",[])
               if str(w).startswith(("FACETED_REFERENCE","FACETED_REDUCED","FACETED_INCOMPLETE","REGION_UNREPRESENTED","INWARD_SOURCE_SHELL_REFERENCE"))]
    if filtered_noise:
        delivery.setdefault("quality_reasons", []).append("explicit component filtering changed source coverage")
        if delivery["brep_valid"]:delivery["quality_grade"]="C"
    elif source_ref is not None and gross_source_mismatch(delivery,cfg.rms_threshold_mm,degraded):
        delivery["source_reference_unsafe"]=True
        delivery["quality_grade"]="F"
        delivery.setdefault("quality_reasons", []).append("assembly gross source mismatch; diagnostic output only")
    if source_ref is not None and source_ref.preprocess_report.get("explicit_mixed_reference") and not filtered_noise:
        identity=delivery.get("source_reference_component_identity") or delivery.get("source_solid_identity")
        if (not identity or identity.get("matched_components")!=len(raw_components)
                or identity.get("all_sampled_geometry_within_tolerance") is False):
            delivery["source_reference_unsafe"]=True
            delivery["quality_grade"]="F"
            delivery.setdefault("quality_reasons",[]).append("explicit source reference assembly failed strict per-component geometry verification")
    if degraded:
        delivery["degraded_regions"]=degraded
        delivery.setdefault("quality_reasons", []).append("one or more assembly source regions use reference facets")
        if delivery["quality_grade"] in ("A","B"):delivery["quality_grade"]="C"
    if xde_occurrences and any(b.get("part_delivery_grade")=="F" for b in body_reports):
        delivery["quality_grade"]="F"
        delivery.setdefault("quality_reasons",[]).append("at least one explicit source prototype failed standalone delivery audit")
    elif xde_occurrences and delivery["quality_grade"] in ("A","B") and any(b.get("part_delivery_grade")=="C" for b in body_reports):
        delivery["quality_grade"]="C"
        delivery.setdefault("quality_reasons",[]).append("at least one explicit source prototype is reference-grade")
    if xde_occurrences and not delivery.get(source_audit_key,{}).get("verified",False):
        if not delivery.get("bounded_closed_occurrence_reference"):
            delivery["quality_grade"]="F"
    elif (source_ref is None and xde_occurrences and not filtered_noise and not inward_indices):
        reference_only=bool(degraded or any(b.get("part_delivery_grade")=="C" for b in body_reports))
        # Missing/unrepresented/reduced regions are not bounded native/facet
        # references. Never make a blanket geometry-complete claim for them.
        unsafe_degraded=any(str(w).startswith(("FACETED_REDUCED","FACETED_INCOMPLETE","REGION_UNREPRESENTED")) for w in degraded)
        if not unsafe_degraded:
            _accept_verified_occurrence_assembly(delivery,delivery.get(source_audit_key,{}),body_reports,
                    len(raw_components),float(cfg.rms_threshold_mm),reference_only=reference_only)
    stage_done("assembly_readback_audit")
    total_elapsed = time.perf_counter() - t0

    return {
        "input_path": str(input_path),
        "output_step": str(output_step),
        "occ_backend": BACKEND,
        "raw_components": len(raw_components),
        "structure_source":structure_source,
        "explicit_source_occurrences":len({(a["source_geometry_id"],a["source_model_id"]) for a in raw_component_meta}),
        "filtered_noise_components": filtered_noise,
        "num_bodies": len(body_reports),
        "unique_prototypes": len(proto_groups),
        "reuse_ratio": round(1.0 - len(proto_groups) / max(1, len(body_reports)), 4),
        "num_solids": int(delivery.get("num_solids", 0)),
        "assembly_valid": bool(delivery.get("brep_valid")),
        "total_volume_mm3": float(delivery.get("volume_mm3", 0.0)),
        "delivery_audit": delivery,
        "quality_grade": delivery["quality_grade"],
        "pre_export_num_solids": num_solids,
        "pre_export_assembly_valid": assembly_valid,
        "pre_export_volume_mm3": total_volume,
        "elapsed_sec": total_elapsed,
        "stage_seconds": stage_seconds,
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
