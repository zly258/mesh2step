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
        setattr(mesh, '_cached_face_graph', adj)
    except Exception:
        pass
    return adj


def _is_locally_planar(face_idx: int, adj: list[list[tuple[int, float, bool]]], plane_rad: float) -> bool:
    """Check if a face has at least one smooth neighbor nearly coplanar with it."""
    has_smooth = False
    for _, ang, is_sharp in adj[face_idx]:
        if not is_sharp:
            has_smooth = True
            if ang > plane_rad:
                return False
    return True if not has_smooth else True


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

    next_map: dict[int, list[int]] = defaultdict(list)
    for a, b in zip(bnd_a, bnd_b):
        next_map[a].append(b)

    visited_edges: set[tuple[int, int]] = set()
    loops: list[np.ndarray] = []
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

    adj = _build_face_graph(mesh)

    plane_rad = float(np.deg2rad(cfg.plane_grow_angle_deg))
    grow_rad = float(np.deg2rad(cfg.normal_grow_angle_deg))
    cos_plane_dev = math.cos(min(plane_rad * 1.5, math.pi))
    loft_max_ang = math.radians(12.0)

    # Plain Python lists avoid per-element numpy scalar boxing inside BFS hot loops
    face_labels_py: list[int] = [-1] * num_faces
    areas_py: list[float] = mesh.face_areas.tolist()
    normals_py = mesh.face_normals.tolist()

    total_area_all = float(mesh.face_areas.sum())
    # Seed order: largest faces first for stable plane/curved anchoring
    order_py: list[int] = np.argsort(-mesh.face_areas).tolist()

    # Pass 1: Grow strictly planar regions first on clean CAD meshes (skip on noisy scans to avoid plane fragmentation)
    current_label = 0
    if not cfg.enable_denoising:
        for seed in order_py:
            if face_labels_py[seed] != -1:
                continue
            if not _is_locally_planar(seed, adj, plane_rad):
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
                for v, ang, is_sharp in adj[u]:
                    if face_labels_py[v] != -1 or is_sharp or ang > plane_rad:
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

            # Coarse-curved & subdivided-curved facet guard: a small coplanar quad/strip
            # (<=4 faces on coarse meshes, or <=32 faces with small area on subdivided/dense
            # meshes) whose boundary meets neighbors smoothly (non-sharp, ang <= grow_rad)
            # is a facet of a curved surface (cylinder, elbow, torus, loft), NOT a CAD plane.
            # Release it so Pass 2 grows the entire smooth curved surface as one region.
            if len(region_faces) <= 32:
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
                if is_tiny_curved_facet or is_subdivided_curved_strip or is_loft_flat_island:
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
            for v, ang, is_sharp in adj[u]:
                if face_labels_py[v] != -1 or is_sharp:
                    continue
                if ang <= grow_rad:
                    face_labels_py[v] = current_label
                    queue.append(v)
        current_label += 1

    # Pass 3: Merge tiny noise/fragment regions into best neighbor across non-sharp (or closest normal) edge
    total_area = float(mesh.face_areas.sum())
    min_area = total_area * cfg.min_region_area_ratio
    min_reg_faces = cfg.min_region_faces
    enable_denoising = cfg.enable_denoising

    # Build O(M) label -> face list & area index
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
            # On large/multi-part CAD assemblies, never force-merge valid small CAD faces (e.g. pipe end rings,
            # thin plate side walls) just because total_area is huge; only merge tiny fragments across smooth edges!
            if len(f_list) >= min_reg_faces and (r_area >= min_area or not enable_denoising):
                continue
            neighbor_scores: dict[int, float] = defaultdict(float)
            for u in f_list:
                for v, ang, is_sharp in adj[u]:
                    if is_sharp and not enable_denoising:
                        continue
                    n_lbl = face_labels_py[v]
                    if n_lbl == lbl:
                        continue
                    ca = math.cos(ang)
                    weight = (0.2 if is_sharp else 2.0) + (ca if ca > 0.0 else 0.0)
                    neighbor_scores[n_lbl] += weight
            # On meshes with >=100 triangles, absorb isolated 1-triangle spike/noise fragments
            # (area < 0.5% of total) even if all 3 incident edges exceed sharp_angle_deg.
            if not neighbor_scores and len(f_list) == 1 and num_faces >= 100 and r_area < total_area * 0.005:
                u0 = f_list[0]
                for v, ang, _is_sharp in adj[u0]:
                    n_lbl = face_labels_py[v]
                    if n_lbl == lbl or len(label_faces.get(n_lbl, ())) < 4:
                        continue
                    neighbor_scores[n_lbl] += 1.0 + math.cos(ang)
            if neighbor_scores:
                best_nb = max(neighbor_scores, key=neighbor_scores.__getitem__)
                for u in f_list:
                    face_labels_py[u] = best_nb
                label_faces[best_nb].extend(f_list)
                label_areas[best_nb] += r_area
                del label_faces[lbl]
                del label_areas[lbl]
                changed = True

    # Re-index labels contiguously 0..R-1 in O(M)
    face_labels_arr = np.asarray(face_labels_py, dtype=np.int64)
    unique_labels, inv = np.unique(face_labels_arr, return_inverse=True)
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
