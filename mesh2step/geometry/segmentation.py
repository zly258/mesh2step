"""Feature-edge-constrained region growing segmentation and RAG construction."""

from __future__ import annotations

import math
from collections import defaultdict, deque

import numpy as np

from ..core.types import FaceRegion, MeshData, PipelineConfig


def _build_face_graph(mesh: MeshData) -> list[list[tuple[int, float, bool]]]:
    """Build per-face adjacency list: (neighbor_face, dihedral_angle_rad, is_sharp)."""
    cached = getattr(mesh, "_cached_face_graph", None)
    if cached is not None and len(cached) == len(mesh.faces):
        return cached
    num_faces = len(mesh.faces)
    adj: list[list[tuple[int, float, bool]]] = [[] for _ in range(num_faces)]
    if len(mesh.face_adjacency) == 0:
        return adj
    f0_list = mesh.face_adjacency[:, 0].tolist()
    f1_list = mesh.face_adjacency[:, 1].tolist()
    ang_list = mesh.face_adjacency_angles.tolist()
    sharp_list = mesh.sharp_edge_mask.tolist()
    for f0, f1, a, s in zip(f0_list, f1_list, ang_list, sharp_list):
        adj[f0].append((f1, a, s))
        adj[f1].append((f0, a, s))
    try:
        setattr(mesh, "_cached_face_graph", adj)
    except Exception:
        pass
    return adj


def _is_locally_planar(face_idx: int, adj: list[list[tuple[int, float, bool]]], plane_rad: float) -> bool:
    """Check if a face has at least one smooth neighbor nearly coplanar with it."""
    for _, ang, is_sharp in adj[face_idx]:
        if not is_sharp and ang > plane_rad:
            return False
    return True


def _compute_locally_planar_mask(mesh: MeshData, plane_rad: float) -> np.ndarray:
    """Vectorized O(E) precomputation of _is_locally_planar for all faces."""
    num_faces = len(mesh.faces)
    mask = np.ones(num_faces, dtype=bool)
    if len(mesh.face_adjacency) > 0:
        bad = (~mesh.sharp_edge_mask) & (mesh.face_adjacency_angles > plane_rad)
        if np.any(bad):
            bad_adj = mesh.face_adjacency[bad]
            mask[bad_adj[:, 0]] = False
            mask[bad_adj[:, 1]] = False
    return mask


def extract_boundary_loops(mesh: MeshData, face_indices: np.ndarray) -> list[np.ndarray]:
    """Extract oriented closed vertex loops forming the boundary of a face region.

    Preserves triangle half-edge winding: outer boundary is CCW w.r.t. face normal,
    inner hole boundaries are CW.
    """
    f_idx = np.asarray(face_indices, dtype=np.int64)
    if f_idx.size == 0:
        return []

    sub_faces = mesh.faces[f_idx]
    e_a = np.concatenate((sub_faces[:, 0], sub_faces[:, 1], sub_faces[:, 2]))
    e_b = np.concatenate((sub_faces[:, 1], sub_faces[:, 2], sub_faces[:, 0]))

    # Filter out degenerate zero-length self-edges (v == v)
    valid_e = e_a != e_b
    if not np.all(valid_e):
        e_a = e_a[valid_e]
        e_b = e_b[valid_e]
    if e_a.size == 0:
        return []

    # Canonical undirected edge key; boundary half-edges appear exactly once in the region
    stride = max(int(len(mesh.vertices)), int(sub_faces.max()) + 1, 1)
    lo = np.minimum(e_a, e_b)
    hi = np.maximum(e_a, e_b)
    keys = lo.astype(np.int64) * stride + hi.astype(np.int64)

    order = np.argsort(keys)
    ks = keys[order]
    n_e = ks.size
    is_unique = np.ones(n_e, dtype=bool)
    if n_e > 1:
        same_next = ks[:-1] == ks[1:]
        is_unique[:-1] &= ~same_next
        is_unique[1:] &= ~same_next

    bnd_idx = order[is_unique]
    if bnd_idx.size == 0:
        return []

    bnd_a = e_a[bnd_idx].tolist()
    bnd_b = e_b[bnd_idx].tolist()

    # Fast path: manifold boundary with no pinch vertices (every boundary vertex has out-degree 1)
    next_single: dict[int, int] = {}
    has_pinch = False
    for a, b in zip(bnd_a, bnd_b):
        if a in next_single:
            has_pinch = True
            break
        next_single[a] = b

    if not has_pinch:
        visited: set[int] = set()
        loops: list[np.ndarray] = []
        max_steps = len(bnd_a) + 5
        for start_v in next_single:
            if start_v in visited:
                continue
            loop = [start_v]
            visited.add(start_v)
            curr_v = next_single[start_v]
            steps = 0
            while curr_v != start_v and steps < max_steps:
                if curr_v in visited:
                    break
                steps += 1
                loop.append(curr_v)
                visited.add(curr_v)
                nxt = next_single.get(curr_v)
                if nxt is None:
                    break
                curr_v = nxt
            if curr_v == start_v and len(loop) >= 3:
                loops.append(np.asarray(loop, dtype=np.int64))
        return loops

    # General fallback for pinch vertices (out-degree >= 2)
    next_map: dict[int, list[int]] = defaultdict(list)
    for a, b in zip(bnd_a, bnd_b):
        next_map[a].append(b)

    visited_edges: set[tuple[int, int]] = set()
    loops = []
    verts = mesh.vertices
    max_steps = len(bnd_a) + 5

    for start_v, targets in next_map.items():
        for first_next in targets:
            if (start_v, first_next) in visited_edges:
                continue
            loop = [start_v]
            prev_v, curr_v = start_v, first_next
            visited_edges.add((prev_v, curr_v))

            steps = 0
            while curr_v != start_v and steps < max_steps:
                steps += 1
                loop.append(curr_v)
                nxt_list = next_map.get(curr_v)
                if not nxt_list:
                    break
                if len(nxt_list) == 1:
                    cand0 = nxt_list[0]
                    if (curr_v, cand0) in visited_edges:
                        break
                    nxt_v = cand0
                else:
                    candidates = [nxt for nxt in nxt_list if (curr_v, nxt) not in visited_edges]
                    if not candidates:
                        break
                    if len(candidates) == 1:
                        nxt_v = candidates[0]
                    else:
                        # Prefer continuing straightest if pinch vertex occurs
                        d_in = verts[curr_v] - verts[prev_v]
                        d_in_n = d_in / (float(np.linalg.norm(d_in)) + 1e-12)
                        best_score = -2.0
                        nxt_v = candidates[0]
                        for cand in candidates:
                            d_out = verts[cand] - verts[curr_v]
                            d_out_n = d_out / (float(np.linalg.norm(d_out)) + 1e-12)
                            score = float(np.dot(d_in_n, d_out_n))
                            if score > best_score:
                                best_score = score
                                nxt_v = cand
                visited_edges.add((curr_v, nxt_v))
                prev_v, curr_v = curr_v, nxt_v

            if curr_v == start_v and len(loop) >= 3:
                loops.append(np.asarray(loop, dtype=np.int64))

    return loops


# Backward-compatible private alias
_extract_boundary_loops = extract_boundary_loops


def _should_release_planar_region(
    region_faces: list[int],
    adj: list[list[tuple[int, float, bool]]],
    areas_py: list[float],
    grow_rad: float,
    loft_max_ang: float,
    total_area_all: float,
) -> bool:
    """Coarse-curved & subdivided-curved facet guard for Pass 1 planar regions."""
    if len(region_faces) > 32:
        return False
    reg_set = set(region_faces)
    n_smooth_bnd = 0
    n_sharp_bnd = 0
    max_smooth_ang = -1.0
    reg_area_p1 = 0.0
    for u in region_faces:
        reg_area_p1 += areas_py[u]
        for v, ang, is_sharp in adj[u]:
            if v in reg_set:
                continue
            if is_sharp:
                n_sharp_bnd += 1
            elif ang <= grow_rad:
                n_smooth_bnd += 1
                if ang > max_smooth_ang:
                    max_smooth_ang = ang
    is_tiny_curved_facet = len(region_faces) <= 4 and n_smooth_bnd >= 2 and n_smooth_bnd >= n_sharp_bnd
    is_subdivided_curved_strip = (
        4 < len(region_faces) <= 32
        and n_smooth_bnd >= 2
        and n_smooth_bnd >= n_sharp_bnd
        and max_smooth_ang >= 0.0
        and max_smooth_ang <= loft_max_ang
        and reg_area_p1 < total_area_all * 0.03
    )
    is_loft_flat_island = (
        len(region_faces) <= 24
        and n_sharp_bnd <= 1
        and n_smooth_bnd >= 3
        and max_smooth_ang >= 0.0
        and max_smooth_ang <= loft_max_ang
    )
    return is_tiny_curved_facet or is_subdivided_curved_strip or is_loft_flat_island


def segment_mesh(
    mesh: MeshData, cfg: PipelineConfig | None = None
) -> tuple[list[FaceRegion], dict[int, set[int]], np.ndarray]:
    """Segment mesh into smooth analytic candidate regions and build RAG.

    Returns:
        regions: list of FaceRegion
        rag: dict mapping region_id -> set of neighbor region_ids
        face_labels: (M,) int64 array mapping each face index to its region_id
    """
    cfg = cfg or PipelineConfig()
    num_faces = len(mesh.faces)
    if num_faces == 0:
        return [], {}, np.empty(0, dtype=np.int64)

    plane_rad = float(np.deg2rad(cfg.plane_grow_angle_deg))
    grow_rad = float(np.deg2rad(cfg.normal_grow_angle_deg))
    cos_plane_dev = math.cos(min(plane_rad * 1.5, math.pi))
    loft_max_ang = math.radians(12.0)

    total_area_all = float(mesh.face_areas.sum())
    locally_planar_arr = _compute_locally_planar_mask(mesh, plane_rad)
    use_csgraph = num_faces >= 500 and len(mesh.face_adjacency) > 0

    face_labels_py: list[int] | None = None
    areas_py: list[float] | None = None
    normals_py: list[list[float]] | None = None
    current_label = 0
    adj: list[list[tuple[int, float, bool]]] | None = None
    fl_arr_p1: np.ndarray | None = None

    if use_csgraph:
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import connected_components

        f0 = mesh.face_adjacency[:, 0]
        f1 = mesh.face_adjacency[:, 1]
        ang = mesh.face_adjacency_angles
        sharp_mask = mesh.sharp_edge_mask
        not_sharp = ~sharp_mask

        # Pass 1 (dense fast path): connected components on smooth-planar edges
        if not cfg.enable_denoising:
            p1_edge_mask = not_sharp & (ang <= plane_rad)
            p1_f0 = f0[p1_edge_mask]
            p1_f1 = f1[p1_edge_mask]
            if p1_f0.size > 0:
                rows = np.concatenate((p1_f0, p1_f1))
                cols = np.concatenate((p1_f1, p1_f0))
                graph_p1 = csr_matrix(
                    (np.ones(rows.size, dtype=np.int8), (rows, cols)),
                    shape=(num_faces, num_faces),
                )
                n_comp, comp_ids = connected_components(graph_p1, directed=False)
            else:
                n_comp = num_faces
                comp_ids = np.arange(num_faces, dtype=np.int32)

            # Group faces by component in O(M) and vectorize seed-component filtering
            c_order = np.argsort(comp_ids, kind="mergesort")
            c_counts = np.bincount(comp_ids, minlength=n_comp)
            c_splits = np.cumsum(c_counts)[:-1]
            comp_groups = np.split(c_order, c_splits)

            # Vectorized pre-filter: skip components with zero locally_planar faces
            comp_has_seed = np.zeros(n_comp, dtype=bool)
            np.logical_or.at(comp_has_seed, comp_ids, locally_planar_arr)
            active_cids = np.flatnonzero(comp_has_seed)

            face_normals = mesh.face_normals
            face_areas = mesh.face_areas
            fl_arr_p1 = np.full(num_faces, -1, dtype=np.int64)

            # Vectorized _should_release_planar_region for all small active components (avoids _build_face_graph)
            small_active = active_cids[c_counts[active_cids] <= 32]
            should_release_comp = np.zeros(n_comp, dtype=bool)
            if small_active.size > 0:
                c0 = comp_ids[f0]
                c1 = comp_ids[f1]
                bnd_e = c0 != c1
                if np.any(bnd_e):
                    bc0 = c0[bnd_e]
                    bc1 = c1[bnd_e]
                    b_sharp = sharp_mask[bnd_e]
                    b_ang = ang[bnd_e]
                    b_smooth = (~b_sharp) & (b_ang <= grow_rad)

                    n_sharp_bnd = np.zeros(n_comp, dtype=np.int32)
                    if np.any(b_sharp):
                        np.add.at(n_sharp_bnd, bc0[b_sharp], 1)
                        np.add.at(n_sharp_bnd, bc1[b_sharp], 1)

                    n_smooth_bnd = np.zeros(n_comp, dtype=np.int32)
                    max_smooth_ang = np.full(n_comp, -1.0, dtype=np.float64)
                    if np.any(b_smooth):
                        sc0 = bc0[b_smooth]
                        sc1 = bc1[b_smooth]
                        sa_v = b_ang[b_smooth]
                        np.add.at(n_smooth_bnd, sc0, 1)
                        np.add.at(n_smooth_bnd, sc1, 1)
                        np.maximum.at(max_smooth_ang, sc0, sa_v)
                        np.maximum.at(max_smooth_ang, sc1, sa_v)

                    comp_area = np.bincount(comp_ids, weights=face_areas, minlength=n_comp)
                    sz = c_counts[small_active]
                    nsm = n_smooth_bnd[small_active]
                    nsh = n_sharp_bnd[small_active]
                    msa = max_smooth_ang[small_active]
                    ca = comp_area[small_active]

                    is_tiny_cf = (sz <= 4) & (nsm >= 2) & (nsm >= nsh)
                    is_strip_cf = (
                        (sz > 4) & (sz <= 32)
                        & (nsm >= 2) & (nsm >= nsh)
                        & (msa >= 0.0) & (msa <= loft_max_ang)
                        & (ca < total_area_all * 0.03)
                    )
                    is_island_cf = (
                        (sz <= 24) & (nsh <= 1) & (nsm >= 3)
                        & (msa >= 0.0) & (msa <= loft_max_ang)
                    )
                    should_release_comp[small_active] = is_tiny_cf | is_strip_cf | is_island_cf

            # Identify which components contain at least one locally_planar seed
            need_bfs_seeds: list[int] = []
            for cid in active_cids:
                cf = comp_groups[cid]
                if cf.size == 1:
                    if not should_release_comp[cid]:
                        fl_arr_p1[cf[0]] = current_label
                        current_label += 1
                    continue
                # Check if entire component is strictly coplanar within cos_plane_dev
                fn_cf = face_normals[cf]
                w_n = (fn_cf * face_areas[cf, None]).sum(axis=0)
                n_len = float(np.linalg.norm(w_n))
                if n_len > 1e-12:
                    mean_n = w_n / n_len
                    min_dot = float(np.min(fn_cf @ mean_n))
                else:
                    min_dot = 1.0

                if min_dot >= cos_plane_dev:
                    if cf.size <= 32 and should_release_comp[cid]:
                        continue
                    fl_arr_p1[cf] = current_label
                    current_label += 1
                else:
                    # Gently curving component: fall back to exact seed-ordered BFS
                    need_bfs_seeds.extend(cf[locally_planar_arr[cf]].tolist())

            if need_bfs_seeds:
                face_labels_py = fl_arr_p1.tolist()
            else:
                face_labels_py = None

            if need_bfs_seeds:
                if adj is None:
                    adj = _build_face_graph(mesh)
                if areas_py is None:
                    areas_py = mesh.face_areas.tolist()
                if normals_py is None:
                    normals_py = mesh.face_normals.tolist()
                need_bfs_seeds.sort(key=lambda i: -areas_py[i])
                for seed in need_bfs_seeds:
                    if face_labels_py[seed] != -1:
                        continue
                    snx, sny, snz = normals_py[seed]
                    sa = areas_py[seed]
                    nsx, nsy, nsz = snx * sa, sny * sa, snz * sa
                    queue = deque([seed])
                    region_faces = [seed]
                    face_labels_py[seed] = current_label
                    while queue:
                        u = queue.popleft()
                        nlen = math.sqrt(nsx * nsx + nsy * nsy + nsz * nsz) + 1e-12
                        mx, my, mz = nsx / nlen, nsy / nlen, nsz / nlen
                        for v, a_val, is_s in adj[u]:
                            if face_labels_py[v] != -1 or is_s or a_val > plane_rad:
                                continue
                            vnx, vny, vnz = normals_py[v]
                            if vnx * mx + vny * my + vnz * mz >= cos_plane_dev:
                                face_labels_py[v] = current_label
                                region_faces.append(v)
                                va = areas_py[v]
                                nsx += vnx * va
                                nsy += vny * va
                                nsz += vnz * va
                                queue.append(v)
                    if _should_release_planar_region(
                        region_faces, adj, areas_py, grow_rad, loft_max_ang, total_area_all
                    ):
                        for u in region_faces:
                            face_labels_py[u] = -1
                        continue
                    current_label += 1

        # Pass 2 (dense fast path): connected components on remaining unassigned faces
        if face_labels_py is None:
            fl_arr = fl_arr_p1 if fl_arr_p1 is not None else np.full(num_faces, -1, dtype=np.int64)
        else:
            fl_arr = np.asarray(face_labels_py, dtype=np.int64)
        unassigned = fl_arr == -1
        if np.any(unassigned):
            p2_edge_mask = not_sharp & (ang <= grow_rad) & unassigned[f0] & unassigned[f1]
            p2_f0 = f0[p2_edge_mask]
            p2_f1 = f1[p2_edge_mask]
            unassigned_idx = np.flatnonzero(unassigned)
            remap = np.full(num_faces, -1, dtype=np.int32)
            remap[unassigned_idx] = np.arange(unassigned_idx.size, dtype=np.int32)
            if p2_f0.size > 0:
                r0 = remap[p2_f0]
                r1 = remap[p2_f1]
                rows = np.concatenate((r0, r1))
                cols = np.concatenate((r1, r0))
                graph_p2 = csr_matrix(
                    (np.ones(rows.size, dtype=np.int8), (rows, cols)),
                    shape=(unassigned_idx.size, unassigned_idx.size),
                )
                n_c2, c2_ids = connected_components(graph_p2, directed=False)
            else:
                n_c2 = unassigned_idx.size
                c2_ids = np.arange(unassigned_idx.size, dtype=np.int32)
            fl_arr[unassigned_idx] = current_label + c2_ids.astype(np.int64)
            current_label += int(n_c2)
        fl_arr_p1 = fl_arr
        face_labels_py = None
    else:
        face_labels_py = [-1] * num_faces
        areas_py = mesh.face_areas.tolist()
        normals_py = mesh.face_normals.tolist()
        adj = _build_face_graph(mesh)
        locally_planar_py = locally_planar_arr.tolist()
        # Seed order: largest faces first for stable plane/curved anchoring
        order_py: list[int] = np.argsort(-mesh.face_areas).tolist()

        # Pass 1: Grow strictly planar regions first on clean CAD meshes
        if not cfg.enable_denoising:
            for seed in order_py:
                if face_labels_py[seed] != -1 or not locally_planar_py[seed]:
                    continue

                snx, sny, snz = normals_py[seed]
                sa = areas_py[seed]
                nsx = snx * sa
                nsy = sny * sa
                nsz = snz * sa

                queue = deque([seed])
                region_faces = [seed]
                face_labels_py[seed] = current_label

                while queue:
                    u = queue.popleft()
                    nlen = math.sqrt(nsx * nsx + nsy * nsy + nsz * nsz) + 1e-12
                    mx = nsx / nlen
                    my = nsy / nlen
                    mz = nsz / nlen
                    for v, a_val, is_sharp in adj[u]:
                        if face_labels_py[v] != -1 or is_sharp or a_val > plane_rad:
                            continue
                        vnx, vny, vnz = normals_py[v]
                        if vnx * mx + vny * my + vnz * mz >= cos_plane_dev:
                            face_labels_py[v] = current_label
                            region_faces.append(v)
                            va = areas_py[v]
                            nsx += vnx * va
                            nsy += vny * va
                            nsz += vnz * va
                            queue.append(v)

                if _should_release_planar_region(
                    region_faces, adj, areas_py, grow_rad, loft_max_ang, total_area_all
                ):
                    for u in region_faces:
                        face_labels_py[u] = -1
                    continue
                current_label += 1

        # Pass 2: Grow remaining smooth curved regions (cylinders, cones, spheres)
        for seed in order_py:
            if face_labels_py[seed] != -1:
                continue
            queue = deque([seed])
            face_labels_py[seed] = current_label
            while queue:
                u = queue.popleft()
                for v, a_val, is_sharp in adj[u]:
                    if face_labels_py[v] != -1 or is_sharp:
                        continue
                    if a_val <= grow_rad:
                        face_labels_py[v] = current_label
                        queue.append(v)
            current_label += 1

    # Pass 3: Merge tiny noise/fragment regions into best neighbor across non-sharp (or closest normal) edge
    total_area = total_area_all
    min_area = total_area * cfg.min_region_area_ratio
    min_reg_faces = cfg.min_region_faces
    enable_denoising = cfg.enable_denoising

    # Build O(M) label -> face list & area index
    face_labels_arr = fl_arr_p1 if (face_labels_py is None and fl_arr_p1 is not None) else np.asarray(face_labels_py, dtype=np.int64)
    uniq_p3, inv_p3 = np.unique(face_labels_arr, return_inverse=True)
    counts_p3 = np.bincount(inv_p3, minlength=len(uniq_p3))
    areas_p3 = np.bincount(inv_p3, weights=mesh.face_areas, minlength=len(uniq_p3))
    has_tiny = bool(
        len(uniq_p3) > 1
        and np.any(
            (counts_p3 < min_reg_faces)
            | (enable_denoising & (areas_p3 < min_area))
        )
    )

    if has_tiny:
        if adj is None:
            adj = _build_face_graph(mesh)
        if face_labels_py is None:
            face_labels_py = face_labels_arr.tolist()
        if areas_py is None:
            areas_py = mesh.face_areas.tolist()
        label_faces: dict[int, list[int]] = defaultdict(list)
        label_areas: dict[int, float] = defaultdict(float)
        for fi, lbl_val in enumerate(face_labels_py):
            label_faces[lbl_val].append(fi)
            label_areas[lbl_val] += areas_py[fi]

        changed = True
        while changed:
            changed = False
            if len(label_faces) <= 1:
                break
            for lbl in list(label_faces.keys()):
                f_list = label_faces.get(lbl)
                if not f_list:
                    continue
                r_area = label_areas[lbl]
                if len(f_list) >= min_reg_faces and (r_area >= min_area or not enable_denoising):
                    continue
                neighbor_scores: dict[int, float] = defaultdict(float)
                for u in f_list:
                    for v, a_val, is_sharp in adj[u]:
                        if is_sharp and not enable_denoising:
                            continue
                        n_lbl = face_labels_py[v]
                        if n_lbl == lbl:
                            continue
                        ca = math.cos(a_val)
                        weight = (0.2 if is_sharp else 2.0) + (ca if ca > 0.0 else 0.0)
                        neighbor_scores[n_lbl] += weight
                if not neighbor_scores and len(f_list) == 1 and num_faces >= 100 and r_area < total_area * 0.005:
                    u0 = f_list[0]
                    for v, a_val, _is_sharp in adj[u0]:
                        n_lbl = face_labels_py[v]
                        if n_lbl == lbl or len(label_faces.get(n_lbl, ())) < 4:
                            continue
                        neighbor_scores[n_lbl] += 1.0 + math.cos(a_val)
                if neighbor_scores:
                    best_nb = max(neighbor_scores, key=neighbor_scores.__getitem__)
                    for u in f_list:
                        face_labels_py[u] = best_nb
                    label_faces[best_nb].extend(f_list)
                    label_areas[best_nb] += r_area
                    del label_faces[lbl]
                    del label_areas[lbl]
                    changed = True

        face_labels_arr = np.asarray(face_labels_py, dtype=np.int64)
        unique_labels, inv = np.unique(face_labels_arr, return_inverse=True)
    else:
        unique_labels, inv = uniq_p3, inv_p3

    face_labels = inv.astype(np.int64, copy=False)
    num_regions = len(unique_labels)

    # Build RAG in O(K) vectorized (only cross-region edges touch Python sets)
    rag: dict[int, set[int]] = {i: set() for i in range(num_regions)}
    if len(mesh.face_adjacency) > 0:
        r0 = face_labels[mesh.face_adjacency[:, 0]]
        r1 = face_labels[mesh.face_adjacency[:, 1]]
        diff_mask = r0 != r1
        if np.any(diff_mask):
            for a, b in zip(r0[diff_mask].tolist(), r1[diff_mask].tolist()):
                rag[a].add(b)
                rag[b].add(a)

    # Group face indices per region in O(M) instead of O(R * M) np.where scans
    sort_idx = np.argsort(face_labels, kind="mergesort")
    counts = np.bincount(face_labels, minlength=num_regions)
    splits = np.cumsum(counts)[:-1]
    grouped_faces = np.split(sort_idx, splits)

    # Build FaceRegion objects
    regions: list[FaceRegion] = []
    for rid in range(num_regions):
        f_idx = grouped_faces[rid]
        r_area = float(mesh.face_areas[f_idx].sum())
        w_normal = (mesh.face_normals[f_idx] * mesh.face_areas[f_idx, None]).sum(axis=0)
        n_norm = float(np.linalg.norm(w_normal))
        mean_normal = w_normal / n_norm if n_norm > 1e-12 else mesh.face_normals[f_idx[0]]
        loops = extract_boundary_loops(mesh, f_idx)
        regions.append(
            FaceRegion(
                region_id=rid,
                face_indices=f_idx,
                area=r_area,
                mean_normal=mean_normal,
                boundary_loops=loops,
                neighbor_ids=set(rag[rid]),
            )
        )

    if not cfg.enable_denoising and len(regions) <= 80:
        try:
            from .complex_topology import split_tangent_plane_cylinder_regions
            regions, rag, face_labels = split_tangent_plane_cylinder_regions(
                mesh, regions, rag, face_labels, cfg
            )
        except ImportError:
            pass
    return regions, rag, face_labels
