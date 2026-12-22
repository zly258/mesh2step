"""Feature-preserving bilateral mesh denoising and hole filling for noisy 3D scans."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import trimesh


def fill_mesh_holes(mesh: trimesh.Trimesh, max_loop_len: int = 64) -> int:
    """Close open boundary loops in a scanned mesh via trimesh + deterministic boundary-loop capping."""
    if mesh.is_watertight:
        return 0
    before = len(mesh.faces)
    try:
        trimesh.repair.fill_holes(mesh)
    except Exception:
        pass
    if mesh.is_watertight:
        return max(0, len(mesh.faces) - before)

    # Deterministic half-edge boundary loop extraction & fan/triangle capping
    from collections import defaultdict

    faces = np.asarray(mesh.faces, dtype=np.int64)
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    edge_counts: dict[tuple[int, int], int] = defaultdict(int)
    directed: list[tuple[int, int]] = []
    for v0, v1, v2 in faces:
        for a, b in ((int(v0), int(v1)), (int(v1), int(v2)), (int(v2), int(v0))):
            key = (a, b) if a < b else (b, a)
            edge_counts[key] += 1
            directed.append((a, b))

    # For an open hole, the hole boundary runs opposite to existing triangle half-edges (b -> a)
    next_map: dict[int, list[int]] = defaultdict(list)
    for a, b in directed:
        key = (a, b) if a < b else (b, a)
        if edge_counts[key] == 1:
            next_map[b].append(a)

    visited: set[tuple[int, int]] = set()
    new_faces: list[list[int]] = []
    extra_verts: list[np.ndarray] = []
    base_v_count = len(verts)

    for start_v, targets in list(next_map.items()):
        for first_next in targets:
            if (start_v, first_next) in visited:
                continue
            loop = [start_v]
            curr = first_next
            visited.add((start_v, curr))
            steps = 0
            while curr != start_v and steps <= max_loop_len:
                steps += 1
                loop.append(curr)
                cands = [n for n in next_map.get(curr, []) if (curr, n) not in visited]
                if not cands:
                    break
                nxt = cands[0]
                visited.add((curr, nxt))
                curr = nxt
            if curr == start_v and 3 <= len(loop) <= max_loop_len:
                if len(loop) == 3:
                    new_faces.append([loop[0], loop[1], loop[2]])
                elif len(loop) == 4:
                    new_faces.append([loop[0], loop[1], loop[2]])
                    new_faces.append([loop[0], loop[2], loop[3]])
                else:
                    c_idx = base_v_count + len(extra_verts)
                    extra_verts.append(verts[loop].mean(axis=0))
                    for k in range(len(loop)):
                        new_faces.append([c_idx, loop[k], loop[(k + 1) % len(loop)]])

    if new_faces:
        if extra_verts:
            verts = np.vstack([verts, np.asarray(extra_verts, dtype=np.float64)])
        faces = np.vstack([faces, np.asarray(new_faces, dtype=np.int64)])
        mesh.vertices = verts
        mesh.faces = faces
        try:
            trimesh.repair.fix_winding(mesh)
            trimesh.repair.fix_normals(mesh)
        except Exception:
            pass

    return max(0, len(mesh.faces) - before)


def bilateral_denoise_mesh(
    mesh: trimesh.Trimesh,
    iterations: int = 4,
    sigma_s_factor: float = 1.5,
    sigma_r_deg: float = 20.0,
    vertex_iterations: int = 3,
) -> trimesh.Trimesh:
    """Feature-preserving bilateral normal filtering + least-squares vertex update.

    Smooths Gaussian scan noise on planar and curved surfaces while preserving
    sharp edges and creases (Zheng et al. / Sun et al. formulation).
    """
    if iterations <= 0 or len(mesh.faces) == 0:
        return mesh

    vertices = np.asarray(mesh.vertices, dtype=np.float64).copy()
    faces = np.asarray(mesh.faces, dtype=np.int64)
    adj = np.asarray(mesh.face_adjacency, dtype=np.int64)
    if len(adj) == 0:
        return mesh

    # Build symmetric adjacency arrays for vectorized bilateral weighting
    src = np.concatenate([adj[:, 0], adj[:, 1]])
    dst = np.concatenate([adj[:, 1], adj[:, 0]])

    # Compute mean edge length to scale spatial sigma_s automatically
    edges_unique = mesh.edges_unique
    mean_edge = float(
        np.mean(np.linalg.norm(vertices[edges_unique[:, 1]] - vertices[edges_unique[:, 0]], axis=1))
    )
    sigma_s = max(1e-6, mean_edge * sigma_s_factor)
    sigma_r = float(np.sin(np.deg2rad(sigma_r_deg)))

    # Initial face normals & centroids
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    normals = cross / (2.0 * areas[:, None] + 1e-12)
    centroids = (v0 + v1 + v2) / 3.0

    # Step 1: Iterative bilateral face normal filtering
    filtered_n = normals.copy()
    for _ in range(iterations):
        dc = centroids[src] - centroids[dst]
        dist_sq = np.einsum("ij,ij->i", dc, dc)
        dn = filtered_n[src] - filtered_n[dst]
        norm_sq = np.einsum("ij,ij->i", dn, dn)

        w_s = np.exp(-0.5 * dist_sq / (sigma_s * sigma_s))
        w_r = np.exp(-0.5 * norm_sq / (sigma_r * sigma_r + 1e-12))
        w = areas[dst] * w_s * w_r

        # Accumulate weighted normals per face (including self weight)
        new_n = filtered_n * areas[:, None]
        np.add.at(new_n, src, filtered_n[dst] * w[:, None])
        lens = np.linalg.norm(new_n, axis=1, keepdims=True)
        filtered_n = new_n / np.where(lens < 1e-12, 1.0, lens)

    # Step 2: Update vertices to align triangles with filtered normals
    num_verts = len(vertices)
    # Precompute vertex-to-face incidence counts
    v_counts = np.zeros(num_verts, dtype=np.float64)
    np.add.at(v_counts, faces[:, 0], 1.0)
    np.add.at(v_counts, faces[:, 1], 1.0)
    np.add.at(v_counts, faces[:, 2], 1.0)
    v_counts = np.maximum(v_counts, 1.0)

    for _ in range(vertex_iterations):
        centroids = (vertices[faces[:, 0]] + vertices[faces[:, 1]] + vertices[faces[:, 2]]) / 3.0
        delta = np.zeros_like(vertices)
        for corner in range(3):
            vi = faces[:, corner]
            diff = centroids - vertices[vi]
            proj = np.einsum("ij,ij->i", diff, filtered_n)[:, None] * filtered_n
            np.add.at(delta, vi, proj)
        vertices = vertices + 0.5 * (delta / v_counts[:, None])

    cleaned = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    return cleaned


# ---------------------------------------------------------------------------
# Outlier spike removal (moved from qa_report into io.denoising)
# ---------------------------------------------------------------------------

def _build_mesh_topology(
    num_verts: int, faces: np.ndarray
) -> tuple[list[list[int]], list[list[int]], dict[tuple[int, int], list[int]]]:
    """Build 1-ring vertex neighbors, vertex->faces, and undirected edge->faces maps."""
    v_neighbors_sets: list[set[int]] = [set() for _ in range(num_verts)]
    v_faces: list[list[int]] = [[] for _ in range(num_verts)]
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)

    for fi, (a, b, c) in enumerate(faces):
        ia, ib, ic = int(a), int(b), int(c)
        v_neighbors_sets[ia].update((ib, ic))
        v_neighbors_sets[ib].update((ia, ic))
        v_neighbors_sets[ic].update((ia, ib))
        v_faces[ia].append(fi)
        v_faces[ib].append(fi)
        v_faces[ic].append(fi)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            edge_faces[key].append(fi)

    v_neighbors = [sorted(s) for s in v_neighbors_sets]
    return v_neighbors, v_faces, edge_faces


def _compute_face_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Compute unit face normals for all triangles."""
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(cross, axis=1, keepdims=True)
    return cross / np.where(norms < 1e-12, 1.0, norms)


def remove_outlier_spikes(
    mesh: trimesh.Trimesh,
    mad_thresh: float = 4.5,
    iterations: int = 2,
) -> tuple[trimesh.Trimesh, int]:
    """Detect and repair isolated 3D scan outlier spikes while protecting sharp CAD edges/corners.

    For each vertex i, computes distance d_i to its 1-ring neighbor centroid and global MAD.
    Vertices exceeding ``median + mad_thresh * MAD`` that are local peaks among spike
    candidates (1-ring NMS) and exhibit isolated normal discontinuity across their 1-ring
    perimeter (distinguishing scan spikes from true sharp edges/corners where incident faces
    remain coplanar with exterior neighbors and exterior rings span multiple planes) are
    projected back onto their 1-ring local plane.

    Returns:
        (repaired_mesh, num_repaired_vertices)
    """
    vertices = np.asarray(mesh.vertices, dtype=np.float64).copy()
    faces = np.asarray(mesh.faces, dtype=np.int64).copy()
    num_verts = len(vertices)
    if num_verts < 4 or len(faces) == 0 or iterations <= 0:
        return trimesh.Trimesh(vertices=vertices, faces=faces, process=False), 0

    bbox_diag = float(np.linalg.norm(vertices.max(axis=0) - vertices.min(axis=0)))
    if bbox_diag < 1e-12:
        return trimesh.Trimesh(vertices=vertices, faces=faces, process=False), 0

    v_neighbors, v_faces, edge_faces = _build_mesh_topology(num_verts, faces)
    repaired_set: set[int] = set()

    for _ in range(iterations):
        face_normals = _compute_face_normals(vertices, faces)

        # 1. Compute 1-ring centroid and distance d_i for every vertex
        centroids = np.copy(vertices)
        d_vals = np.zeros(num_verts, dtype=np.float64)
        valid_mask = np.zeros(num_verts, dtype=bool)

        for i in range(num_verts):
            nbrs = v_neighbors[i]
            if len(nbrs) < 3:
                continue
            c = vertices[nbrs].mean(axis=0)
            centroids[i] = c
            d_vals[i] = float(np.linalg.norm(vertices[i] - c))
            valid_mask[i] = True

        valid_d = d_vals[valid_mask]
        if len(valid_d) < 4:
            break

        med = float(np.median(valid_d))
        mad = float(np.median(np.abs(valid_d - med)))
        # Guard against zero MAD on perfectly regular planar grids
        effective_mad = max(mad, 1e-4 * bbox_diag)
        dist_cutoff = med + mad_thresh * effective_mad

        cand_mask = valid_mask & (d_vals > dist_cutoff)
        # On anisotropic meshes (e.g. long cylinder strips + fine caps), raw 1-ring
        # centroid distance has a huge MAD that masks isolated normal-direction spikes.
        # Supplement with an orthogonal displacement check against the 1-ring vertex-normal.
        if mad > 0.25 * max(med, 1e-12):
            h_vals = np.zeros(num_verts, dtype=np.float64)
            for i in range(num_verts):
                if not valid_mask[i]:
                    continue
                inc_f = v_faces[i]
                if len(inc_f) < 3:
                    continue
                vn = face_normals[inc_f].mean(axis=0)
                vnn = float(np.linalg.norm(vn))
                if vnn > 1e-9:
                    h_vals[i] = abs(float(np.dot(vertices[i] - centroids[i], vn / vnn)))
            valid_h = h_vals[valid_mask]
            if len(valid_h) >= 4:
                h_med = float(np.median(valid_h))
                h_mad = float(np.median(np.abs(valid_h - h_med)))
                h_eff_mad = max(h_mad, 1e-4 * bbox_diag)
                h_cutoff = h_med + mad_thresh * h_eff_mad
                cand_mask = cand_mask | (valid_mask & (h_vals > h_cutoff))

        candidates = np.where(cand_mask)[0]
        if len(candidates) == 0:
            break

        # 2. First filter candidates by 1-ring perimeter normal discontinuity & exterior coherence
        spike_candidates: dict[int, np.ndarray] = {}

        for vi in candidates:
            i = int(vi)
            inc_faces = v_faces[i]
            if len(inc_faces) < 3:
                continue

            perim_angles_deg: list[float] = []
            ext_normals: list[np.ndarray] = []

            for fi in inc_faces:
                tri = faces[fi]
                opp = [int(v) for v in tri if int(v) != i]
                if len(opp) != 2:
                    continue
                key = (opp[0], opp[1]) if opp[0] < opp[1] else (opp[1], opp[0])
                adj_fs = edge_faces.get(key, [])
                for fj in adj_fs:
                    if fj != fi:
                        dot = float(np.clip(np.dot(face_normals[fi], face_normals[fj]), -1.0, 1.0))
                        perim_angles_deg.append(float(np.rad2deg(np.arccos(dot))))
                        ext_normals.append(face_normals[fj])

            if len(perim_angles_deg) < 2:
                continue

            ang_arr = np.asarray(perim_angles_deg, dtype=np.float64)
            med_perim_ang = float(np.median(ang_arr))
            frac_tilted = float(np.mean(ang_arr > 4.0))

            # Protect sharp edges/corners and non-spike 1-ring neighbors of a spike
            if med_perim_ang < 8.0 or frac_tilted < 0.65:
                continue

            # Exterior ring normal coherence: smooth/planar surrounds have coherence > 0.80,
            # while 90-deg sharp edges (~0.707) and 90-deg corners (~0.577) are protected.
            ext_arr = np.asarray(ext_normals, dtype=np.float64)
            ext_coherence = float(np.linalg.norm(ext_arr.mean(axis=0)))
            if ext_coherence < 0.80:
                continue

            # 3. Compute 1-ring local plane via PCA (with exterior-normal fallback if degenerate)
            nbrs = v_neighbors[i]
            nbr_pts = vertices[nbrs]
            c = centroids[i]
            rel_nbrs = nbr_pts - c
            _, _s_vals, vt = np.linalg.svd(rel_nbrs, full_matrices=False)
            plane_n = vt[-1]
            n_norm = float(np.linalg.norm(plane_n))
            if n_norm < 1e-12:
                plane_n = ext_arr.mean(axis=0)
                plane_n /= float(np.linalg.norm(plane_n)) + 1e-12
            else:
                plane_n = plane_n / n_norm

            # Verify the vertex actually juts out of the 1-ring local plane
            diff = vertices[i] - c
            signed_h = float(np.dot(diff, plane_n))
            if abs(signed_h) < 1e-4 * bbox_diag:
                continue

            # Project vertex orthogonally onto the 1-ring local plane
            proj = vertices[i] - signed_h * plane_n

            # If the projected point drifted far outside the 1-ring radius (oblique spike), pull to centroid
            nbr_radii = np.linalg.norm(rel_nbrs, axis=1)
            max_nbr_r = float(np.max(nbr_radii)) if len(nbr_radii) > 0 else 0.0
            if max_nbr_r > 1e-12 and float(np.linalg.norm(proj - c)) > 1.5 * max_nbr_r:
                proj = c

            spike_candidates[i] = proj

        if not spike_candidates:
            break

        # 4. 1-ring Non-Maximum Suppression among spike candidates:
        # prevents flat vertices sitting between two spikes from being pulled off-plane
        # before the actual spike peaks are flattened (any true adjacent spike is caught next iter).
        updates: dict[int, np.ndarray] = {}
        for i, proj in spike_candidates.items():
            if any((j in spike_candidates) and (d_vals[j] > d_vals[i]) for j in v_neighbors[i]):
                continue
            updates[i] = proj

        if not updates:
            break

        for idx, new_pos in updates.items():
            vertices[idx] = new_pos
            repaired_set.add(idx)

    cleaned = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    try:
        trimesh.repair.fix_normals(cleaned)
    except Exception:
        pass
    return cleaned, len(repaired_set)
