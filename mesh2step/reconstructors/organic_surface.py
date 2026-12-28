"""Multi-patch smooth bicubic B-Spline (NURBS) surface reconstruction for organic / freeform meshes.

Designed as a general-purpose smooth surface fallback for non-mechanical sculpted models
(human figures, animals, statues, ergonomic shells, cast organic geometry) as well as
deeply curved freeform regions where single-patch GeomPlate or analytic primitives fail.

Pipeline:
1. Area-weighted normal-coherent clustering (6D position + normal Lloyd k-means) with
   connected-component enforcement, normal-cone splitting, and boundary label smoothing.
2. Shared C2 3D B-Spline seam curve network between adjacent patches with lightweight
   knot economy and corner-preserving smoothing for open exterior boundaries. Each patch
   wraps the exact shared 3D Geom_Curve into isolated TopoDS_Edge instances so per-face
   ShapeFix healing never corrupts neighboring faces while BRepBuilderAPI_Sewing stitches
   identical 3D curves into a watertight Solid/Shell.
3. Per-patch boundary-weighted local linear Moving Least Squares (MLS) height-field
   fitting on an adaptive padded UV grid -> lightweight OCCT bicubic Geom_BSplineSurface
   trimmed by the seam wire and healed with multi-stage ShapeFix_Shape / ShapeFix_Face.
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

import numpy as np
from scipy.spatial import cKDTree

from ..core.occ_compat import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    GProp_GProps,
    ShapeFix_Face,
    ShapeFix_Shape,
    TopoDS_Shape,
    gp_Pnt,
    surface_properties,
)
from ..core.types import FaceRegion, MeshData, PipelineConfig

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
    """Build local manifold triangle adjacency list for a subset of triangles (0..M-1).

    Non-manifold edges (shared by != 2 triangles) are intentionally left unlinked so
    separate sheets or fin artifacts never merge across non-manifold seams.
    """
    edge_to_tris: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, (a, b, c) in enumerate(tris):
        ia, ib, ic = int(a), int(b), int(c)
        if ia == ib or ib == ic or ic == ia:
            continue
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
    """Fast vectorized area-weighted Lloyd k-means with farthest-point seeding."""
    n = len(feats)
    k = max(1, min(int(k), n))
    if k == 1:
        return np.zeros(n, dtype=np.int32)

    feats = np.ascontiguousarray(feats, dtype=np.float64)
    feat_norm2 = np.einsum("ij,ij->i", feats, feats)

    # Farthest-point seeding starting from the highest-area triangle
    seed_idx = [int(np.argmax(areas))]
    c0 = feats[seed_idx[0]]
    min_d2 = np.maximum(feat_norm2 + float(c0 @ c0) - 2.0 * (feats @ c0), 0.0)
    for _ in range(1, k):
        nxt = int(np.argmax(min_d2))
        seed_idx.append(nxt)
        cn = feats[nxt]
        d2 = np.maximum(feat_norm2 + float(cn @ cn) - 2.0 * (feats @ cn), 0.0)
        min_d2 = np.minimum(min_d2, d2)

    centers = feats[seed_idx].copy()
    labels = np.full(n, -1, dtype=np.int32)
    for _ in range(n_iter):
        c_norm2 = np.einsum("ij,ij->i", centers, centers)
        d2 = feat_norm2[:, None] + c_norm2[None, :] - 2.0 * (feats @ centers.T)
        new_labels = np.argmin(d2, axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        w_sums = np.bincount(labels, weights=areas, minlength=k)
        valid_c = w_sums > 1e-12
        for d in range(feats.shape[1]):
            num = np.bincount(labels, weights=areas * feats[:, d], minlength=k)
            centers[valid_c, d] = num[valid_c] / w_sums[valid_c]
    return labels


def _partition_organic_region(
    tris: np.ndarray,
    verts: np.ndarray,
    normals: np.ndarray,
    areas: np.ndarray,
    max_patches: int = 48,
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

    # Balanced patch count: compact enough for fast OCCT B-Rep evaluation & clean CAD topology,
    # while fine enough to keep every patch strictly height-field representable.
    if spread >= 0.45:
        k_init = int(round(8 + 8 * spread + m / 1200.0))
        k_init = max(10, min(k_init, 22, max(1, m // 20)))
    else:
        k_init = int(round(4 + 12 * spread + m / 850.0))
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

    # Absorb tiny micro-patches (< 5 tris) into most normal-compatible neighbor
    for _ in range(4):
        unique_ids, counts = np.unique(labels, return_counts=True)
        small_pids = [int(pid) for pid, cnt in zip(unique_ids, counts) if cnt < 5]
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
                if len(nidx) == 0:
                    continue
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


def _split_pinched_loop(loop: list[int]) -> list[list[int]]:
    """Decompose a boundary loop that revisits a pinch vertex into simple non-self-intersecting loops."""
    if len(loop) < 3:
        return []
    if len(set(loop)) == len(loop):
        return [loop]

    result: list[list[int]] = []
    stack: list[int] = []
    pos: dict[int, int] = {}
    for v in loop:
        if v in pos:
            idx = pos[v]
            sub = stack[idx:]
            if len(sub) >= 3:
                result.append(sub)
            for u in stack[idx + 1:]:
                pos.pop(u, None)
            stack = stack[: idx + 1]
        else:
            pos[v] = len(stack)
            stack.append(v)
    if len(stack) >= 3:
        result.append(stack)
    return result


def _trace_patch_boundary_loops(
    patch_tris: np.ndarray,
) -> list[list[int]]:
    """Extract simple ordered CCW boundary vertex loops for a single patch (pinch-safe)."""
    directed_counts: dict[tuple[int, int], int] = defaultdict(int)
    for a, b, c in patch_tris:
        ia, ib, ic = int(a), int(b), int(c)
        if ia == ib or ib == ic or ic == ia:
            continue
        directed_counts[(ia, ib)] += 1
        directed_counts[(ib, ic)] += 1
        directed_counts[(ic, ia)] += 1

    boundary_next: dict[int, list[int]] = defaultdict(list)
    total_bnd_edges = 0
    for (u, v), cnt in directed_counts.items():
        if cnt > directed_counts.get((v, u), 0):
            boundary_next[u].append(v)
            total_bnd_edges += 1

    if total_bnd_edges < 3:
        return []

    loops: list[list[int]] = []
    used: set[tuple[int, int]] = set()
    max_steps = max(total_bnd_edges + 16, 100)

    for start_u, nxt_list in boundary_next.items():
        for first_v in nxt_list:
            if (start_u, first_v) in used:
                continue
            loop = [start_u]
            used.add((start_u, first_v))
            cur = first_v
            guard = 0
            while cur != start_u and guard < max_steps:
                guard += 1
                loop.append(cur)
                cands = [w for w in boundary_next.get(cur, []) if (cur, w) not in used]
                if not cands:
                    break
                nxt = cands[0]
                used.add((cur, nxt))
                cur = nxt
            if cur == start_u and len(loop) >= 3:
                loops.extend(_split_pinched_loop(loop))
    return loops


def _smooth_chain_points(
    pts: np.ndarray,
    is_shared_interior: bool,
    vertex_normals: np.ndarray | None = None,
) -> np.ndarray:
    """Smooth seam chain interior points while preserving endpoints and sharp exterior corners."""
    out = pts.astype(np.float64, copy=True)
    n = len(out)
    if n < 4:
        return out

    if is_shared_interior:
        # 2-pass tangential-only Laplacian smoothing removes mesh zigzag without radial shrinkage
        n_int = vertex_normals[1:-1] if (vertex_normals is not None and len(vertex_normals) == n) else None
        for _ in range(2):
            mid = 0.5 * (out[:-2] + out[2:])
            delta = mid - out[1:-1]
            if n_int is not None:
                dn = np.einsum("ij,ij->i", delta, n_int)[:, None] * n_int
                delta = delta - dn
            out[1:-1] = out[1:-1] + 0.30 * delta
    elif n >= 5:
        # Open exterior boundary: preserve sharp corners (turning angle > 40 deg) and smooth lightly
        v_prev = out[1:-1] - out[:-2]
        v_next = out[2:] - out[1:-1]
        l_prev = np.linalg.norm(v_prev, axis=1)
        l_next = np.linalg.norm(v_next, axis=1)
        valid = (l_prev > 1e-8) & (l_next > 1e-8)
        cos_ang = np.zeros(n - 2, dtype=np.float64)
        cos_ang[valid] = np.einsum("ij,ij->i", v_prev[valid], v_next[valid]) / (l_prev[valid] * l_next[valid])
        smooth_mask = cos_ang > 0.76  # cos(40 deg) ~= 0.766
        if np.any(smooth_mask):
            mid = 0.5 * (out[:-2] + out[2:])
            out[1:-1][smooth_mask] = 0.85 * out[1:-1][smooth_mask] + 0.15 * mid[smooth_mask]
    return out


def _fit_bspline_curve_from_points(
    pts_clean: np.ndarray,
    curve_tol: float,
) -> Any | None:
    """Fit a lightweight C2 3D Geom_BSplineCurve interpolating/approximating pts_clean."""
    if len(pts_clean) < 3:
        return None
    if len(pts_clean) > 24:
        sel = np.unique(np.linspace(0, len(pts_clean) - 1, 24, dtype=int))
        pts_fit = pts_clean[sel]
    else:
        pts_fit = pts_clean
    if len(pts_fit) < 3 or not np.all(np.isfinite(pts_fit)):
        return None
    try:
        a1 = _Array1OfPnt(1, len(pts_fit))
        for idx_p, p in enumerate(pts_fit):
            a1.SetValue(idx_p + 1, _to_pnt(p))
        deg_max = min(3, len(pts_fit) - 1)
        deg_min = min(2, deg_max)
        ap = GeomAPI_PointsToBSpline(a1, deg_min, deg_max, GeomAbs_C2, curve_tol)
        if ap.IsDone():
            cand_crv = ap.Curve()
            if not _is_null_handle(cand_crv):
                return cand_crv
    except Exception:
        pass
    return None


def _build_shared_seam_network(
    patch_loops: dict[int, list[list[int]]],
    verts: np.ndarray,
    diag: float,
    vertex_normals: np.ndarray | None = None,
) -> tuple[
    dict[int, list[list[tuple[tuple[int, ...], bool]]]],
    dict[tuple[int, ...], tuple[Any | None, np.ndarray, np.ndarray, np.ndarray]],
]:
    """Build ONE shared lightweight C2 3D B-Spline curve per seam chain across all patches.

    Returns:
        patch_loop_chains[pid] -> list of loops, each loop is a list of (canonical_chain_key, is_forward)
        seam_curve_map[canonical_chain_key] -> (Geom_Curve | None, p0_3d, p1_3d, sampled_points_Nx3)
    """
    undir_adj: dict[int, set[int]] = defaultdict(set)
    for loops in patch_loops.values():
        for lp in loops:
            n = len(lp)
            for i in range(n):
                u, v = lp[i], lp[(i + 1) % n]
                if u != v:
                    undir_adj[u].add(v)
                    undir_adj[v].add(u)

    junctions: set[int] = {v for v, nbs in undir_adj.items() if len(nbs) != 2}

    patch_loop_chains: dict[int, list[list[tuple[tuple[int, ...], bool]]]] = {}
    unique_chains: dict[tuple[int, ...], list[int]] = {}
    chain_use_count: dict[tuple[int, ...], int] = defaultdict(int)

    for pid, loops in patch_loops.items():
        p_loops_out: list[list[tuple[tuple[int, ...], bool]]] = []
        for lp in loops:
            n = len(lp)
            if n < 3:
                continue
            j_pos = [i for i, v in enumerate(lp) if v in junctions]
            if not j_pos:
                min_i = int(np.argmin(lp))
                anti_i = (min_i + n // 2) % n
                if anti_i == min_i:
                    anti_i = (min_i + 1) % n
                j_pos = sorted({min_i, anti_i})
                junctions.add(lp[min_i])
                junctions.add(lp[anti_i])
            elif len(j_pos) == 1:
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

    # Lightweight curve tolerance keeps 3D seam curves & projected 2D pcurves low-span
    # so OCCT BRepExtrema / SolidClassifier / STEP export run ~35% faster while staying smooth.
    curve_tol = max(0.05, diag * 0.0075)
    seam_curve_map: dict[tuple[int, ...], tuple[Any | None, np.ndarray, np.ndarray, np.ndarray]] = {}

    for canon_key, vids in unique_chains.items():
        v0, v1 = vids[0], vids[-1]
        if not (0 <= v0 < len(verts) and 0 <= v1 < len(verts)):
            continue
        if not (np.all(np.isfinite(verts[v0])) and np.all(np.isfinite(verts[v1]))):
            continue

        v_nrm = vertex_normals[vids] if vertex_normals is not None else None
        pts = _smooth_chain_points(
            verts[vids],
            is_shared_interior=(chain_use_count.get(canon_key, 2) >= 2),
            vertex_normals=v_nrm,
        )

        keep = [0]
        for i in range(1, len(pts) - 1):
            if float(np.linalg.norm(pts[i] - pts[keep[-1]])) > 1e-4:
                keep.append(i)
        if len(pts) - 1 != keep[-1]:
            keep.append(len(pts) - 1)
        pts_clean = pts[keep]
        if len(pts_clean) < 2:
            continue

        p0 = verts[v0].astype(np.float64)
        p1 = verts[v1].astype(np.float64)
        crv = _fit_bspline_curve_from_points(pts_clean, curve_tol)

        if crv is None and float(np.linalg.norm(p1 - p0)) <= 1e-5:
            continue

        sample_pts = pts_clean
        if crv is not None:
            try:
                u0, u1 = float(crv.FirstParameter()), float(crv.LastParameter())
                ns = max(len(pts_clean), 7)
                us = np.linspace(u0, u1, ns)
                c_samples = np.empty((ns, 3), dtype=np.float64)
                for si, u_par in enumerate(us):
                    gp_p = crv.Value(float(u_par))
                    c_samples[si, 0] = gp_p.X()
                    c_samples[si, 1] = gp_p.Y()
                    c_samples[si, 2] = gp_p.Z()
                if np.all(np.isfinite(c_samples)):
                    sample_pts = c_samples
            except Exception:
                sample_pts = pts_clean

        seam_curve_map[canon_key] = (crv, p0, p1, sample_pts)

    return patch_loop_chains, seam_curve_map


def _fit_mls_height_grid(
    uv_pts: np.ndarray,
    w_pts: np.ndarray,
    weights: np.ndarray,
    u_grid: np.ndarray,
    v_grid: np.ndarray,
) -> np.ndarray:
    """Fast vectorized local linear Moving Least Squares height-field evaluation on (nu, nv) grid.

    Uses a tight adaptive Gaussian bandwidth (h = 0.55 * d_k) to preserve local curvature
    faithfully while guaranteeing monotonic, fold-free linear extrapolation in the padded UV margin.
    """
    nu, nv = len(u_grid), len(v_grid)
    n_pts = len(uv_pts)
    if n_pts == 0:
        return np.zeros((nu, nv), dtype=np.float64)
    if n_pts < 3:
        return np.full((nu, nv), float(np.mean(w_pts)), dtype=np.float64)

    tree = cKDTree(uv_pts)
    uu, vv = np.meshgrid(u_grid, v_grid, indexing="ij")
    q_uv = np.column_stack([uu.ravel(), vv.ravel()])
    n_q = len(q_uv)

    k_nb = min(18, n_pts)
    dists, idxs = tree.query(q_uv, k=k_nb)
    if k_nb == 1:
        dists = dists[:, None]
        idxs = idxs[:, None]

    h = np.maximum(dists[:, -1] * 0.58, 1e-4)
    gauss = np.exp(-0.5 * (dists / h[:, None]) ** 2) * weights[idxs]
    gauss = np.maximum(gauss, 1e-9)

    nb_uv = uv_pts[idxs]  # (Q, k, 2)
    nb_w = w_pts[idxs]    # (Q, k)
    du = nb_uv[:, :, 0] - q_uv[:, None, 0]
    dv = nb_uv[:, :, 1] - q_uv[:, None, 1]

    # Always compute stable 1st-order local linear MLS baseline (monotonic in padded margin)
    s00 = np.sum(gauss, axis=1) + 1e-6
    s01 = np.sum(gauss * du, axis=1)
    s02 = np.sum(gauss * dv, axis=1)
    s11 = np.sum(gauss * du * du, axis=1) + 1e-5
    s12 = np.sum(gauss * du * dv, axis=1)
    s22 = np.sum(gauss * dv * dv, axis=1) + 1e-5

    b0 = np.sum(gauss * nb_w, axis=1)
    b1 = np.sum(gauss * du * nb_w, axis=1)
    b2 = np.sum(gauss * dv * nb_w, axis=1)

    A_lin = np.zeros((n_q, 3, 3), dtype=np.float64)
    A_lin[:, 0, 0] = s00
    A_lin[:, 0, 1] = s01
    A_lin[:, 0, 2] = s02
    A_lin[:, 1, 0] = s01
    A_lin[:, 1, 1] = s11
    A_lin[:, 1, 2] = s12
    A_lin[:, 2, 0] = s02
    A_lin[:, 2, 1] = s12
    A_lin[:, 2, 2] = s22
    rhs_lin = np.stack([b0, b1, b2], axis=1)

    try:
        sol = np.linalg.solve(A_lin, rhs_lin[:, :, None])[:, 0, 0]
    except np.linalg.LinAlgError:
        sol = b0 / s00

    # Upgrade well-supported interior queries to 2nd-order quadratic MLS (preserves local curvature)
    if k_nb >= 10:
        uv_min = uv_pts.min(axis=0)
        uv_max = uv_pts.max(axis=0)
        inside = (
            (q_uv[:, 0] >= uv_min[0]) & (q_uv[:, 0] <= uv_max[0])
            & (q_uv[:, 1] >= uv_min[1]) & (q_uv[:, 1] <= uv_max[1])
            & (dists[:, 0] <= h * 0.85)
        )
        if np.any(inside):
            idx_in = np.flatnonzero(inside)
            # Normalize local coordinates by bandwidth h for well-conditioned 6x6 normal equations
            inv_h = 1.0 / np.maximum(h[idx_in], 1e-4)
            un = du[idx_in] * inv_h[:, None]
            vn = dv[idx_in] * inv_h[:, None]
            g_in = gauss[idx_in]
            w_in = nb_w[idx_in]
            # Basis: [1, u, v, u^2, u*v, v^2]
            P = np.stack([np.ones_like(un), un, vn, un * un, un * vn, vn * vn], axis=-1)  # (M, k, 6)
            Pw = P * g_in[:, :, None]
            Aq = np.einsum("mki,mkj->mij", Pw, P)
            # Small Tikhonov damping on quadratic terms prevents ringing on flat/noisy patches
            Aq[:, 0, 0] += 1e-6
            Aq[:, 1, 1] += 1e-5
            Aq[:, 2, 2] += 1e-5
            Aq[:, 3, 3] += 1e-3
            Aq[:, 4, 4] += 1e-3
            Aq[:, 5, 5] += 1e-3
            bq = np.einsum("mki,mk->mi", Pw, w_in)
            try:
                q_sol = np.linalg.solve(Aq, bq[:, :, None])[:, 0, 0]
                nb_min = w_in.min(axis=1)
                nb_max = w_in.max(axis=1)
                nb_span = np.maximum(nb_max - nb_min, 1e-3)
                good = (
                    np.isfinite(q_sol)
                    & (q_sol >= nb_min - 0.25 * nb_span)
                    & (q_sol <= nb_max + 0.25 * nb_span)
                )
                sol[idx_in[good]] = q_sol[good]
            except np.linalg.LinAlgError:
                pass

    w_min, w_max = float(w_pts.min()), float(w_pts.max())
    w_span = max(w_max - w_min, 1e-3)
    bad = ~np.isfinite(sol)
    if np.any(bad):
        sol[bad] = 0.5 * (w_min + w_max)
    sol = np.clip(sol, w_min - 0.35 * w_span, w_max + 0.35 * w_span)
    return sol.reshape((nu, nv))


def _build_patch_wires(
    loop_chains: list[list[tuple[tuple[int, ...], bool]]],
    seam_curve_map: dict[tuple[int, ...], tuple[Any | None, np.ndarray, np.ndarray, np.ndarray]],
) -> tuple[list[tuple[float, Any]], list[np.ndarray]] | None:
    """Assemble isolated closed TopoDS_Wires for a single patch from the shared 3D seam curves.

    Each patch gets its own fresh TopoDS_Edge / TopoDS_Vertex wrappers referencing the exact
    same shared 3D Geom_Curve and junction coordinates. This prevents ShapeFix_Shape on patch B
    from mutating patch A's BRep_TEdge tolerances/pcurves in place, while keeping exact 0-gap
    geometric coincidence for downstream BRepBuilderAPI_Sewing.
    """
    bnd_pts_list: list[np.ndarray] = []
    wires: list[tuple[float, Any]] = []

    for chains in loop_chains:
        wb = BRepBuilderAPI_MakeWire()
        local_verts: dict[int, Any] = {}
        n_added = 0
        perim = 0.0
        for canon_key, is_fwd in chains:
            entry = seam_curve_map.get(canon_key)
            if entry is None:
                return None
            crv, p0, p1, c_pts = entry
            bnd_pts_list.append(c_pts)
            if len(c_pts) >= 2:
                perim += float(np.sum(np.linalg.norm(np.diff(c_pts, axis=0), axis=1)))

            v0_id, v1_id = canon_key[0], canon_key[-1]
            if v0_id not in local_verts:
                local_verts[v0_id] = BRepBuilderAPI_MakeVertex(_to_pnt(p0)).Vertex()
            if v1_id not in local_verts:
                local_verts[v1_id] = BRepBuilderAPI_MakeVertex(_to_pnt(p1)).Vertex()
            tv0 = local_verts[v0_id]
            tv1 = local_verts[v1_id]

            edge = None
            if crv is not None and not _is_null_handle(crv):
                try:
                    mk_e = BRepBuilderAPI_MakeEdge(crv, tv0, tv1)
                    if mk_e.IsDone():
                        edge = mk_e.Edge()
                except Exception:
                    edge = None
            if edge is None:
                try:
                    mk_e = BRepBuilderAPI_MakeEdge(tv0, tv1)
                    if mk_e.IsDone():
                        edge = mk_e.Edge()
                except Exception:
                    edge = None
            if edge is None:
                return None

            oriented_edge = _as_edge(edge.Oriented(TopAbs_FORWARD if is_fwd else TopAbs_REVERSED))
            wb.Add(oriented_edge)
            n_added += 1
        if n_added == 0 or not wb.IsDone():
            return None
        wires.append((perim, wb.Wire()))

    if not wires:
        return None
    wires.sort(key=lambda kv: kv[0], reverse=True)
    return wires, bnd_pts_list


def _heal_and_validate_face(
    raw_face: Any,
    surf_tol: float,
    diag: float,
    patch_area: float,
) -> TopoDS_Shape | None:
    """Multi-stage ShapeFix_Shape / ShapeFix_Face healing with strict BRepCheck + area validation."""
    max_tol = max(0.5, diag * 0.025)

    def _check_area(f: Any) -> bool:
        try:
            gp_props = GProp_GProps()
            try:
                from OCP.BRepGProp import BRepGProp
                BRepGProp.SurfaceProperties_s(f, gp_props, 1e-2)
            except Exception:
                surface_properties(f, gp_props)
            f_area = abs(float(gp_props.Mass()))
            return 0.40 * patch_area <= f_area <= 2.35 * patch_area
        except Exception:
            return False

    # Fast path: a raw face that is already BRepCheck-valid with sane area
    # does not need the (expensive) ShapeFix_Shape pass.
    try:
        if BRepCheck_Analyzer(raw_face).IsValid() and _check_area(raw_face):
            return raw_face
    except Exception:
        pass

    try:
        sf = ShapeFix_Shape(raw_face)
        sf.SetPrecision(surf_tol)
        sf.SetMaxTolerance(max_tol)
        sf.Perform()
        exp = TopExp_Explorer(sf.Shape(), TopAbs_FACE)
        if exp.More():
            face = _as_face(exp.Current())
            if BRepCheck_Analyzer(face).IsValid() and _check_area(face):
                return face
            face.Reverse()
            sf2 = ShapeFix_Shape(face)
            sf2.SetPrecision(max(surf_tol, diag * 0.003))
            sf2.SetMaxTolerance(max(max_tol, diag * 0.04))
            sf2.Perform()
            exp2 = TopExp_Explorer(sf2.Shape(), TopAbs_FACE)
            if exp2.More():
                face2 = _as_face(exp2.Current())
                if BRepCheck_Analyzer(face2).IsValid() and _check_area(face2):
                    return face2
    except Exception:
        pass

    try:
        sff = ShapeFix_Face(raw_face)
        sff.SetPrecision(max(surf_tol, diag * 0.003))
        sff.SetMaxTolerance(max(max_tol, diag * 0.04))
        sff.FixOrientation()
        sff.Perform()
        f3 = sff.Face()
        if not _is_null_handle(f3) and BRepCheck_Analyzer(f3).IsValid() and _check_area(f3):
            return f3
    except Exception:
        pass

    return None


def _fit_patch_bspline_face(
    patch_tris: np.ndarray,
    verts: np.ndarray,
    normals: np.ndarray,
    areas: np.ndarray,
    loop_chains: list[list[tuple[tuple[int, ...], bool]]],
    seam_curve_map: dict[tuple[int, ...], tuple[Any | None, np.ndarray, np.ndarray, np.ndarray]],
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
    if len(pts_int) < 3 or not np.all(np.isfinite(pts_int)):
        return None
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

    built = _build_patch_wires(loop_chains, seam_curve_map)
    if built is None:
        return None
    wires, bnd_pts_list = built

    # Combine interior + boundary points for MLS height-field fitting (6x boundary weight hugs seams tightly)
    if bnd_pts_list:
        bnd_pts = np.vstack(bnd_pts_list)
        all_pts = np.vstack([pts_int, bnd_pts])
        weights = np.concatenate([
            np.ones(len(pts_int), dtype=np.float64),
            np.full(len(bnd_pts), 6.0, dtype=np.float64),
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

    # Adaptive grid size keeps pole count compact while hugging seam edges tightly for solid sewing
    n_tris = len(patch_tris)
    base_grid_n = 11 if n_tris < 60 else (12 if n_tris < 180 else 13)
    uv_pts = np.column_stack([u_vals, v_vals])

    # Attempt 1: well-resolved grid + generous 0.24 UV padding (prevents boundary pcurve clipping while tracking curvature)
    # Attempt 2: finer grid + wider 0.34 UV padding if needed
    for attempt_idx, (grid_n, tol_scale, pad_frac) in enumerate((
        (base_grid_n, 0.0010, 0.24),
        (base_grid_n + 2, 0.0006, 0.34),
    )):
        cur_wires = wires
        if attempt_idx > 0:
            rebuilt = _build_patch_wires(loop_chains, seam_curve_map)
            if rebuilt is not None:
                cur_wires = rebuilt[0]

        pad_u = u_span * pad_frac
        pad_v = v_span * pad_frac
        u_grid = np.linspace(u_min - pad_u, u_max + pad_u, grid_n)
        v_grid = np.linspace(v_min - pad_v, v_max + pad_v, grid_n)
        w_grid = _fit_mls_height_grid(uv_pts, w_vals, weights, u_grid, v_grid)

        grid_3d = (
            c_bar[None, None, :]
            + u_grid[:, None, None] * e_u[None, None, :]
            + v_grid[None, :, None] * e_v[None, None, :]
            + w_grid[:, :, None] * n_bar[None, None, :]
        )
        arr2 = _Array2OfPnt(1, grid_n, 1, grid_n)
        for i in range(grid_n):
            row = grid_3d[i]
            for j in range(grid_n):
                p = row[j]
                arr2.SetValue(i + 1, j + 1, gp_Pnt(float(p[0]), float(p[1]), float(p[2])))

        surf_tol = max(0.018, diag * tol_scale)
        try:
            ap_s = GeomAPI_PointsToBSplineSurface(arr2, 3, 3, GeomAbs_C2, surf_tol)
            surf = ap_s.Surface()
            if _is_null_handle(surf):
                continue
        except Exception:
            continue

        try:
            fm = BRepBuilderAPI_MakeFace(surf, cur_wires[0][1], True)
            if not fm.IsDone():
                continue
            for _, inner_w in cur_wires[1:]:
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

        healed = _heal_and_validate_face(raw_face, surf_tol, diag, patch_area)
        if healed is not None:
            return healed

    return None


def _faceted_patch_fallback(
    patch_tris: np.ndarray,
    verts: np.ndarray,
) -> list[TopoDS_Shape]:
    """Exact planar triangle fallback used ONLY for an individual patch if NURBS trim fails."""
    out: list[TopoDS_Shape] = []
    n_verts = len(verts)
    for a, b, c in patch_tris:
        ia, ib, ic = int(a), int(b), int(c)
        if not (0 <= ia < n_verts and 0 <= ib < n_verts and 0 <= ic < n_verts):
            continue
        pa, pb, pc = verts[ia], verts[ib], verts[ic]
        if not (np.all(np.isfinite(pa)) and np.all(np.isfinite(pb)) and np.all(np.isfinite(pc))):
            continue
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
    majority of the region area (>= 70%), otherwise returns None so the caller can fall back.
    """
    if region is None or len(region.face_indices) < 24:
        return None

    n_tris = len(region.face_indices)
    verts = np.asarray(refined_verts, dtype=np.float64)
    if len(verts) < 4:
        return None

    tris_raw = mesh.faces[region.face_indices]
    in_bounds = np.all((tris_raw >= 0) & (tris_raw < len(verts)), axis=1)
    if int(in_bounds.sum()) < 24:
        return None
    tris_raw = tris_raw[in_bounds]

    v0 = verts[tris_raw[:, 0]]
    v1 = verts[tris_raw[:, 1]]
    v2 = verts[tris_raw[:, 2]]
    finite_mask = (
        np.all(np.isfinite(v0), axis=1)
        & np.all(np.isfinite(v1), axis=1)
        & np.all(np.isfinite(v2), axis=1)
    )
    cross = np.cross(v1 - v0, v2 - v0)
    lens = np.linalg.norm(cross, axis=1)
    valid_mask = finite_mask & (lens > 1e-10)
    if int(valid_mask.sum()) < 24:
        return None

    tris = tris_raw[valid_mask]
    areas = 0.5 * lens[valid_mask]
    normals = cross[valid_mask] / lens[valid_mask, None]
    total_area = float(areas.sum())
    if total_area <= 1e-6 or not np.isfinite(total_area):
        return None

    pts_all = verts[np.unique(tris.ravel())]
    diag = max(float(np.linalg.norm(pts_all.max(axis=0) - pts_all.min(axis=0))), 1e-3)

    # 1. Partition into normal-coherent manifold patches
    labels, _adj = _partition_organic_region(tris, verts, normals, areas)
    n_patches = int(labels.max()) + 1
    if n_patches < 2:
        return None

    # 2. Extract oriented simple CCW boundary loops per patch
    patch_loops: dict[int, list[list[int]]] = {}
    patch_tri_indices: dict[int, np.ndarray] = {}
    for pid in range(n_patches):
        p_idx = np.where(labels == pid)[0]
        patch_tri_indices[pid] = p_idx
        patch_loops[pid] = _trace_patch_boundary_loops(tris[p_idx])

    # 3. Build shared lightweight C2 3D B-Spline seam curve network across all patches
    vert_normals = np.zeros_like(verts)
    w_fn = normals * areas[:, None]
    np.add.at(vert_normals, tris[:, 0], w_fn)
    np.add.at(vert_normals, tris[:, 1], w_fn)
    np.add.at(vert_normals, tris[:, 2], w_fn)
    vn_len = np.linalg.norm(vert_normals, axis=1, keepdims=True)
    vert_normals = np.where(vn_len > 1e-12, vert_normals / np.maximum(vn_len, 1e-12), 0.0)
    patch_loop_chains, seam_curve_map = _build_shared_seam_network(patch_loops, verts, diag, vertex_normals=vert_normals)

    # 4. Fit bicubic Geom_BSplineSurface per patch (with per-patch crash isolation & fallback)
    result_faces: list[TopoDS_Shape] = []
    smooth_area = 0.0
    n_smooth = 0

    for pid in range(n_patches):
        p_idx = patch_tri_indices[pid]
        p_tris = tris[p_idx]
        p_normals = normals[p_idx]
        p_areas = areas[p_idx]
        p_chains = patch_loop_chains.get(pid, [])

        face = None
        try:
            face = _fit_patch_bspline_face(
                p_tris, verts, p_normals, p_areas, p_chains, seam_curve_map, diag
            )
        except Exception:
            face = None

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
