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
        # On a dense cast/scan region, disconnected labels can number
        # thousands even if initial k is small. Repeated full-label scans
        # in the tiny-patch loop are quadratic. Build indexed membership
        # once per pass, updating only the two touched groups after merges.
        members = None
        if m>=5000:
            order=np.argsort(labels,kind="stable")
            ends=np.r_[0,np.cumsum(counts)]
            members={int(pid):order[ends[j]:ends[j+1]] for j,pid in enumerate(unique_ids)}
        for pid in small_pids:
            idx = (members.get(pid,np.empty(0,dtype=np.int64)) if members is not None
                   else np.where(labels == pid)[0])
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
                nidx = (members.get(npid,np.empty(0,dtype=np.int64)) if members is not None
                        else np.where(labels == npid)[0])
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
                if members is not None:
                    members[best_nb]=np.sort(np.concatenate((members[best_nb],idx)))
                    members.pop(pid,None)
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
            return 0.85 * patch_area <= f_area <= 1.15 * patch_area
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
    source_vertices: np.ndarray | None = None,
    source_tolerance_mm: float = .1,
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
            from ..geometry.brep_sampling import sampled_patch_matches_source
            if sampled_patch_matches_source([healed], verts if source_vertices is None else source_vertices,
                                             patch_tris, source_tolerance_mm):
                return healed

    return None


def _fit_source_heightfield_patch(triangles, vertices, tolerance_mm, *, grid_n=60,with_source_trim=False, support_triangles=None, multi_trim=False, dense=False, axis_index=None, proof_records=None, force_measured_small=False, require_continuous_proof=False):
    """Fit a height B-spline to the *actual* projected source triangles.

    No Delaunay retriangulation or smoothed replacement seam: interior
    heights are barycentric source samples; outside-domain heights only
    extend the underlying surface which is trimmed at original UV edges.
    Multi-valued/overlapping charts and missing boundary loops are refused.
    """
    if not 12 <= len(triangles) <= (100000 if dense else 3000) or tolerance_mm <= 0:
        return None
    measured_mode=bool(dense and (len(triangles)>300 or force_measured_small))
    loops = _trace_patch_boundary_loops(triangles)
    if not 1<=len(loops)<=24 or any(len(set(loop))!=len(loop) for loop in loops):
        return None
    if len(set(i for loop in loops for i in loop))!=sum(map(len,loops)):
        return None  # pinched/shared vertices cannot be a simple multiply trimmed face
    try:
        from OCP.BRepLib import BRepLib
        from OCP.Geom2d import Geom2d_Line, Geom2d_TrimmedCurve
        from OCP.gp import gp_Ax3, gp_Dir, gp_Dir2d, gp_Pnt2d, gp_Trsf
        try:
            from OCP.collections import Array2_double
        except ImportError:
            from OCP.TColStd import TColStd_Array2OfReal as Array2_double
        from ..geometry.brep_sampling import sampled_patch_matches_source
        verts = np.asarray(vertices, dtype=float)
        data = verts[triangles]
        crosses = np.cross(data[:, 1]-data[:, 0], data[:, 2]-data[:, 0])
        norms = np.linalg.norm(crosses, axis=1)
        normal = crosses.sum(axis=0)
        if np.linalg.norm(normal) < 1e-10 or np.min(norms) < 1e-12:
            return None
        normal /= np.linalg.norm(normal)
        if measured_mode and axis_index!=-1 and (np.min((crosses@normal)/norms)<.95 or axis_index is not None):
            # Coordinate-aligned height keeps two exact world-space
            # extrema and avoids a rotated untrimmed support enclosure.
            ax=int(np.argmax(np.abs(normal)) if axis_index is None else axis_index)
            direction=np.eye(3)[ax]*np.sign(normal[ax])
            if np.min((crosses@direction)/norms)>.15:normal=direction
        if np.min((crosses @ normal) / norms) <= .15:
            return None
        pts = verts[np.unique(triangles)]
        center = pts.mean(axis=0)
        frame = pts-center
        tangent = frame - np.outer(frame @ normal, normal)
        u_axis = np.linalg.svd(tangent, full_matrices=False)[2][0]
        if measured_mode and np.count_nonzero(np.abs(normal)>1e-10)==1:
            u_axis=np.eye(3)[np.argmin(np.abs(normal))]
        u_axis -= (u_axis @ normal)*normal
        u_axis /= np.linalg.norm(u_axis)
        v_axis = np.cross(normal, u_axis)
        basis = np.column_stack((u_axis,v_axis,normal))
        local = (data-center) @ basis
        uv = local[:,:,:2]
        lo = uv.min(axis=(0,1)); hi = uv.max(axis=(0,1))
        span = hi-lo
        if np.min(span) < 1e-4:
            return None
        continuous_proof=None
        if measured_mode:
            from .source_ls_surface import fit_measured_heightfield
            ab=np.linspace(0.,1.,9)
            edge_points=[]
            for loop in loops:
                q=verts[np.asarray(loop,dtype=np.int64)]
                d=np.roll(q,-1,axis=0)-q
                edge_points.append((q[:,None,:]+d[:,None,:]*ab[None,:,None]).reshape(-1,3))
            witness=np.vstack((pts,data.mean(axis=1),(data[:,0]+data[:,1])*.5,
                              (data[:,1]+data[:,2])*.5,(data[:,2]+data[:,0])*.5))
            projected=(witness-center)@basis
            edges=(np.vstack(edge_points)-center)@basis
            res=fit_measured_heightfield(projected,edges,tolerance_mm,bounded_height=np.count_nonzero(np.abs(normal)>1e-10)==1,source_triangles=local,proof_limit_mm=tolerance_mm*.9,require_continuous_proof=require_continuous_proof)
            if res is None:
                return None
            surf,err,controls,continuous_proof=res
            if require_continuous_proof and continuous_proof is None:return None
        else:
            # Limit the model complexity and never fit a high-degree global
            # extrapolation over unsupported geometry.
            grid_n = int(grid_n)
            if not 12 <= grid_n <= 60:
                return None
            margin = span*.025
            us = np.linspace(lo[0]-margin[0],hi[0]+margin[0],grid_n)
            vs = np.linspace(lo[1]-margin[1],hi[1]+margin[1],grid_n)
            uu,vv = np.meshgrid(us,vs,indexing="ij")
            grid = np.c_[uu.ravel(),vv.ravel()]
            heights = np.full(len(grid),np.nan)
            owner = np.full(len(grid),-1,dtype=int)
            planes=[]
            # A source-connected smooth halo can support the derivative on the
            # far side of an internal chart seam. It never changes the trim or
            # overwrites measurements in the core chart. Ambiguous projected
            # halo measurements are discarded, not averaged across sheets.
            core_count=len(local)
            if support_triangles is not None and len(support_triangles):
                support=verts[np.asarray(support_triangles,dtype=np.int64)]
                sc=np.cross(support[:,1]-support[:,0],support[:,2]-support[:,0])
                sn=np.linalg.norm(sc,axis=1)
                good=(sn>1e-12)&((sc@normal)>sn*.15)
                sup=(support[good]-center)@basis
                local=np.concatenate([local,sup],axis=0)
            core_owner=None
            ambiguous=np.zeros(len(grid),dtype=bool)
            # Batched exact plane/UV coefficients eliminate thousands of tiny
            # Python LAPACK dispatches. Keep rasterization order and overlap,
            # halo, source witness and final STEP gates entirely unchanged.
            local_uv=local[:,:,:2]
            mats=np.concatenate((local_uv,np.ones((*local_uv.shape[:2],1))),axis=2)
            plane_coeffs=np.linalg.solve(mats,local[:,:,2,None])[...,0]
            edge_mats=np.stack((local_uv[:,1]-local_uv[:,0],local_uv[:,2]-local_uv[:,0]),axis=2)
            inverses=np.linalg.inv(edge_mats)
            lows=local_uv.min(axis=1)-1e-7*span
            highs=local_uv.max(axis=1)+1e-7*span
            ibeg=np.searchsorted(us,lows[:,0],side="left");iend=np.searchsorted(us,highs[:,0],side="left")
            jbeg=np.searchsorted(vs,lows[:,1],side="left");jend=np.searchsorted(vs,highs[:,1],side="left")
            for k,t in enumerate(local):
                if k==core_count:
                    core_owner=owner.copy()
                is_halo=k>=core_count
                coeff=plane_coeffs[k]
                planes.append(coeff)
                a=t[0,:2]
                inv=inverses[k]
                # Rasterize only occupied rectangles; source ordering retained.
                i0,i1=ibeg[k],iend[k]
                j0,j1=jbeg[k],jend[k]
                if i0>=i1 or j0>=j1:
                    continue
                ids=(np.arange(i0,i1)[:,None]*grid_n+np.arange(j0,j1)[None,:]).ravel()
                subset=grid[ids]
                bary=(subset-a)@inv.T
                inside=(bary.min(axis=1)>=-1e-8)&(bary.sum(axis=1)<=1+1e-8)
                ids=ids[inside]
                if not len(ids):continue
                z=grid[ids]@coeff[:2]+coeff[2]
                conflict=np.isfinite(heights[ids])
                if not is_halo:
                    if np.any(np.abs(heights[ids[conflict]]-z[conflict])>tolerance_mm*.1):
                        return None
                    heights[ids]=z
                    owner[ids]=k
                else:
                    # Core wins even where another projected local sheet lies
                    # above it. Conflicting halo values are unusable.
                    valid=(core_owner[ids]<0)&(~ambiguous[ids])
                    bad=valid&conflict&(np.abs(heights[ids]-z)>tolerance_mm*.1)
                    ambiguous[ids[bad]]=True
                    heights[ids[bad]]=np.nan
                    owner[ids[bad]]=-1
                    valid &= ~conflict & ~bad
                    heights[ids[valid]]=z[valid]
                    owner[ids[valid]]=k
            known = np.flatnonzero(owner>=0)
            unknown = np.flatnonzero(owner<0)
            core_valid=owner>=0 if core_owner is None else core_owner>=0
            if np.count_nonzero(core_valid)<.12*len(grid):
                return None
            if len(unknown):
                _,nearest = cKDTree(grid[known]).query(grid[unknown])
                coeff = np.asarray(planes)[owner[known[nearest]]]
                heights[unknown] = (coeff[:,:2]*grid[unknown]).sum(axis=1)+coeff[:,2]
            heights = heights.reshape(grid_n,grid_n)
            array = Array2_double(1,grid_n,1,grid_n)
            for i in range(grid_n):
                for j in range(grid_n):
                    array.SetValue(i+1,j+1,float(heights[i,j]))
            maker = GeomAPI_PointsToBSplineSurface(array,float(us[0]),float(us[1]-us[0]),
                        float(vs[0]),float(vs[1]-vs[0]),3,5,GeomAbs_C2,max(1e-5,tolerance_mm*.08))
            if not maker.IsDone():
                return None
            surf = maker.Surface()
        transform = gp_Trsf()
        transform.SetDisplacement(gp_Ax3(),gp_Ax3(_to_pnt(center),gp_Dir(*normal),gp_Dir(*u_axis)))
        surf.Transform(transform)
        # A dense source chart can hide a small missing lobe between
        # area-weighted audit samples. ZPoints gives the source UV map
        # directly, so test every observed vertex and triangle centroid
        # against the actual fitted surface before accepting the chart.
        witness=np.vstack((pts,data.mean(axis=1)))
        uvw=(witness-center) @ basis
        fitted=np.array([surf.Value(float(x),float(y)).Coord()
                         for x,y in uvw[:,:2]])
        if np.max(np.linalg.norm(fitted-witness,axis=1))>tolerance_mm*.9:
            return None
        # Source winding and projected signed area identify one outer
        # boundary and any genuine interior holes. Do not fill holes or
        # infer an outer boundary by guessed radial proximity.
        uv_loops=[((verts[np.asarray(loop,dtype=np.int64)]-center)@basis)[:,:2] for loop in loops]
        signed=np.array([.5*np.sum(xy[:,0]*np.roll(xy[:,1],-1)-xy[:,1]*np.roll(xy[:,0],-1))
                         for xy in uv_loops])
        outer=np.flatnonzero(signed>1e-12)
        if len(outer)!=1 or np.any(np.abs(signed)<=1e-12):
            return None
        index=int(outer[0])
        # Projected source triangles are positively oriented in the local
        # frame; the boundary must retain their measured signed area.
        projected_area=float(np.sum(crosses@normal)*.5)
        if abs(float(signed.sum())-projected_area)>max(1e-8,projected_area*1e-6):
            return None
        order=[index]+[i for i in range(len(loops)) if i!=index]
        if dense:
            from shapely.geometry import Polygon
            polygon=Polygon(uv_loops[index],holes=[uv_loops[i] for i in order[1:]])
            if not polygon.is_valid or abs(polygon.area-projected_area)>max(1e-8,projected_area*1e-6):
                return None
        wires=[]
        alphas=np.linspace(0.,1.,9)
        for loop_idx in order:
            loop_ids=np.asarray(loops[loop_idx],dtype=np.int64)
            xy=uv_loops[loop_idx]
            source_boundary=verts[loop_ids]
            if np.any(np.linalg.norm(np.array([surf.Value(float(x),float(y)).Coord()
                      for x,y in xy])-source_boundary,axis=1)>tolerance_mm*.8):
                return None
            # Every outer and inner edge must follow the measured source
            # contour, including between the original source vertices.
            for i,j in enumerate(np.roll(np.arange(len(xy)),-1)):
                uv=xy[i]+(xy[j]-xy[i])*alphas[:,None]
                source_edge=source_boundary[i]+(source_boundary[j]-source_boundary[i])*alphas[:,None]
                boundary_fit=np.array([surf.Value(float(x),float(y)).Coord() for x,y in uv])
                if np.max(np.linalg.norm(boundary_fit-source_edge,axis=1))>tolerance_mm*.95:
                    return None
            vs_topo=[BRepBuilderAPI_MakeVertex(surf.Value(float(x),float(y))).Vertex() for x,y in xy]
            wire=BRepBuilderAPI_MakeWire()
            for i,(a,b) in enumerate(zip(xy,np.roll(xy,-1,axis=0))):
                delta=b-a;length=float(np.linalg.norm(delta))
                if length<1e-8:return None
                pc=Geom2d_TrimmedCurve(Geom2d_Line(gp_Pnt2d(*a),gp_Dir2d(*delta)),0.,length)
                edge=BRepBuilderAPI_MakeEdge(pc,surf,vs_topo[i],vs_topo[(i+1)%len(xy)])
                if not edge.IsDone():return None
                wire.Add(edge.Edge())
            if not wire.IsDone():return None
            wires.append(wire.Wire())
        fm=BRepBuilderAPI_MakeFace(surf,wires[0],True)
        if not fm.IsDone():return None
        for hole in wires[1:]:
            fm.Add(hole)
        face=fm.Face()
        BRepLib.BuildCurves3d_s(face)
        if not BRepCheck_Analyzer(face).IsValid():return None
        # Local extrema must be source-supported as well as surface
        # samples; a spline spike can fall between sparse samples.
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from ..core.occ_compat import bbox_bounds
        bounds=Bnd_Box()
        BRepBndLib.AddOptimal_s(face,bounds,False,False)
        if np.max(np.abs(np.asarray(bbox_bounds(bounds)) -
                         np.r_[pts.min(axis=0),pts.max(axis=0)]))>tolerance_mm:

            return None
        props=GProp_GProps();surface_properties(face,props,1e-3)
        area=float(norms.sum()*.5)
        if abs(float(props.Mass())-area)>.05*area:return None
        if continuous_proof is None and not sampled_patch_matches_source([face],verts,triangles,tolerance_mm,sample_count=96):
            return None
        if continuous_proof is not None and proof_records is not None:
            proof_records.append({"source_triangles":len(triangles),**continuous_proof})
        if with_source_trim:
            # Existing indexed chart-sharing path supports a single loop;
            # multi-trim faces stay independent with their exact hole wires.
            spec=(surf,np.asarray(loops[index],dtype=np.int64),uv_loops[index].copy()) if len(loops)==1 else ((surf,[(np.asarray(loops[i],dtype=np.int64),uv_loops[i].copy()) for i in order]) if multi_trim else None)
            return face,spec
        return face
    except Exception:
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


class OrganicPatchResult(list):
    """Shape list carrying explicit source-fallback accounting."""
    faceted_triangles: int = 0


def try_build_organic_bspline_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
    cfg: PipelineConfig | None = None,
    *,
    source_failure_cache=None,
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
    if not np.all(in_bounds):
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
    if not np.all(valid_mask):
        # Do not silently drop source triangles that collapsed during refinement.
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
    if n_tris>5000 and n_patches>96:
        # This is not a 48-patch surface: disconnected fragments inflated
        # the actual work well past the input budget. The bounded measured
        # source route weighs coverage by area and keeps every residual
        # triangle, so it can decline rather than make hundreds of guessed
        # spline faces. Small physical models already tried that route.
        if mesh.bbox_diag>100. and n_tris<=40000 and cfg is not None and not cfg.safe_mode:
            recovered=build_dense_source_region_reference(mesh,region,cfg,failure_cache=source_failure_cache)
            if recovered:
                faces,info=recovered
                result=OrganicPatchResult(faces)
                result.faceted_triangles=info["exact_faceted_triangles"]
                return result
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
    faceted_triangles = 0
    source_tolerance=max(.05,2*(cfg or PipelineConfig()).rms_threshold_mm)

    for pid in range(n_patches):
        p_idx = patch_tri_indices[pid]
        p_tris = tris[p_idx]
        p_normals = normals[p_idx]
        p_areas = areas[p_idx]
        p_chains = patch_loop_chains.get(pid, [])

        face = None
        try:
            face = _fit_patch_bspline_face(
                p_tris, verts, p_normals, p_areas, p_chains, seam_curve_map, diag,
                source_vertices=mesh.vertices, source_tolerance_mm=source_tolerance
            )
        except Exception:
            face = None

        if face is None:
            face = _fit_source_heightfield_patch(p_tris,mesh.vertices,
                                                 min(.05,source_tolerance*.5))
        if face is not None:
            result_faces.append(face)
            smooth_area += float(p_areas.sum())
            n_smooth += 1
        else:
            # Keep model watertight by falling back only on this individual patch
            fb = _faceted_patch_fallback(p_tris, mesh.vertices)
            # A valid subset is not equivalent to a complete patch.
            # Reject missing triangles and use explicit region fallback.
            if len(fb) != len(p_tris):
                return None
            result_faces.extend(fb)
            faceted_triangles += len(p_tris)

    # Accept only if smooth B-Spline patches cover >= 70% of region area and reduce face count
    if n_smooth == 0 or (smooth_area / total_area) < 0.70 or len(result_faces) >= int(n_tris * 0.65):
        return None

    result=OrganicPatchResult(result_faces)
    result.faceted_triangles=faceted_triangles
    return result


def _try_share_source_chart_edges(specs, exact_tris, vertices, tolerance_mm):
    """Build common indexed source edges with verified on-surface pcurves.

    The 3-D line and vertices come from the actual source boundary, never
    from proximity matching. Each pcurve is the existing source UV trim;
    its discrepancy from the common line is measured before sharing.
    Exact residual triangles use the same indexed vertices and edges.
    Reject the entire alternate if any trim, tolerance or topology fails.
    """
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.Geom2d import Geom2d_BSplineCurve
    from OCP.gp import gp_Pnt2d
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS_Wire, TopoDS_Compound
    from ..core.occ_compat import as_edge
    from .feature_surfaces import _build_indexed_triangle_faces,_pack_connected_reference_patches
    from ..export.step_audit import audit_shape
    try:
        from OCP.collections import Array1_gp_Pnt2d,Array1_double,Array1_int
    except ImportError:
        from OCP.TColgp import TColgp_Array1OfPnt2d as Array1_gp_Pnt2d
        from OCP.TColStd import TColStd_Array1OfReal as Array1_double,TColStd_Array1OfInteger as Array1_int
    import os
    debug=bool(os.environ.get("MESH2STEP_SOURCE_CHART_DEBUG"))
    def fail(reason):
        if debug:print("[source chart share]",reason,flush=True)
        return None
    source=np.asarray(vertices,dtype=float)
    if not specs or tolerance_mm<=0:return fail("empty input")
    points={};edges={}
    try:
        # Construct exact residual faces before increasing any shared
        # tolerance: their source geometry and topology remain exact.
        exact=_build_indexed_triangle_faces(source,exact_tris,source_points=points,source_edges=edges) if len(exact_tris) else []
        if len(exact)!=len(exact_tris):return fail("exact coverage")
        bb=BRep_Builder();loc=TopLoc_Location()
        chart_faces=[]
        pending_tol={}
        chart_edge_keys=set()
        for spec in specs:
            reverse=False
            edge_projector=None;apex_ids=set()
            if len(spec)==5:
                surf,loops,reverse,edge_projector,apex_ids=spec
            elif len(spec)==4:
                surf,loops,reverse,edge_projector=spec
            elif len(spec)==3 and isinstance(spec[2],(bool,np.bool_)):
                surf,loops,reverse=spec
            elif len(spec)==3:
                surf,ids,xy=spec
                loops=[(ids,xy)]
            else:
                surf,loops=spec
            wires=[]
            for ids,xy in loops:
                wire=TopoDS_Wire();bb.MakeWire(wire)
                for i,(ia,ib) in enumerate(zip(ids,np.roll(ids,-1))):
                    ia=int(ia);ib=int(ib)
                    key=(min(ia,ib),max(ia,ib))
                    u0=np.asarray(xy[i]);u1=np.asarray(xy[(i+1)%len(ids)])
                    if ia==ib:
                        if ia not in apex_ids or abs(u0[1]-u1[1])>1e-9 or abs(u1[0]-u0[0])<1e-8:
                            return fail("unmeasured duplicate vertex")
                        # One degenerate UV edge, one existing source
                        # apex vertex with distinct oriented parameters.
                        from OCP.TopoDS import TopoDS_Edge
                        from OCP.TopAbs import TopAbs_FORWARD,TopAbs_REVERSED
                        from ..core.occ_compat import as_vertex
                        source_pt=source[ia]
                        uv=u0+(u1-u0)*np.linspace(0,1,9)[:,None]
                        on=np.array([surf.Value(float(x),float(y)).Coord() for x,y in uv])
                        rr=float(np.max(np.linalg.norm(on-source_pt,axis=1)))
                        if not np.isfinite(rr) or rr>min(1e-5,tolerance_mm*.001):
                            return fail("source apex does not match")
                        if ia not in points:points[ia]=BRepBuilderAPI_MakeVertex(_to_pnt(source_pt)).Vertex()
                        vertex=points[ia];edge=TopoDS_Edge();bb.MakeEdge(edge);bb.Degenerated(edge,True)
                        length=abs(float(u1[0]-u0[0]))
                        poles=Array1_gp_Pnt2d(1,2);poles.SetValue(1,gp_Pnt2d(*u0));poles.SetValue(2,gp_Pnt2d(*u1))
                        knots=Array1_double(1,2);knots.SetValue(1,0.);knots.SetValue(2,length)
                        mult=Array1_int(1,2);mult.SetValue(1,2);mult.SetValue(2,2)
                        pc=Geom2d_BSplineCurve(poles,knots,mult,1,False)
                        edge_tol=max(1e-7,rr+1e-7)
                        bb.UpdateEdge(edge,pc,surf,loc,edge_tol);bb.Range(edge,surf,loc,0.,length)
                        vf=as_vertex(vertex.Oriented(TopAbs_FORWARD));vr=as_vertex(vertex.Oriented(TopAbs_REVERSED))
                        bb.Add(edge,vf);bb.Add(edge,vr)
                        bb.UpdateVertex(vf,0.,edge,surf,loc,edge_tol);bb.UpdateVertex(vr,length,edge,surf,loc,edge_tol)
                        bb.SameParameter(edge,True);bb.SameRange(edge,True)
                        bb.Add(wire,edge)
                        continue
                    if ia>ib:u0,u1=u1,u0
                    a,b=source[key[0]],source[key[1]]
                    length=float(np.linalg.norm(b-a))
                    if length<=1e-8:return fail("degenerate edge")
                    # Every shared curve uses its exact source line parameter.
                    lambdas=np.linspace(0.,1.,9)
                    p3=a+(b-a)*lambdas[:,None]
                    if edge_projector is not None:
                        result=edge_projector(a,b,u0,u1)
                        if result is None:return fail("source projection proof")
                        edge_knots,edge_poles=result
                        if (len(edge_knots)<2 or len(edge_knots)!=len(edge_poles) or
                                edge_knots[0]!=0. or edge_knots[-1]!=1. or np.any(np.diff(edge_knots)<=0.)):
                            return fail("invalid source pcurve knots")
                        lambdas=np.unique(np.r_[lambdas,edge_knots,(edge_knots[:-1]+edge_knots[1:])*.5])
                        p3=a+(b-a)*lambdas[:,None]
                        uv=np.column_stack([np.interp(lambdas,edge_knots,edge_poles[:,k]) for k in (0,1)])
                    else:
                        uv=u0+(u1-u0)*lambdas[:,None]
                    on=np.array([surf.Value(float(x),float(y)).Coord() for x,y in uv])
                    residual=float(np.max(np.linalg.norm(p3-on,axis=1)))
                    if not np.isfinite(residual) or residual+1e-6>tolerance_mm*.9:return fail(("edge residual",residual))
                    edge_tol=min(tolerance_mm*.9,max(1e-6,2.*residual+1e-5))
                    if key not in edges:
                        for j in key:
                            if j not in points:points[j]=BRepBuilderAPI_MakeVertex(_to_pnt(source[j])).Vertex()
                        maker=BRepBuilderAPI_MakeEdge(points[key[0]],points[key[1]])
                        if not maker.IsDone():return fail("maker failed")
                        edges[key]=maker.Edge()
                    edge=edges[key]
                    chart_edge_keys.add(key)
                    if edge_projector is None:
                        poles=Array1_gp_Pnt2d(1,2);poles.SetValue(1,gp_Pnt2d(*map(float,u0)));poles.SetValue(2,gp_Pnt2d(*map(float,u1)))
                        knots=Array1_double(1,2);knots.SetValue(1,0.);knots.SetValue(2,length)
                        mult=Array1_int(1,2);mult.SetValue(1,2);mult.SetValue(2,2)
                    else:
                        count=len(edge_knots)
                        poles=Array1_gp_Pnt2d(1,count);knots=Array1_double(1,count);mult=Array1_int(1,count)
                        for j,(fraction,point) in enumerate(zip(edge_knots,edge_poles),1):
                            poles.SetValue(j,gp_Pnt2d(*map(float,point)))
                            knots.SetValue(j,float(fraction*length));mult.SetValue(j,2 if j in (1,count) else 1)
                    pc=Geom2d_BSplineCurve(poles,knots,mult,1,False)
                    bb.UpdateEdge(edge,pc,surf,loc,edge_tol)
                    bb.Range(edge,surf,loc,0.,length)
                    bb.SameParameter(edge,False);bb.SameRange(edge,True)
                    for j in key:
                        pending_tol[j]=max(pending_tol.get(j,1e-7),edge_tol)
                        bb.UpdateVertex(points[j],pending_tol[j])
                    bb.UpdateVertex(points[key[0]],0.,edge,surf,loc,edge_tol)
                    bb.UpdateVertex(points[key[1]],length,edge,surf,loc,edge_tol)
                    bb.Add(wire,edge if ia<ib else as_edge(edge.Reversed()))
                wire.Closed(True)
                wires.append(wire)
            maker=BRepBuilderAPI_MakeFace(surf,wires[0],True)
            if not maker.IsDone():return fail("maker failed")
            for hole in wires[1:]:maker.Add(hole)
            face=maker.Face()
            if reverse:
                from ..core.occ_compat import as_face
                face=as_face(face.Reversed())
            chart_faces.append(face)
        for j,tt in pending_tol.items():
            bb.UpdateVertex(points[j],tt)
        # Let the kernel verify/reparameterize the edge after all source
        # trim pcurves exist. Do not assert SameParameter merely because
        # nine discrete samples were within tolerance.
        from OCP.BRepLib import BRepLib
        for key in sorted(chart_edge_keys):
            edge=edges[key]
            BRepLib.SameParameter_s(edge,min(1e-5,tolerance_mm*.1))
            if BRep_Tool.Tolerance_s(edge)>tolerance_mm:return fail("same-parameter tolerance exceeds source bound")
        if any(BRep_Tool.Tolerance_s(vertex)>tolerance_mm for vertex in points.values()):
            return fail("same-parameter vertex tolerance exceeds source bound")
        all_faces=chart_faces+list(exact)
        for fi,f in enumerate(all_faces):
            checker=BRepCheck_Analyzer(f,True)
            if checker.IsValid():continue
            if debug:
                print("invalid native face index",fi,"is chart",fi<len(chart_faces),flush=True)
                from OCP.BRepCheck import BRepCheck_Wire,BRepCheck_Face
                from OCP.TopAbs import TopAbs_WIRE,TopAbs_EDGE,TopAbs_VERTEX
                from ..core.occ_compat import as_wire
                try:
                    fcheck=BRepCheck_Face(f)
                    print("face wire orientation",fcheck.OrientationOfWires(),"intersection",fcheck.IntersectWires(),flush=True)
                    ex=TopExp_Explorer(f,TopAbs_WIRE)
                    while ex.More():
                        wcheck=BRepCheck_Wire(as_wire(ex.Current()))
                        print("wire closed",wcheck.Closed(),wcheck.Closed2d(f),flush=True)
                        ex.Next()
                    for k in (TopAbs_EDGE,TopAbs_VERTEX):
                        ex=TopExp_Explorer(f,k);bad=0
                        while ex.More():
                            if not checker.IsValid(ex.Current()):bad+=1
                            ex.Next()
                        print("bad subshape",k,bad,flush=True)
                except Exception as dbg:print("diagnostic unavailable",repr(dbg),flush=True)
            return fail("invalid face")
        if any(BRep_Tool.Tolerance_s(e)>tolerance_mm for e in edges.values()):return fail("edge tolerance exceeds bound")
        comp=TopoDS_Compound();bb.MakeCompound(comp)
        for part in _pack_connected_reference_patches(all_faces):bb.Add(comp,part)
        audit=audit_shape(comp)
        if not audit["brep_valid"] or audit["num_faces"]!=len(all_faces) or audit["nonmanifold_edges"]:
            return fail(("invalid compound",audit))
        return all_faces,audit
    except Exception as exc:
        return fail(repr(exc))



def _share_compatible_source_charts(accepted,exact,exact_tris,vertices,tolerance_mm,source_triangles):
    """Keep independent trims where sharing would exceed source error.

    Group sharing is a reversible alternate; a failed group must never
    modify an accepted independent chart. Prefer exact residual reuse
    when possible, otherwise bounded independent groups share only
    source-indexed edges. Source face count must remain unchanged.
    """
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from .feature_surfaces import _pack_connected_reference_patches
    from ..export.step_audit import audit_shape
    good=[]
    alphas=np.linspace(0.,1.,9)
    for idx,(_,_,spec) in enumerate(accepted):
        if spec is None:continue
        surf,ids,xy=spec
        ok=True
        for i,j in enumerate(np.roll(np.arange(len(ids)),-1)):
            a,b=vertices[ids[i]],vertices[ids[j]]
            uv=xy[i]+(xy[j]-xy[i])*alphas[:,None]
            src=a+(b-a)*alphas[:,None]
            on=np.array([surf.Value(float(x),float(y)).Coord() for x,y in uv])
            if np.max(np.linalg.norm(src-on,axis=1))+1e-6>tolerance_mm*.9:
                ok=False;break
        if ok:good.append(idx)
    if not good:return None
    original_curves=[face for _,face,_ in accepted]
    result=list(original_curves)
    residual=list(exact)
    specs=lambda ids:[accepted[i][2] for i in ids]
    all_shared=_try_share_source_chart_edges(specs(good),exact_tris,vertices,tolerance_mm)
    successful=0
    if all_shared is not None:
        faces,_=all_shared
        for i,fc in zip(good,faces[:len(good)]):result[i]=fc
        residual=faces[len(good):]
        successful=len(good)
    else:
        # Group attempts may fail due a problematic tiny native edge.
        # Split deterministically and keep the original validated trim
        # for single charts or groups that cannot be shared.
        queue=deque([good])
        budget=12
        while queue and budget:
            ids=queue.popleft()
            if len(ids)<2:continue
            budget-=1
            shared=_try_share_source_chart_edges(specs(ids),np.empty((0,3),dtype=np.int64),vertices,tolerance_mm)
            if shared is not None:
                faces,_=shared
                for i,fc in zip(ids,faces):result[i]=fc
                successful+=len(ids)
            else:
                mid=len(ids)//2
                queue.extend([ids[:mid],ids[mid:]])
    if not successful:return None
    # Sharing geometry cannot enlarge the local trim bounds or change
    # the actual sampled face beyond the independently measured source.
    # Keep the independent chart if the new edge representation makes
    # OCCT evaluate a different trim (observed in a dense CAD region).
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from ..core.occ_compat import bbox_bounds
    from ..geometry.brep_sampling import sampled_patch_matches_source
    shared_count=0
    for i,fc in enumerate(result):
        if fc.IsSame(original_curves[i]):continue
        ix=accepted[i][0];tri=source_triangles[ix]
        pts=vertices[np.unique(tri)]
        box=Bnd_Box();BRepBndLib.AddOptimal_s(fc,box,False,False)
        if (np.max(np.abs(np.asarray(bbox_bounds(box))-np.r_[pts.min(axis=0),pts.max(axis=0)]))>tolerance_mm
                or not sampled_patch_matches_source([BRepBuilderAPI_Copy(fc,True,False).Shape()],
                             vertices,tri,tolerance_mm,sample_count=64)):
            result[i]=original_curves[i]
        else:shared_count+=1
    if not shared_count:return None
    all_faces=result+residual
    original=original_curves+list(exact)
    bb=BRep_Builder()
    def check(faces):
        comp=TopoDS_Compound();bb.MakeCompound(comp)
        for patch in _pack_connected_reference_patches(faces):bb.Add(comp,patch)
        return audit_shape(comp)
    qa=check(all_faces);before=check(original)
    pts=vertices[np.unique(source_triangles)]
    if (not qa["brep_valid"] or qa["nonmanifold_edges"] or qa["num_faces"]!=len(original)
            or qa["free_edges"]>=before["free_edges"]
            or np.max(np.abs(np.asarray(qa["bbox_mm"])-np.r_[pts.min(axis=0),pts.max(axis=0)]))>tolerance_mm):
        return None
    return all_faces,qa,shared_count,before["free_edges"]

def _smooth_chart_halo(indices, adjacency, normals, *, hops=2, limit=1200):
    """Only actual adjacent source triangles, across a locally smooth edge."""
    core=set(map(int,indices)); seen=set(core); frontier=set(core)
    extra=[]
    # Sharp transitions and nonmanifold edges are never crossed.
    cos_limit=float(np.cos(np.deg2rad(22.5)))
    for _ in range(hops):
        nxt=set()
        for i in sorted(frontier):
            for j in adjacency[i]:
                if j not in seen and float(normals[i]@normals[j])>=cos_limit:
                    nxt.add(j)
        if not nxt:break
        if len(extra)+len(nxt)>limit:
            return np.empty(0,dtype=np.int64)
        extra.extend(sorted(nxt));seen.update(nxt);frontier=nxt
    return np.asarray(extra,dtype=np.int64)


def _build_source_chart_patches(t, v, cfg, *, max_seconds, max_trials, max_depth,
                                min_area_ratio, max_exact, share_edges=False, diagnostics=None):
    """Bounded source-spline chart partition with exact source residuals."""
    import time
    tri=v[t]
    cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    n=np.linalg.norm(cross,axis=1)
    if (n<=1e-12).any():return None
    a=n*.5
    normals=cross/n[:,None]
    labels,adj=_partition_organic_region(t,v,normals,a,max_patches=56 if len(t)>5000 else 48)
    ids,counts=np.unique(labels,return_counts=True)
    order=np.argsort(labels,kind="stable");ends=np.r_[0,np.cumsum(counts)]
    parts=[order[ends[j]:ends[j+1]] for j in range(len(ids))]
    if len(t)>5000:
        parts.sort(key=lambda ix:-float(a[ix].sum()))
    queue=deque((ix,0) for ix in parts)
    accepted=[];failed=[];smooth_area=0.;trials=0;halo_charts=0
    deadline=time.monotonic()+float(max_seconds)
    while queue:
        ix,depth=queue.popleft()
        if time.monotonic()>=deadline or trials>=max_trials:
            failed.append(ix)
            failed.extend(x for x,_ in queue)
            break
        trials+=1
        # Compact chart first; the larger grid remains the bounded
        # fallback. Both use the identical source trim and fidelity gate.
        face=None
        if share_edges:
            halo=_smooth_chart_halo(ix,adj,normals)
            if len(halo):
                face=_fit_source_heightfield_patch(t[ix],v,float(cfg.rms_threshold_mm),grid_n=36,
                    with_source_trim=True,support_triangles=t[halo])
                if face is not None:halo_charts+=1
        if face is None:
            face=_fit_source_heightfield_patch(t[ix],v,float(cfg.rms_threshold_mm),grid_n=36,with_source_trim=share_edges)
        if face is None and time.monotonic()<deadline:
            face=_fit_source_heightfield_patch(t[ix],v,float(cfg.rms_threshold_mm),grid_n=60,with_source_trim=share_edges)
        if face is not None:
            chart, spec = face if share_edges else (face,None)
            accepted.append((ix,chart,spec));smooth_area+=float(a[ix].sum());continue
        if depth>=max_depth or len(ix)<30:
            failed.append(ix);continue
        cent=tri[ix].mean(axis=1)
        rel=cent-cent.mean(axis=0)
        axis=np.linalg.svd(rel,full_matrices=False)[2][0]
        val=rel@axis
        child=_split_disconnected_labels((val>np.median(val)).astype(np.int32),_build_region_adjacency(t[ix]))
        groups=[ix[child==k] for k in np.unique(child)]
        if len(groups)<2:
            failed.append(ix);continue
        queue.extend((part,depth+1) for part in groups)
    fraction=smooth_area/float(a.sum())
    if diagnostics is not None:
        diagnostics.update({"smooth_source_area_ratio":fraction,"accepted_charts":len(accepted),
                            "residual_triangles":sum(len(ix) for ix in failed),"trials":trials,
                            "source_halo_charts":halo_charts,"source_triangles":len(t)})
    if fraction<min_area_ratio or not accepted:
        if diagnostics is not None:diagnostics["rejected"]="insufficient source-supported smooth surface area"
        return None
    all_ids=np.concatenate([ix for ix,_,_ in accepted]+failed)
    if len(all_ids)!=len(t) or not np.array_equal(np.sort(all_ids),np.arange(len(t))):
        if diagnostics is not None:diagnostics["rejected"]="non-exact source partition"
        return None
    exact_tris=np.concatenate(failed) if failed else np.empty(0,dtype=int)
    if len(exact_tris)>max_exact or len(exact_tris)+len(accepted)>.75*len(t):
        if diagnostics is not None:diagnostics["rejected"]="exact source residual budget or insufficient face reduction"
        return None
    # Preserve actual topology of the exact residual mesh. Shared source
    # vertex/edge indices identify neighbors, without spatial sewing or
    # invented topology across a spline boundary. OPEN_SHELL packing keeps
    # those references through STEP rather than exporting each facet alone.
    from .feature_surfaces import _build_indexed_triangle_faces
    exact=_build_indexed_triangle_faces(v,t[exact_tris]) if len(exact_tris) else []
    if len(exact)!=len(exact_tris):return None
    info={"smooth_source_area_ratio":fraction,"spline_faces":len(accepted),
          "exact_faceted_triangles":len(exact_tris),"source_triangle_coverage":len(all_ids),
          "trials":trials,"source_halo_charts":halo_charts}
    independent=[face for _,face,_ in accepted]+list(exact)
    if share_edges:
        shared=_share_compatible_source_charts(accepted,exact,t[exact_tris],v,float(cfg.rms_threshold_mm),t)
        if shared is not None:
            candidate,qa,n_shared,previous_free=shared
            if qa["num_faces"]==len(independent):
                info["source_indexed_shared_edges"]=True
                info["source_shared_charts"]=n_shared
                info["native_shared_free_edges"]=qa["free_edges"]
                info["native_unshared_free_edges"]=previous_free
                return candidate,info
        info["source_indexed_shared_edges"]=False
    return independent,info


def build_dense_source_region_reference(mesh, region, cfg, *, failure_cache=None, max_seconds=75.):
    """Recover a dense measured freeform region without guessing a surface.

    Each local heightfield is source-trimmed and bidirectionally validated.
    Require most source area to be smooth and keep every unfit triangle
    exactly, within a bounded residual-face budget. Not a solid claim.
    """
    count=len(region.face_indices)
    if not 5000<count<=40000:
        return None
    # This source-only reconstruction does not use snapped or refined
    # vertices. During one reconstruct_brep transaction the strip/refillet
    # and direct builds can request the same expensive rejected chart.
    # Memoize only negative results; do not reuse mutable native faces.
    key=None
    if failure_cache is not None:
        key=(np.sort(np.asarray(region.face_indices,np.int64)).tobytes(),float(cfg.rms_threshold_mm),float(max_seconds))
        if key in failure_cache:return None
    def reject():
        if key is not None:failure_cache.add(key)
        return None
    t=np.asarray(mesh.faces[region.face_indices],dtype=int)
    v=np.asarray(mesh.vertices,float)
    result=_build_source_chart_patches(t,v,cfg,max_seconds=max_seconds,max_trials=200,
                                  max_depth=3,min_area_ratio=.65,max_exact=6000,share_edges=True)
    if result is None:return reject()
    faces,info=result
    if info["source_triangle_coverage"]!=count:return reject()
    # Require a complete source partition and all valid face geometry.
    # Whole assembly/export readback remains the final independent gate.
    if not all(BRepCheck_Analyzer(face).IsValid() for face in faces):
        return reject()
    return faces,info


def build_bounded_source_surface_reference(mesh, cfg):
    """Try a mixed source-verified spline/facet reference for a small mesh."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from .feature_surfaces import _pack_connected_reference_patches
    if not 500 <= len(mesh.faces) <= 5000:
        return None
    t=np.asarray(mesh.faces,dtype=int);v=np.asarray(mesh.vertices,float)
    result=_build_source_chart_patches(t,v,cfg,max_seconds=45.,max_trials=240,
                              max_depth=2,min_area_ratio=.40,max_exact=len(t),share_edges=True)
    if result is None:return None
    faces,info=result
    spline_count=info["spline_faces"]
    bb=BRep_Builder();compound=TopoDS_Compound();bb.MakeCompound(compound)
    if info.get("source_indexed_shared_edges"):
        # Export the actual shared topology, not individual independent
        # face children that would duplicate native edges during writing.
        for patch in _pack_connected_reference_patches(faces):bb.Add(compound,patch)
    else:
        for face in faces[:spline_count]:bb.Add(compound,face)
        for patch in _pack_connected_reference_patches(faces[spline_count:]):bb.Add(compound,patch)
    from ..export.step_audit import audit_shape
    q=audit_shape(compound)
    if not q["brep_valid"] or q["num_faces"]!=len(faces):return None
    return compound,info


def try_build_local_nurbs_reference(mesh, region, cfg, *, max_seconds=8.):
    """Local, bounded, source-trimmed NURBS before exact triangle reference.

    Geometry is fitted in this region's own coordinates regardless of the
    overall assembly size. A physically unsupported freeform fit is rejected;
    incomplete charts must not be mistaken for a successfully rebuilt solid.
    """
    import time
    count=len(region.face_indices)
    if not cfg.enable_freeform_fallback or not 24<=count<=5000 or max_seconds<=0:
        return None
    tris=np.asarray(mesh.faces[region.face_indices],dtype=np.int64)
    verts=np.asarray(mesh.vertices,dtype=float)
    deadline=time.monotonic()+max_seconds
    # One compact, simply trimmed chart is far cheaper than partitioning.
    if count<=3000:
        for grid in (24,36,60):
            if time.monotonic()>=deadline:break
            candidate=_fit_source_heightfield_patch(tris,verts,float(cfg.rms_threshold_mm),grid_n=grid)
            if candidate is not None and BRepCheck_Analyzer(candidate).IsValid():
                return [candidate],{"spline_faces":1,"exact_faceted_triangles":0,
                    "source_triangle_coverage":count,"smooth_source_area_ratio":1.}
    remaining=deadline-time.monotonic()
    if remaining<1 or count<80:return None
    result=_build_source_chart_patches(tris,verts,cfg,max_seconds=remaining,max_trials=32,
                    max_depth=2,min_area_ratio=.65,max_exact=min(1500,int(count*.35)),share_edges=True)
    if result is None:return None
    faces,info=result
    if info["source_triangle_coverage"]!=count or not all(BRepCheck_Analyzer(x).IsValid() for x in faces):
        return None
    return faces,info
