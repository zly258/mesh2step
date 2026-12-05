"""Rotation- and scale-invariant 48-D graph-neighborhood geometric features per triangle face."""

from __future__ import annotations

import numpy as np

from ..core.types import MeshData, PrimitiveType

CLASS_NAMES: tuple[str, ...] = (
    PrimitiveType.PLANE.value,
    PrimitiveType.CYLINDER.value,
    PrimitiveType.CONE.value,
    PrimitiveType.SPHERE.value,
    PrimitiveType.TORUS.value,
    PrimitiveType.FILLET.value,
    PrimitiveType.FREEFORM.value,
)
CLASS_TO_ID: dict[str, int] = {name: i for i, name in enumerate(CLASS_NAMES)}
BASE_FEATURE_DIM: int = 16
FEATURE_DIM: int = 48


def extract_face_features(mesh: MeshData) -> np.ndarray:
    """Extract a (M, 48) float32 graph-neighborhood geometric descriptor for every triangle face.

    Base 16-D features per face are invariant to rigid 3D translation/rotation and global scale:
      0..3:   1-ring dihedral angles (min, mean, max, std) in radians
      4..6:   2-ring dihedral angles (mean, max, std) in radians
      7..8:   1-ring sharp edge ratio (>=28 deg) and flat edge ratio (<0.5 deg)
      9..10:  2-ring sharp edge ratio and flat edge ratio
      11..13: Sorted eigenvalues (l0 <= l1 <= l2) of local 2-ring face-normal covariance
      14:     log10(face_area / total_area + 1e-8)
      15:     local mean centroid distance / bbox_diag (distinguishes narrow fillet bands)

    1-ring smooth-neighborhood message passing (never crossing sharp edges >= 28 deg)
    concatenates [self_16d, mean_neighbor_16d, max_neighbor_16d] -> 48-D.
    """
    num_faces = len(mesh.faces)
    if num_faces == 0:
        return np.zeros((0, FEATURE_DIM), dtype=np.float32)

    base_feats = np.zeros((num_faces, BASE_FEATURE_DIM), dtype=np.float32)

    # Build 1-ring adjacency lists with dihedral angles
    adj_nb: list[list[int]] = [[] for _ in range(num_faces)]
    adj_ang: list[list[float]] = [[] for _ in range(num_faces)]
    for (f0, f1), ang in zip(mesh.face_adjacency, mesh.face_adjacency_angles):
        a = float(ang)
        i0, i1 = int(f0), int(f1)
        adj_nb[i0].append(i1)
        adj_ang[i0].append(a)
        adj_nb[i1].append(i0)
        adj_ang[i1].append(a)

    sharp_rad = np.deg2rad(28.0)
    flat_rad = np.deg2rad(0.5)
    total_area = float(mesh.face_areas.sum()) + 1e-12
    diag = max(float(mesh.bbox_diag), 1e-6)
    normals = mesh.face_normals
    centroids = mesh.face_centroids

    smooth_adj: list[list[int]] = [[] for _ in range(num_faces)]

    for i in range(num_faces):
        nbs1 = adj_nb[i]
        angs1 = adj_ang[i]
        if angs1:
            a1 = np.asarray(angs1, dtype=np.float64)
            base_feats[i, 0] = float(a1.min())
            base_feats[i, 1] = float(a1.mean())
            base_feats[i, 2] = float(a1.max())
            base_feats[i, 3] = float(a1.std())
            base_feats[i, 7] = float(np.mean(a1 >= sharp_rad))
            base_feats[i, 8] = float(np.mean(a1 <= flat_rad))
            c_dist = np.linalg.norm(centroids[nbs1] - centroids[i], axis=1)
            base_feats[i, 15] = float(c_dist.mean() / diag)

        # Gather smooth 1-ring & 2-ring neighborhood (do not cross sharp boundaries)
        ring2_faces = {i}
        ring2_angs: list[float] = []
        s_nbs = smooth_adj[i]
        for nb, ang in zip(nbs1, angs1):
            ring2_angs.append(ang)
            if ang < sharp_rad:
                s_nbs.append(nb)
                ring2_faces.add(nb)
                for nb2, ang2 in zip(adj_nb[nb], adj_ang[nb]):
                    ring2_angs.append(ang2)
                    if ang2 < sharp_rad:
                        ring2_faces.add(nb2)

        if ring2_angs:
            a2 = np.asarray(ring2_angs, dtype=np.float64)
            base_feats[i, 4] = float(a2.mean())
            base_feats[i, 5] = float(a2.max())
            base_feats[i, 6] = float(a2.std())
            base_feats[i, 9] = float(np.mean(a2 >= sharp_rad))
            base_feats[i, 10] = float(np.mean(a2 <= flat_rad))

        # Local normal covariance eigenvalues (highly discriminative for plane vs cyl/cone vs sphere/torus)
        loc_idx = list(ring2_faces)
        loc_n = normals[loc_idx]
        if len(loc_n) >= 2:
            cov = (loc_n.T @ loc_n) / float(len(loc_n))
            eigs = np.linalg.eigvalsh(cov)
            base_feats[i, 11] = float(max(0.0, eigs[0]))
            base_feats[i, 12] = float(max(0.0, eigs[1]))
            base_feats[i, 13] = float(max(0.0, eigs[2]))
        else:
            base_feats[i, 13] = 1.0

        base_feats[i, 14] = float(np.log10(float(mesh.face_areas[i]) / total_area + 1e-8))

    # 1-ring smooth neighborhood message passing: [self_16d, mean_nb_16d, max_nb_16d]
    feats = np.empty((num_faces, FEATURE_DIM), dtype=np.float32)
    feats[:, :BASE_FEATURE_DIM] = base_feats
    for i in range(num_faces):
        s_nbs = smooth_adj[i]
        if s_nbs:
            nb_vals = base_feats[s_nbs]
            feats[i, BASE_FEATURE_DIM : 2 * BASE_FEATURE_DIM] = nb_vals.mean(axis=0)
            feats[i, 2 * BASE_FEATURE_DIM :] = nb_vals.max(axis=0)
        else:
            feats[i, BASE_FEATURE_DIM : 2 * BASE_FEATURE_DIM] = base_feats[i]
            feats[i, 2 * BASE_FEATURE_DIM :] = base_feats[i]

    return feats
