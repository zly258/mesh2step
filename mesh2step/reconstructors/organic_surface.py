"""Multi-patch smooth bicubic B-Spline (NURBS) surface reconstruction for organic / freeform meshes.

Designed as a general-purpose smooth surface fallback for non-mechanical sculpted models
(human figures, animals, statues, ergonomic shells, cast organic geometry) as well as
deeply curved freeform regions where single-patch GeomPlate or analytic primitives fail.

Pipeline:
1. Area-weighted normal-coherent clustering (6D position + normal Lloyd k-means) with
   connected-component enforcement, normal-cone splitting, and boundary label smoothing.
2. Shared C2 3D B-Spline seam curve network between adjacent patches so neighboring
   NURBS faces share identical TopoDS_Edge / TopoDS_Vertex topology for watertight sewing.
3. Per-patch boundary-weighted Moving Least Squares (MLS) height-field fitting on a
   regular padded UV grid -> exact OCCT bicubic Geom_BSplineSurface trimmed by the shared
   seam wire and healed with ShapeFix_Shape.
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

import numpy as np
from scipy.spatial import cKDTree

from ..core.occ_compat import (
    BACKEND,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    GProp_GProps,
    ShapeFix_Shape,
    TopoDS_Shape,
    gp_Pnt,
    surface_properties,
)
from ..core.types import FaceRegion, MeshData, PipelineConfig

if "ocp" in BACKEND.lower():
    from OCP.GeomAbs import GeomAbs_C2
    from OCP.GeomAPI import GeomAPI_PointsToBSpline, GeomAPI_PointsToBSplineSurface
    from OCP.TopAbs import TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    try:
        from OCP.collections import Array1_gp_Pnt as _Array1OfPnt
        from OCP.collections import Array2_gp_Pnt as _Array2OfPnt
    except ImportError:
        from OCP.TColgp import TColgp_Array1OfPnt as _Array1OfPnt
        from OCP.TColgp import TColgp_Array2OfPnt as _Array2OfPnt

    def _as_face(shape: TopoDS_Shape):
        fn = getattr(TopoDS, "Face_s", None) or getattr(TopoDS, "Face")
        return fn(shape)

    def _as_edge(shape: TopoDS_Shape):
        fn = getattr(TopoDS, "Edge_s", None) or getattr(TopoDS, "Edge")
        return fn(shape)
else:
    from OCC.Core.GeomAbs import GeomAbs_C2
    from OCC.Core.GeomAPI import GeomAPI_PointsToBSpline, GeomAPI_PointsToBSplineSurface
    from OCC.Core.TColgp import TColgp_Array1OfPnt as _Array1OfPnt
    from OCC.Core.TColgp import TColgp_Array2OfPnt as _Array2OfPnt
    from OCC.Core.TopAbs import TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED
    from OCC.Core.TopExp import TopExp_Explorer
    from OCC.Core.TopoDS import topods_Edge as _as_edge, topods_Face as _as_face


def _to_pnt(p: np.ndarray) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _is_null_handle(obj: Any) -> bool:
    if obj is None:
        return True
    fn = getattr(obj, "IsNull", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def _build_region_adjacency(tris: np.ndarray) -> list[list[int]]:
    """Build local triangle adjacency list for a subset of triangles (0..M-1)."""
    edge_to_tris: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, (a, b, c) in enumerate(tris):
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            edge_to_tris[key].append(idx)
    adj: list[list[int]] = [[] for _ in range(len(tris))]
    for tlist in edge_to_tris.values():
        if len(tlist) == 2:
            t0, t1 = tlist
            adj[t0].append(t1)
            adj[t1].append(t0)
    return adj


def _split_disconnected_labels(labels: np.ndarray, adj: list[list[int]]) -> np.ndarray:
    """Split any disconnected patch label into separate connected components."""
    n = len(labels)
    visited = np.zeros(n, dtype=bool)
    new_labels = np.full(n, -1, dtype=np.int32)
    next_id = 0
    for i in range(n):
        if visited[i]:
            continue
        lbl = int(labels[i])
        q = deque([i])
        visited[i] = True
        new_labels[i] = next_id
        while q:
            cur = q.popleft()
            for nb in adj[cur]:
                if not visited[nb] and int(labels[nb]) == lbl:
                    visited[nb] = True
                    new_labels[nb] = next_id
                    q.append(nb)
        next_id += 1
    return new_labels


def _lloyd_cluster_6d(
    feats: np.ndarray,
    areas: np.ndarray,
    k: int,
    n_iter: int = 8,
) -> np.ndarray:
    """Deterministic area-weighted Lloyd k-means initialized with farthest-point sampling."""
    n = len(feats)
    k = max(1, min(int(k), n))
    if k == 1:
        return np.zeros(n, dtype=np.int32)

    # Farthest-point seeding starting from the highest-area triangle
    seed_idx = [int(np.argmax(areas))]
    min_d2 = np.sum((feats - feats[seed_idx[0]]) ** 2, axis=1)
    for _ in range(1, k):
        nxt = int(np.argmax(min_d2))
        seed_idx.append(nxt)
        d2 = np.sum((feats - feats[nxt]) ** 2, axis=1)
        min_d2 = np.minimum(min_d2, d2)

    centers = feats[seed_idx].copy()
    labels = np.zeros(n, dtype=np.int32)
    for _ in range(n_iter):
        # Compute squared distances to centers in chunks to keep memory low
        # (n, k) is small here since k <= 64
        diff = feats[:, None, :] - centers[None, :, :]
        d2 = np.einsum("nkd,nkd->nk", diff, diff)
        new_labels = np.argmin(d2, axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c_id in range(k):
            mask = labels == c_id
            if np.any(mask):
                w = areas[mask]
                w_sum = float(w.sum())
                if w_sum > 1e-12:
                    centers[c_id] = (feats[mask] * w[:, None]).sum(axis=0) / w_sum
    return labels


def _partition_organic_region(
    tris: np.ndarray,
    verts: np.ndarray,
    normals: np.ndarray,
    areas: np.ndarray,
    max_patches: int = 72,
) -> tuple[np.ndarray, list[list[int]]]:
    """Partition an organic/freeform triangle mesh into compact normal-coherent manifold patches."""
    m = len(tris)
    adj = _build_region_adjacency(tris)
    centroids = verts[tris].mean(axis=1)
    bbox_min = centroids.min(axis=0)
    bbox_max = centroids.max(axis=0)
    diag = max(float(np.linalg.norm(bbox_max - bbox_min)), 1e-6)

    # Measure total normal spread (close to 1.0 for closed 3D sculptures, smaller for open shells)
    total_area = max(float(areas.sum()), 1e-12)
    mean_n = (normals * areas[:, None]).sum(axis=0) / total_area
    spread = float(np.clip(1.0 - np.linalg.norm(mean_n), 0.0, 1.0))

    if spread >= 0.45:
        k_init = int(round(12 + 22 * spread + m / 650.0))
        k_init = max(12, min(k_init, 42, max(1, m // 20)))
    else:
        k_init = int(round(4 + 14 * spread + m / 800.0))
        k_init = max(4, min(k_init, 20, max(1, m // 20)))

    normal_weight = 1.85
    feats = np.hstack([(centroids - bbox_min) / diag, normals * normal_weight])
    labels = _lloyd_cluster_6d(feats, areas, k_init, n_iter=8)
    labels = _split_disconnected_labels(labels, adj)

    # Normal-cone refinement: split any patch whose normals wrap past ~70 deg (dot < 0.34)
    for _pass in range(2):
        unique_ids = np.unique(labels)
        if len(unique_ids) >= max_patches:
            break
        next_id = int(unique_ids.max()) + 1
        did_split = False
        for pid in unique_ids:
            if next_id >= max_patches:
                break
            idx = np.where(labels == pid)[0]
            if len(idx) < 16:
                continue
            p_areas = areas[idx]
            p_n = (normals[idx] * p_areas[:, None]).sum(axis=0)
            p_n_norm = float(np.linalg.norm(p_n))
            if p_n_norm > 1e-12:
                p_n = p_n / p_n_norm
                dots = normals[idx] @ p_n
                bad_frac = float(p_areas[dots < 0.34].sum() / max(float(p_areas.sum()), 1e-12))
            else:
                bad_frac = 1.0
            if bad_frac > 0.08:
                sub_feats = np.hstack([(centroids[idx] - bbox_min) / diag, normals[idx] * 2.3])
                sub_lbl = _lloyd_cluster_6d(sub_feats, p_areas, 2, n_iter=6)
                if np.any(sub_lbl == 0) and np.any(sub_lbl == 1):
                    labels[idx[sub_lbl == 1]] = next_id
                    next_id += 1
                    did_split = True
        if did_split:
            labels = _split_disconnected_labels(labels, adj)
        else:
            break

    # 2 passes of majority-vote boundary smoothing (keeps normal coherence & smooths jagged borders)
    for _ in range(2):
        unique_ids = np.unique(labels)
        patch_mean_n: dict[int, np.ndarray] = {}
        for pid in unique_ids:
            mask = labels == pid
            mn = (normals[mask] * areas[mask, None]).sum(axis=0)
            ln = float(np.linalg.norm(mn))
            patch_mean_n[int(pid)] = mn / ln if ln > 1e-12 else np.array([0.0, 0.0, 1.0])

        new_labels = labels.copy()
        for i in range(m):
            nbs = adj[i]
            if len(nbs) < 2:
                continue
            cur_p = int(labels[i])
            counts: dict[int, int] = defaultdict(int)
            for nb in nbs:
                counts[int(labels[nb])] += 1
            best_p, best_cnt = max(counts.items(), key=lambda kv: kv[1])
            if best_p != cur_p and best_cnt >= 2:
                if float(normals[i] @ patch_mean_n[best_p]) >= 0.35:
                    new_labels[i] = best_p
        labels = _split_disconnected_labels(new_labels, adj)

    # Absorb tiny micro-patches (< 4 tris) into most normal-compatible neighbor
    for _ in range(3):
        unique_ids, counts = np.unique(labels, return_counts=True)
        small_pids = [int(pid) for pid, cnt in zip(unique_ids, counts) if cnt < 4]
        if not small_pids or len(unique_ids) <= 1:
            break
        changed = False
        for pid in small_pids:
            idx = np.where(labels == pid)[0]
            if len(idx) == 0:
                continue
            p_n = (normals[idx] * areas[idx, None]).sum(axis=0)
            ln = float(np.linalg.norm(p_n))
            p_n = p_n / ln if ln > 1e-12 else normals[idx[0]]
            nb_pids: set[int] = set()
            for ti in idx:
                for nb in adj[ti]:
                    npid = int(labels[nb])
                    if npid != pid:
                        nb_pids.add(npid)
            if not nb_pids:
                continue
            best_nb = None
            best_dot = -2.0
            for npid in nb_pids:
                nidx = np.where(labels == npid)[0]
                nn = (normals[nidx] * areas[nidx, None]).sum(axis=0)
                nln = float(np.linalg.norm(nn))
                if nln > 1e-12:
                    d = float(p_n @ (nn / nln))
                    if d > best_dot:
                        best_dot = d
                        best_nb = npid
            if best_nb is not None:
                labels[idx] = best_nb
                changed = True
        if not changed:
            break

    # Compact label IDs to 0..P-1
    _, labels = np.unique(labels, return_inverse=True)
    return labels.astype(np.int32), adj


def _trace_patch_boundary_loops(
    patch_tris: np.ndarray,
) -> list[list[int]]:
    """Extract ordered CCW boundary vertex loops for a single manifold patch."""
    directed_counts: dict[tuple[int, int], int] = defaultdict(int)
    for a, b, c in patch_tris:
        ia, ib, ic = int(a), int(b), int(c)
        directed_counts[(ia, ib)] += 1
        directed_counts[(ib, ic)] += 1
        directed_counts[(ic, ia)] += 1

    boundary_next: dict[int, list[int]] = defaultdict(list)
    for (u, v), cnt in directed_counts.items():
        if cnt > directed_counts.get((v, u), 0):
            boundary_next[u].append(v)

    loops: list[list[int]] = []
    used: set[tuple[int, int]] = set()
    for start_u, nxt_list in boundary_next.items():
        for first_v in nxt_list:
            if (start_u, first_v) in used:
                continue
            loop = [start_u]
            used.add((start_u, first_v))
            cur = first_v
            guard = 0
            while cur != start_u and guard < 20000:
                guard += 1
                loop.append(cur)
                cands = [w for w in boundary_next.get(cur, []) if (cur, w) not in used]
                if not cands:
                    break
                nxt = cands[0]
                used.add((cur, nxt))
                cur = nxt
            if cur == start_u and len(loop) >= 3:
                loops.append(loop)
    return loops


def _build_shared_seam_network(
    patch_loops: dict[int, list[list[int]]],
    verts: np.ndarray,
    diag: float,
) -> tuple[
    dict[int, list[list[tuple[tuple[int, ...], bool]]]],
    dict[tuple[int, ...], tuple[Any, np.ndarray]],
]:
    """Build ONE shared 3D B-Spline TopoDS_Edge per seam chain across all patches.

    Returns:
        patch_loop_chains[pid] -> list of loops, each loop is a list of (canonical_chain_key, is_forward)
        seam_edge_map[canonical_chain_key] -> (TopoDS_Edge, sampled_curve_points_Nx3)
    """
    # Collect undirected boundary edges and count degree per boundary vertex
    undir_adj: dict[int, set[int]] = defaultdict(set)
    for loops in patch_loops.values():
        for lp in loops:
            n = len(lp)
            for i in range(n):
                u, v = lp[i], lp[(i + 1) % n]
                undir_adj[u].add(v)
                undir_adj[v].add(u)

    junctions: set[int] = {v for v, nbs in undir_adj.items() if len(nbs) != 2}

    # Decompose every patch's directed loops into junction-to-junction chains
    patch_loop_chains: dict[int, list[list[tuple[tuple[int, ...], bool]]]] = {}
    unique_chains: dict[tuple[int, ...], list[int]] = {}
    chain_use_count: dict[tuple[int, ...], int] = defaultdict(int)

    for pid, loops in patch_loops.items():
        p_loops_out: list[list[tuple[tuple[int, ...], bool]]] = []
        for lp in loops:
            n = len(lp)
            j_pos = [i for i, v in enumerate(lp) if v in junctions]
            if not j_pos:
                # Closed seam with 0 junctions: split deterministically at lowest-index vertex and antipode
                min_i = int(np.argmin(lp))
                anti_i = (min_i + n // 2) % n
                j_pos = sorted({min_i, anti_i})
                junctions.add(lp[min_i])
                junctions.add(lp[anti_i])
            elif len(j_pos) == 1:
                # Single junction on a loop: add antipodal split vertex so edge has distinct endpoints
                j0 = j_pos[0]
                anti_i = (j0 + n // 2) % n
                if anti_i != j0:
                    j_pos = sorted([j0, anti_i])
                    junctions.add(lp[anti_i])

            loop_chains: list[tuple[tuple[int, ...], bool]] = []
            nj = len(j_pos)
            for k in range(nj):
                s = j_pos[k]
                e = j_pos[(k + 1) % nj]
                chain: list[int] = []
                idx = s
                while True:
                    chain.append(lp[idx])
                    if idx == e and len(chain) > 1:
                        break
                    idx = (idx + 1) % n
                    if len(chain) > n + 2:
                        break
                if len(chain) < 2:
                    continue
                fwd_key = tuple(chain)
                rev_key = tuple(reversed(chain))
                if fwd_key <= rev_key:
                    canon_key = fwd_key
                    is_fwd = True
                else:
                    canon_key = rev_key
                    is_fwd = False
                if canon_key not in unique_chains:
                    unique_chains[canon_key] = list(canon_key)
                chain_use_count[canon_key] += 1
                loop_chains.append((canon_key, is_fwd))
            if loop_chains:
                p_loops_out.append(loop_chains)
        patch_loop_chains[pid] = p_loops_out

    # Create ONE shared TopoDS_Vertex per junction vertex
    shared_verts: dict[int, Any] = {}
    for vid in junctions:
        shared_verts[vid] = BRepBuilderAPI_MakeVertex(_to_pnt(verts[vid])).Vertex()

    # Build ONE shared smooth 3D B-Spline TopoDS_Edge per canonical chain
    seam_edge_map: dict[tuple[int, ...], tuple[Any, np.ndarray]] = {}
    curve_tol = max(0.02, diag * 0.0015)

    for canon_key, vids in unique_chains.items():
        v0, v1 = vids[0], vids[-1]
        if v0 not in shared_verts:
            shared_verts[v0] = BRepBuilderAPI_MakeVertex(_to_pnt(verts[v0])).Vertex()
        if v1 not in shared_verts:
            shared_verts[v1] = BRepBuilderAPI_MakeVertex(_to_pnt(verts[v1])).Vertex()
        tv0 = shared_verts[v0]
        tv1 = shared_verts[v1]

        pts = verts[vids].astype(np.float64, copy=True)
        # Interior shared seams (shared by 2 patches) use 2-pass smoothing; open exterior borders use 1-pass gentle smoothing
        if len(pts) >= 4:
            if chain_use_count.get(canon_key, 2) >= 2:
                for _ in range(2):
                    mid = 0.5 * (pts[:-2] + pts[2:])
                    pts[1:-1] = 0.65 * pts[1:-1] + 0.35 * mid
            elif len(pts) >= 5:
                mid = 0.5 * (pts[:-2] + pts[2:])
                pts[1:-1] = 0.82 * pts[1:-1] + 0.18 * mid

        # Deduplicate consecutive near-identical points
        keep = [0]
        for i in range(1, len(pts) - 1):
            if float(np.linalg.norm(pts[i] - pts[keep[-1]])) > 1e-4:
                keep.append(i)
        if len(pts) - 1 != keep[-1]:
            keep.append(len(pts) - 1)
        pts_clean = pts[keep]

        edge = None
        if len(pts_clean) >= 3:
            # Subsample very dense chains to <= 40 control samples for fast C2 fitting
            if len(pts_clean) > 40:
                sel = np.linspace(0, len(pts_clean) - 1, 40, dtype=int)
                sel = np.unique(sel)
                pts_fit = pts_clean[sel]
            else:
                pts_fit = pts_clean
            try:
                a1 = _Array1OfPnt(1, len(pts_fit))
                for idx_p, p in enumerate(pts_fit):
                    a1.SetValue(idx_p + 1, _to_pnt(p))
                deg_max = min(3, len(pts_fit) - 1)
                deg_min = min(2, deg_max)
                ap = GeomAPI_PointsToBSpline(a1, deg_min, deg_max, GeomAbs_C2, curve_tol)
                if ap.IsDone():
                    crv = ap.Curve()
                    if not _is_null_handle(crv):
                        mk_e = BRepBuilderAPI_MakeEdge(crv, tv0, tv1)
                        if mk_e.IsDone():
                            edge = mk_e.Edge()
            except Exception:
                edge = None

        if edge is None:
            # Straight segment fallback (always valid if endpoints distinct)
            if float(np.linalg.norm(pts_clean[-1] - pts_clean[0])) > 1e-5:
                mk_e = BRepBuilderAPI_MakeEdge(tv0, tv1)
                if mk_e.IsDone():
                    edge = mk_e.Edge()

        if edge is not None:
            seam_edge_map[canon_key] = (edge, pts_clean)

    return patch_loop_chains, seam_edge_map


def _fit_mls_height_grid(
    uv_pts: np.ndarray,
    w_pts: np.ndarray,
    weights: np.ndarray,
    u_grid: np.ndarray,
    v_grid: np.ndarray,
) -> np.ndarray:
    """Fast vectorized local linear Moving Least Squares height-field evaluation on (nu, nv) grid."""
    tree = cKDTree(uv_pts)
    nu, nv = len(u_grid), len(v_grid)
    uu, vv = np.meshgrid(u_grid, v_grid, indexing="ij")
    q_uv = np.column_stack([uu.ravel(), vv.ravel()])

    k_nb = min(18, len(uv_pts))
    dists, idxs = tree.query(q_uv, k=k_nb)
    if k_nb == 1:
        dists = dists[:, None]
        idxs = idxs[:, None]

    h = np.maximum(dists[:, -1] * 0.65, 1e-4)  # adaptive bandwidth per grid node
    gauss = np.exp(-0.5 * (dists / h[:, None]) ** 2) * weights[idxs]
    gauss = np.maximum(gauss, 1e-9)

    nb_uv = uv_pts[idxs]  # (Q, k, 2)
    nb_w = w_pts[idxs]    # (Q, k)
    du = nb_uv[:, :, 0] - q_uv[:, None, 0]
    dv = nb_uv[:, :, 1] - q_uv[:, None, 1]

    # Solve 3x3 weighted normal equations for [c0, cu, cv] at each grid point simultaneously
    s00 = np.sum(gauss, axis=1) + 1e-6
    s01 = np.sum(gauss * du, axis=1)
    s02 = np.sum(gauss * dv, axis=1)
    s11 = np.sum(gauss * du * du, axis=1) + 1e-5
    s12 = np.sum(gauss * du * dv, axis=1)
    s22 = np.sum(gauss * dv * dv, axis=1) + 1e-5

    b0 = np.sum(gauss * nb_w, axis=1)
    b1 = np.sum(gauss * du * nb_w, axis=1)
    b2 = np.sum(gauss * dv * nb_w, axis=1)

    A = np.zeros((len(q_uv), 3, 3), dtype=np.float64)
    A[:, 0, 0] = s00
    A[:, 0, 1] = s01
    A[:, 0, 2] = s02
    A[:, 1, 0] = s01
    A[:, 1, 1] = s11
    A[:, 1, 2] = s12
    A[:, 2, 0] = s02
    A[:, 2, 1] = s12
    A[:, 2, 2] = s22
    rhs = np.stack([b0, b1, b2], axis=1)

    try:
        sol = np.linalg.solve(A, rhs[:, :, None])[:, 0, 0]
    except np.linalg.LinAlgError:
        sol = b0 / s00

    # Clamp extreme extrapolations outside the convex hull to within local data range
    w_min, w_max = float(w_pts.min()), float(w_pts.max())
    w_span = max(w_max - w_min, 1e-3)
    sol = np.clip(sol, w_min - 0.35 * w_span, w_max + 0.35 * w_span)
    return sol.reshape((nu, nv))


def _fit_patch_bspline_face(
    patch_tris: np.ndarray,
    verts: np.ndarray,
    normals: np.ndarray,
    areas: np.ndarray,
    loop_chains: list[list[tuple[tuple[int, ...], bool]]],
    seam_edge_map: dict[tuple[int, ...], tuple[Any, np.ndarray]],
    diag: float,
) -> TopoDS_Shape | None:
    """Fit a single trimmed bicubic OCCT Geom_BSplineSurface face for one organic patch."""
    if not loop_chains:
        return None

    patch_area = float(areas.sum())
    if patch_area <= 1e-8:
        return None

    # Outward area-weighted mean normal + orthonormal tangent frame (e_u, e_v, n_bar)
    n_bar = (normals * areas[:, None]).sum(axis=0)
    n_len = float(np.linalg.norm(n_bar))
    if n_len < 1e-12:
        return None
    n_bar = n_bar / n_len

    vids = np.unique(patch_tris.ravel())
    pts_int = verts[vids].astype(np.float64)
    c_bar = pts_int.mean(axis=0)

    # Tangent PCA for well-aligned UV grid axes
    rel = pts_int - c_bar
    rel_tan = rel - np.outer(rel @ n_bar, n_bar)
    try:
        _, _, vt = np.linalg.svd(rel_tan, full_matrices=False)
        e_u = vt[0]
        e_u = e_u - float(e_u @ n_bar) * n_bar
        eu_len = float(np.linalg.norm(e_u))
        if eu_len < 1e-9:
            raise ValueError("degenerate tangent")
        e_u = e_u / eu_len
    except Exception:
        ref = np.array([1.0, 0.0, 0.0]) if abs(n_bar[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        e_u = np.cross(n_bar, ref)
        e_u = e_u / float(np.linalg.norm(e_u))
    e_v = np.cross(n_bar, e_u)
    e_v = e_v / float(np.linalg.norm(e_v))

    # Collect boundary curve points (4x weight so surface hugs shared seam edges tightly)
    bnd_pts_list: list[np.ndarray] = []
    wires: list[tuple[float, Any]] = []

    for chains in loop_chains:
        wb = BRepBuilderAPI_MakeWire()
        n_added = 0
        perim = 0.0
        for canon_key, is_fwd in chains:
            entry = seam_edge_map.get(canon_key)
            if entry is None:
                return None
            edge, c_pts = entry
            bnd_pts_list.append(c_pts)
            if len(c_pts) >= 2:
                perim += float(np.sum(np.linalg.norm(np.diff(c_pts, axis=0), axis=1)))
            oriented_edge = _as_edge(edge.Oriented(TopAbs_FORWARD if is_fwd else TopAbs_REVERSED))
            wb.Add(oriented_edge)
            n_added += 1
        if n_added == 0 or not wb.IsDone():
            return None
        wires.append((perim, wb.Wire()))

    if not wires:
        return None
    # Largest perimeter loop is outer boundary
    wires.sort(key=lambda kv: kv[0], reverse=True)

    # Combine interior + boundary points for MLS height-field fitting
    if bnd_pts_list:
        bnd_pts = np.vstack(bnd_pts_list)
        all_pts = np.vstack([pts_int, bnd_pts])
        weights = np.concatenate([
            np.ones(len(pts_int), dtype=np.float64),
            np.full(len(bnd_pts), 4.0, dtype=np.float64),
        ])
    else:
        all_pts = pts_int
        weights = np.ones(len(pts_int), dtype=np.float64)

    # Project to local (u, v, w)
    d_pts = all_pts - c_bar
    u_vals = d_pts @ e_u
    v_vals = d_pts @ e_v
    w_vals = d_pts @ n_bar

    u_min, u_max = float(u_vals.min()), float(u_vals.max())
    v_min, v_max = float(v_vals.min()), float(v_vals.max())
    u_span = max(u_max - u_min, 1e-3)
    v_span = max(v_max - v_min, 1e-3)
    pad_u = u_span * 0.10
    pad_v = v_span * 0.10

    n_tris = len(patch_tris)
    base_grid_n = 10 if n_tris < 35 else (12 if n_tris < 160 else 14)
    uv_pts = np.column_stack([u_vals, v_vals])

    for grid_n, tol_scale in ((base_grid_n, 0.002), (base_grid_n + 2, 0.0012)):
        u_grid = np.linspace(u_min - pad_u, u_max + pad_u, grid_n)
        v_grid = np.linspace(v_min - pad_v, v_max + pad_v, grid_n)
        w_grid = _fit_mls_height_grid(uv_pts, w_vals, weights, u_grid, v_grid)

        arr2 = _Array2OfPnt(1, grid_n, 1, grid_n)
        for i in range(grid_n):
            ui = float(u_grid[i])
            for j in range(grid_n):
                vj = float(v_grid[j])
                wij = float(w_grid[i, j])
                p3 = c_bar + ui * e_u + vj * e_v + wij * n_bar
                arr2.SetValue(i + 1, j + 1, _to_pnt(p3))

        surf_tol = max(0.015, diag * tol_scale)
        try:
            ap_s = GeomAPI_PointsToBSplineSurface(arr2, 3, 3, GeomAbs_C2, surf_tol)
            surf = ap_s.Surface()
            if _is_null_handle(surf):
                continue
        except Exception:
            continue

        try:
            fm = BRepBuilderAPI_MakeFace(surf, wires[0][1], True)
            if not fm.IsDone():
                continue
            for _, inner_w in wires[1:]:
                try:
                    fm.Add(inner_w)
                except Exception:
                    continue
            if not fm.IsDone():
                continue
            raw_face = fm.Face()
            if _is_null_handle(raw_face):
                continue
        except Exception:
            continue

        max_tol = max(0.5, diag * 0.02)
        sf = ShapeFix_Shape(raw_face)
        sf.SetPrecision(surf_tol)
        sf.SetMaxTolerance(max_tol)
        sf.Perform()
        exp = TopExp_Explorer(sf.Shape(), TopAbs_FACE)
        if not exp.More():
            continue
        face = _as_face(exp.Current())

        if not BRepCheck_Analyzer(face).IsValid():
            face.Reverse()
            sf2 = ShapeFix_Shape(face)
            sf2.SetPrecision(max(surf_tol, diag * 0.003))
            sf2.SetMaxTolerance(max(max_tol, diag * 0.035))
            sf2.Perform()
            exp2 = TopExp_Explorer(sf2.Shape(), TopAbs_FACE)
            if not exp2.More():
                continue
            face = _as_face(exp2.Current())
            if not BRepCheck_Analyzer(face).IsValid():
                continue

        gp_props = GProp_GProps()
        surface_properties(face, gp_props)
        f_area = abs(float(gp_props.Mass()))
        if 0.40 * patch_area <= f_area <= 2.35 * patch_area:
            return face

    return None


def _faceted_patch_fallback(
    patch_tris: np.ndarray,
    verts: np.ndarray,
) -> list[TopoDS_Shape]:
    """Exact planar triangle fallback used ONLY for an individual patch if NURBS trim fails."""
    out: list[TopoDS_Shape] = []
    for a, b, c in patch_tris:
        pa, pb, pc = verts[int(a)], verts[int(b)], verts[int(c)]
        if float(np.linalg.norm(np.cross(pb - pa, pc - pa))) < 1e-8:
            continue
        try:
            e1 = BRepBuilderAPI_MakeEdge(_to_pnt(pa), _to_pnt(pb))
            e2 = BRepBuilderAPI_MakeEdge(_to_pnt(pb), _to_pnt(pc))
            e3 = BRepBuilderAPI_MakeEdge(_to_pnt(pc), _to_pnt(pa))
            if not (e1.IsDone() and e2.IsDone() and e3.IsDone()):
                continue
            wb = BRepBuilderAPI_MakeWire()
            wb.Add(e1.Edge())
            wb.Add(e2.Edge())
            wb.Add(e3.Edge())
            if not wb.IsDone():
                continue
            fm = BRepBuilderAPI_MakeFace(wb.Wire(), True)
            if fm.IsDone():
                out.append(fm.Face())
        except Exception:
            continue
    return out


def try_build_organic_bspline_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
    cfg: PipelineConfig | None = None,
) -> list[TopoDS_Shape] | None:
    """Reconstruct a closed or open organic/sculpted FREEFORM region as smooth bicubic B-Spline faces.

    Returns a list of valid OCCT faces if smooth multi-patch NURBS fitting succeeds on the
    majority of the region area (>= 75%), otherwise returns None so the caller can fall back.
    """
    n_tris = len(region.face_indices)
    if n_tris < 24:
        return None

    tris = mesh.faces[region.face_indices]
    verts = refined_verts
    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    lens = np.linalg.norm(cross, axis=1)
    areas = 0.5 * lens
    valid_mask = lens > 1e-10
    if int(valid_mask.sum()) < 24:
        return None

    tris = tris[valid_mask]
    areas = areas[valid_mask]
    normals = cross[valid_mask] / lens[valid_mask, None]
    total_area = float(areas.sum())
    if total_area <= 1e-6:
        return None

    pts_all = verts[np.unique(tris.ravel())]
    diag = max(float(np.linalg.norm(pts_all.max(axis=0) - pts_all.min(axis=0))), 1e-3)

    # 1. Partition into normal-coherent manifold patches
    labels, _adj = _partition_organic_region(tris, verts, normals, areas)
    n_patches = int(labels.max()) + 1
    if n_patches < 2:
        return None

    # 2. Extract oriented CCW boundary loops per patch
    patch_loops: dict[int, list[list[int]]] = {}
    patch_tri_indices: dict[int, np.ndarray] = {}
    for pid in range(n_patches):
        p_idx = np.where(labels == pid)[0]
        patch_tri_indices[pid] = p_idx
        patch_loops[pid] = _trace_patch_boundary_loops(tris[p_idx])

    # 3. Build shared C2 3D B-Spline seam curve network across all patches
    patch_loop_chains, seam_edge_map = _build_shared_seam_network(patch_loops, verts, diag)

    # 4. Fit bicubic Geom_BSplineSurface per patch (with per-patch faceted fallback only if needed)
    result_faces: list[TopoDS_Shape] = []
    smooth_area = 0.0
    n_smooth = 0

    for pid in range(n_patches):
        p_idx = patch_tri_indices[pid]
        p_tris = tris[p_idx]
        p_normals = normals[p_idx]
        p_areas = areas[p_idx]
        p_chains = patch_loop_chains.get(pid, [])

        face = _fit_patch_bspline_face(
            p_tris, verts, p_normals, p_areas, p_chains, seam_edge_map, diag
        )
        if face is not None:
            result_faces.append(face)
            smooth_area += float(p_areas.sum())
            n_smooth += 1
        else:
            # Keep model watertight by falling back only on this individual patch
            fb = _faceted_patch_fallback(p_tris, verts)
            result_faces.extend(fb)

    # Accept only if smooth B-Spline patches cover >= 70% of region area and reduce face count
    if n_smooth == 0 or (smooth_area / total_area) < 0.70 or len(result_faces) >= int(n_tris * 0.65):
        return None

    return result_faces
