"""Feature-edge-constrained region growing segmentation and RAG construction."""

from __future__ import annotations

from collections import defaultdict, deque

import numpy as np

from ..core.types import FaceRegion, MeshData, PipelineConfig


def _build_face_graph(mesh: MeshData) -> list[list[tuple[int, float, bool]]]:
    """Build per-face adjacency list: (neighbor_face, dihedral_angle_rad, is_sharp)."""
    num_faces = len(mesh.faces)
    adj: list[list[tuple[int, float, bool]]] = [[] for _ in range(num_faces)]
    for (f0, f1), ang, is_sharp in zip(
        mesh.face_adjacency, mesh.face_adjacency_angles, mesh.sharp_edge_mask
    ):
        a = float(ang)
        s = bool(is_sharp)
        adj[int(f0)].append((int(f1), a, s))
        adj[int(f1)].append((int(f0), a, s))
    return adj


def _is_locally_planar(face_idx: int, adj: list[list[tuple[int, float, bool]]], plane_rad: float) -> bool:
    """Check if a face has at least one smooth neighbor nearly coplanar with it."""
    smooth_neighbors = [ang for _, ang, is_sharp in adj[face_idx] if not is_sharp]
    if not smooth_neighbors:
        return True
    return all(ang <= plane_rad for ang in smooth_neighbors)


def extract_boundary_loops(mesh: MeshData, face_indices: np.ndarray) -> list[np.ndarray]:
    """Extract oriented closed vertex loops forming the boundary of a face region.

    Preserves triangle half-edge winding: outer boundary is CCW w.r.t. face normal,
    inner hole boundaries are CW.
    """
    edge_counts: dict[tuple[int, int], int] = defaultdict(int)
    directed_edges: set[tuple[int, int]] = set()

    for f_idx in face_indices:
        v0, v1, v2 = (int(mesh.faces[f_idx, 0]), int(mesh.faces[f_idx, 1]), int(mesh.faces[f_idx, 2]))
        for a, b in ((v0, v1), (v1, v2), (v2, v0)):
            key = (a, b) if a < b else (b, a)
            edge_counts[key] += 1
            directed_edges.add((a, b))

    # Boundary half-edges belong to exactly 1 face in the region
    next_map: dict[int, list[int]] = defaultdict(list)
    for a, b in directed_edges:
        key = (a, b) if a < b else (b, a)
        if edge_counts[key] == 1:
            next_map[a].append(b)

    visited_edges: set[tuple[int, int]] = set()
    loops: list[np.ndarray] = []

    for start_v, targets in list(next_map.items()):
        for first_next in targets:
            if (start_v, first_next) in visited_edges:
                continue
            loop = [start_v]
            prev_v, curr_v = start_v, first_next
            visited_edges.add((prev_v, curr_v))

            max_steps = len(directed_edges) + 5
            steps = 0
            while curr_v != start_v and steps < max_steps:
                steps += 1
                loop.append(curr_v)
                candidates = [nxt for nxt in next_map.get(curr_v, []) if (curr_v, nxt) not in visited_edges]
                if not candidates:
                    break
                if len(candidates) == 1:
                    nxt_v = candidates[0]
                else:
                    # Prefer continuing straightest if pinch vertex occurs
                    d_in = mesh.vertices[curr_v] - mesh.vertices[prev_v]
                    d_in_n = d_in / (np.linalg.norm(d_in) + 1e-12)
                    best_score = -2.0
                    nxt_v = candidates[0]
                    for cand in candidates:
                        d_out = mesh.vertices[cand] - mesh.vertices[curr_v]
                        d_out_n = d_out / (np.linalg.norm(d_out) + 1e-12)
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
    adj = _build_face_graph(mesh)

    plane_rad = np.deg2rad(cfg.plane_grow_angle_deg)
    grow_rad = np.deg2rad(cfg.normal_grow_angle_deg)

    face_labels = np.full(num_faces, -1, dtype=np.int64)
    # Seed order: largest faces first for stable plane/curved anchoring
    order = np.argsort(-mesh.face_areas)

    # Pass 1: Grow strictly planar regions first on clean CAD meshes (skip on noisy scans to avoid plane fragmentation)
    current_label = 0
    for seed in ([] if cfg.enable_denoising else order):
        seed = int(seed)
        if face_labels[seed] != -1:
            continue
        if not _is_locally_planar(seed, adj, plane_rad):
            continue

        seed_normal = mesh.face_normals[seed].copy()
        queue = deque([seed])
        region_faces = [seed]
        face_labels[seed] = current_label
        normal_sum = seed_normal * mesh.face_areas[seed]

        while queue:
            u = queue.popleft()
            mean_n = normal_sum / (np.linalg.norm(normal_sum) + 1e-12)
            for v, ang, is_sharp in adj[u]:
                if face_labels[v] != -1 or is_sharp:
                    continue
                if ang > plane_rad:
                    continue
                dev = float(np.arccos(np.clip(np.dot(mesh.face_normals[v], mean_n), -1.0, 1.0)))
                if dev <= plane_rad * 1.5:
                    face_labels[v] = current_label
                    region_faces.append(v)
                    normal_sum = normal_sum + mesh.face_normals[v] * mesh.face_areas[v]
                    queue.append(v)

        # Coarse-curved facet guard: a tiny <=4-face coplanar quad/strip whose boundary
        # meets neighbors smoothly (non-sharp, ang <= grow_rad) is a facet of a coarse
        # curved surface (e.g. 90-deg pipe elbow, torus, loft), NOT a true CAD plane.
        # Release it so Pass 2 grows the entire smooth curved surface as one region.
        if len(region_faces) <= 24:
            reg_set = set(region_faces)
            n_smooth_bnd = 0
            n_sharp_bnd = 0
            smooth_angs: list[float] = []
            for u in region_faces:
                for v, ang, is_sharp in adj[u]:
                    if v in reg_set:
                        continue
                    if is_sharp:
                        n_sharp_bnd += 1
                    elif ang <= grow_rad:
                        n_smooth_bnd += 1
                        smooth_angs.append(ang)
            is_tiny_curved_facet = len(region_faces) <= 4 and n_smooth_bnd >= 2 and n_smooth_bnd >= n_sharp_bnd
            is_loft_flat_island = (
                n_sharp_bnd <= 1
                and n_smooth_bnd >= 3
                and smooth_angs
                and max(smooth_angs) <= np.deg2rad(12.0)
            )
            if is_tiny_curved_facet or is_loft_flat_island:
                for u in region_faces:
                    face_labels[u] = -1
                continue
        current_label += 1

    # Pass 2: Grow remaining smooth curved regions (cylinders, cones, spheres)
    for seed in order:
        seed = int(seed)
        if face_labels[seed] != -1:
            continue
        queue = deque([seed])
        face_labels[seed] = current_label
        while queue:
            u = queue.popleft()
            for v, ang, is_sharp in adj[u]:
                if face_labels[v] != -1 or is_sharp:
                    continue
                if ang <= grow_rad:
                    face_labels[v] = current_label
                    queue.append(v)
        current_label += 1

    # Pass 3: Merge tiny noise/fragment regions into best neighbor across non-sharp (or closest normal) edge
    total_area = float(mesh.face_areas.sum())
    min_area = total_area * cfg.min_region_area_ratio

    # Build O(M) label -> face list index instead of repeated O(R*M) np.where scans
    label_faces: dict[int, list[int]] = defaultdict(list)
    for fi, lbl_val in enumerate(face_labels.tolist()):
        label_faces[lbl_val].append(fi)

    changed = True
    while changed:
        changed = False
        if len(label_faces) <= 1:
            break
        for lbl in list(label_faces.keys()):
            f_list = label_faces.get(lbl)
            if not f_list:
                continue
            r_area = float(mesh.face_areas[f_list].sum())
            # On large/multi-part CAD assemblies, never force-merge valid small CAD faces (e.g. pipe end rings,
            # thin plate side walls) just because total_area is huge; only merge tiny fragments across smooth edges!
            if len(f_list) >= cfg.min_region_faces and (r_area >= min_area or not cfg.enable_denoising):
                continue
            neighbor_scores: dict[int, float] = defaultdict(float)
            for u in f_list:
                for v, ang, is_sharp in adj[u]:
                    if is_sharp and not cfg.enable_denoising:
                        continue
                    n_lbl = int(face_labels[v])
                    if n_lbl == lbl:
                        continue
                    weight = (0.2 if is_sharp else 2.0) + max(0.0, float(np.cos(ang)))
                    neighbor_scores[n_lbl] += weight
            if neighbor_scores:
                best_nb = max(neighbor_scores, key=neighbor_scores.get)
                for u in f_list:
                    face_labels[u] = best_nb
                label_faces[best_nb].extend(f_list)
                del label_faces[lbl]
                changed = True

    # Re-index labels contiguously 0..R-1
    unique_labels = np.unique(face_labels)
    remap = {int(old): new for new, old in enumerate(unique_labels)}
    face_labels = np.asarray([remap[int(x)] for x in face_labels], dtype=np.int64)

    # Build RAG
    rag: dict[int, set[int]] = {i: set() for i in range(len(unique_labels))}
    for f0, f1 in mesh.face_adjacency:
        r0, r1 = int(face_labels[f0]), int(face_labels[f1])
        if r0 != r1:
            rag[r0].add(r1)
            rag[r1].add(r0)

    # Build FaceRegion objects
    regions: list[FaceRegion] = []
    for rid in range(len(unique_labels)):
        f_idx = np.where(face_labels == rid)[0]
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
