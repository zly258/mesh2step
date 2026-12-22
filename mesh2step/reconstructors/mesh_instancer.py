"""Phase 3 (v2.9): Mesh-level congruent component instancing engine for large assemblies.

Identifies physically disconnected mesh components via vertex Union-Find, computes
rigid-invariant geometric fingerprints, and clusters rigidly congruent instances
using PCA principal-frame sign enumeration + Kabsch SVD refinement + cKDTree
bidirectional error verification.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

import numpy as np
from scipy.spatial import ConvexHull, cKDTree

from ..core.occ_compat import gp_Trsf
from ..core.types import FaceRegion, MeshData

# Four right-handed sign combinations with det(diag(s)) == +1
_RH_SIGNS: tuple[tuple[float, float, float], ...] = (
    (1.0, 1.0, 1.0),
    (1.0, -1.0, -1.0),
    (-1.0, 1.0, -1.0),
    (-1.0, -1.0, 1.0),
)

# All 24 proper signed permutation matrices (octahedral rotation group) for
# triply-degenerate PCA eigenvalues (e.g., cubes, spheres, regular polyhedra).
_OCTAHEDRAL_PERMS: list[np.ndarray] = []
for _p in (
    (0, 1, 2),
    (0, 2, 1),
    (1, 0, 2),
    (1, 2, 0),
    (2, 0, 1),
    (2, 1, 0),
):
    _P = np.zeros((3, 3), dtype=np.float64)
    _P[0, _p[0]] = 1.0
    _P[1, _p[1]] = 1.0
    _P[2, _p[2]] = 1.0
    _p_det = float(np.linalg.det(_P))
    for _s0 in (1.0, -1.0):
        for _s1 in (1.0, -1.0):
            for _s2 in (1.0, -1.0):
                if _p_det * _s0 * _s1 * _s2 > 0.0:
                    _M = _P.copy()
                    _M[0] *= _s0
                    _M[1] *= _s1
                    _M[2] *= _s2
                    _OCTAHEDRAL_PERMS.append(_M)

_RH_SIGNS_ARR: np.ndarray = np.asarray(_RH_SIGNS, dtype=np.float64)
_OCTAHEDRAL_PERMS_ARR: np.ndarray = np.stack(_OCTAHEDRAL_PERMS, axis=0)


@dataclass
class ComponentPrototypeGroup:
    """A unique prototype component and all rigidly congruent component instances."""

    proto_comp_id: int
    region_ids: list[int]
    instances: list[tuple[int, np.ndarray, np.ndarray]]  # (comp_id, R_3x3, t_3)
    fingerprint: tuple[int, int, float, tuple[float, float, float]] | None = None
    max_errors_mm: list[float] = field(default_factory=list)


@dataclass
class _ComponentRecord:
    comp_id: int
    face_indices: np.ndarray
    vertices: np.ndarray  # (V_c, 3) float64
    sample_vertices: np.ndarray  # (<=2048, 3) float64 for fast ICP
    n_verts: int
    n_faces: int
    area: float
    sorted_obb_dims: tuple[float, float, float]
    centroid: np.ndarray  # (3,) float64
    evals: np.ndarray  # (3,) ascending
    evecs: np.ndarray  # (3, 3) right-handed columns
    region_ids: list[int]
    kdtree: cKDTree | None = None
    _axisym_ref: tuple[int, np.ndarray, float, float, np.ndarray] | None = None
    _axisym_ref_computed: bool = False

    @property
    def fingerprint(self) -> tuple[int, int, float, tuple[float, float, float]]:
        return (self.n_verts, self.n_faces, self.area, self.sorted_obb_dims)

    def get_tree(self) -> cKDTree:
        if self.kdtree is None:
            self.kdtree = cKDTree(self.vertices)
        return self.kdtree


def to_gp_trsf(R: np.ndarray, t: np.ndarray) -> gp_Trsf:
    """Convert a rigid transform (R_3x3, t_3) into an OpenCASCADE gp_Trsf.

    Polar-orthogonalizes ``R`` via SVD and enforces ``det(R) == +1`` so
    ``gp_Trsf.SetValues`` never rejects minor floating-point drift.
    """
    R_arr = np.asarray(R, dtype=np.float64)
    t_arr = np.asarray(t, dtype=np.float64).reshape(3)
    if R_arr.shape != (3, 3):
        raise ValueError(f"Expected R with shape (3, 3), got {R_arr.shape}")

    U, _, Vt = np.linalg.svd(R_arr)
    R_ortho = U @ Vt
    if np.linalg.det(R_ortho) < 0.0:
        U[:, -1] *= -1.0
        R_ortho = U @ Vt

    trsf = gp_Trsf()
    trsf.SetValues(
        float(R_ortho[0, 0]),
        float(R_ortho[0, 1]),
        float(R_ortho[0, 2]),
        float(t_arr[0]),
        float(R_ortho[1, 0]),
        float(R_ortho[1, 1]),
        float(R_ortho[1, 2]),
        float(t_arr[1]),
        float(R_ortho[2, 0]),
        float(R_ortho[2, 1]),
        float(R_ortho[2, 2]),
        float(t_arr[2]),
    )
    return trsf


def _extract_connected_components(mesh: MeshData) -> tuple[list[np.ndarray], np.ndarray]:
    """Partition mesh faces into physical connected components via vertex Union-Find."""
    num_verts = len(mesh.vertices)
    num_faces = len(mesh.faces)
    if num_faces == 0:
        return [], np.empty(0, dtype=np.int64)

    parent = list(range(num_verts))
    rank = [0] * num_verts

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra = find(a)
        rb = find(b)
        if ra == rb:
            return
        if rank[ra] < rank[rb]:
            parent[ra] = rb
        elif rank[ra] > rank[rb]:
            parent[rb] = ra
        else:
            parent[rb] = ra
            rank[ra] += 1

    for v0, v1, v2 in mesh.faces.tolist():
        union(v0, v1)
        union(v1, v2)

    root_to_faces: dict[int, list[int]] = {}
    first_verts = mesh.faces[:, 0].tolist()
    for fi, v0 in enumerate(first_verts):
        r = find(v0)
        bucket = root_to_faces.get(r)
        if bucket is None:
            root_to_faces[r] = [fi]
        else:
            bucket.append(fi)

    comp_face_lists: list[np.ndarray] = []
    face_to_comp = np.empty(num_faces, dtype=np.int64)
    for comp_id, flist in enumerate(root_to_faces.values()):
        farr = np.asarray(flist, dtype=np.int64)
        comp_face_lists.append(farr)
        face_to_comp[farr] = comp_id

    return comp_face_lists, face_to_comp


def _assign_regions_to_components(
    regions: Sequence[FaceRegion] | None,
    face_to_comp: np.ndarray,
    num_comps: int,
) -> list[list[int]]:
    """Map each FaceRegion to its owning connected component."""
    comp_regions: list[list[int]] = [[] for _ in range(num_comps)]
    if not regions or num_comps == 0:
        return comp_regions

    for reg in regions:
        fidx = np.asarray(reg.face_indices, dtype=np.int64)
        if len(fidx) == 0:
            continue
        comps = face_to_comp[fidx]
        first_c = int(comps[0])
        if np.all(comps == first_c):
            owner = first_c
        else:
            vals, counts = np.unique(comps, return_counts=True)
            owner = int(vals[int(np.argmax(counts))])
        comp_regions[owner].append(int(reg.region_id))

    return comp_regions


def _min_area_2d_obb_angle(pts_2d: np.ndarray) -> tuple[float, float, float]:
    """Return (theta, dim_u, dim_v) of the minimum-area 2D OBB for a 2D point set."""
    if len(pts_2d) < 3:
        span = pts_2d.max(axis=0) - pts_2d.min(axis=0)
        return 0.0, float(span[0]), float(span[1])

    try:
        hull = ConvexHull(pts_2d)
        hull_pts = pts_2d[hull.vertices]
    except Exception:
        span = pts_2d.max(axis=0) - pts_2d.min(axis=0)
        return 0.0, float(span[0]), float(span[1])

    edges = np.roll(hull_pts, -1, axis=0) - hull_pts
    angles = np.arctan2(edges[:, 1], edges[:, 0])

    c = np.cos(-angles)
    s = np.sin(-angles)
    hx = hull_pts[:, 0]
    hy = hull_pts[:, 1]
    rot_x = np.outer(c, hx) - np.outer(s, hy)
    rot_y = np.outer(s, hx) + np.outer(c, hy)
    du = rot_x.max(axis=1) - rot_x.min(axis=1)
    dv = rot_y.max(axis=1) - rot_y.min(axis=1)
    areas = du * dv
    best_i = int(np.argmin(areas))
    return float(angles[best_i]), float(du[best_i]), float(dv[best_i])


def _compute_surface_pca(
    mesh: MeshData,
    face_indices: np.ndarray,
    vertices: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, tuple[float, float, float]]:
    """Compute exact area-weighted surface centroid, PCA frame, area, and sorted OBB dims."""
    areas = mesh.face_areas[face_indices]
    total_area = float(np.sum(areas))

    if total_area > 1e-12:
        tris = mesh.vertices[mesh.faces[face_indices]]  # (F, 3, 3)
        a = tris[:, 0, :]
        b = tris[:, 1, :]
        c = tris[:, 2, :]
        m = (a + b + c) / 3.0

        w = areas / total_area  # (F,)
        centroid = np.einsum("f,fi->i", w, m)

        da = a - centroid
        db = b - centroid
        dc = c - centroid
        dm = m - centroid

        # Exact second-moment covariance of triangular mesh surface (triangulation-invariant)
        cov = (
            (
                np.einsum("f,fi,fj->ij", w, da, da)
                + np.einsum("f,fi,fj->ij", w, db, db)
                + np.einsum("f,fi,fj->ij", w, dc, dc)
            )
            / 12.0
            + 0.75 * np.einsum("f,fi,fj->ij", w, dm, dm)
        )
    else:
        centroid = vertices.mean(axis=0)
        centered = vertices - centroid
        cov = (centered.T @ centered) / max(len(vertices), 1)

    cov = 0.5 * (cov + cov.T)
    evals, evecs = np.linalg.eigh(cov)
    if np.linalg.det(evecs) < 0.0:
        evecs[:, 0] *= -1.0

    # Canonicalize OBB in degenerate 2D planes so square/rectangular prisms have
    # strictly rigid-invariant OBB dimensions regardless of arbitrary eigenvector roll.
    max_ev = max(float(evals[2]), 1e-12)
    rel_01 = abs(float(evals[1] - evals[0])) / max_ev
    rel_12 = abs(float(evals[2] - evals[1])) / max_ev

    centered_v = vertices - centroid
    proj = centered_v @ evecs

    if rel_01 < 0.02 and rel_12 >= 0.02:
        theta, du, dv = _min_area_2d_obb_angle(proj[:, :2])
        c_t, s_t = float(np.cos(theta)), float(np.sin(theta))
        e0_new = c_t * evecs[:, 0] + s_t * evecs[:, 1]
        e1_new = -s_t * evecs[:, 0] + c_t * evecs[:, 1]
        evecs[:, 0] = e0_new
        evecs[:, 1] = e1_new
        d2 = float(proj[:, 2].max() - proj[:, 2].min())
        dims = sorted((du, dv, d2))
    elif rel_12 < 0.02 and rel_01 >= 0.02:
        theta, du, dv = _min_area_2d_obb_angle(proj[:, 1:3])
        c_t, s_t = float(np.cos(theta)), float(np.sin(theta))
        e1_new = c_t * evecs[:, 1] + s_t * evecs[:, 2]
        e2_new = -s_t * evecs[:, 1] + c_t * evecs[:, 2]
        evecs[:, 1] = e1_new
        evecs[:, 2] = e2_new
        d0 = float(proj[:, 0].max() - proj[:, 0].min())
        dims = sorted((d0, du, dv))
    else:
        span = proj.max(axis=0) - proj.min(axis=0)
        dims = sorted((float(span[0]), float(span[1]), float(span[2])))

    if np.linalg.det(evecs) < 0.0:
        evecs[:, 0] *= -1.0

    return centroid, evals, evecs, total_area, (dims[0], dims[1], dims[2])


def compute_component_record_from_vf(
    comp_id: int,
    vertices: np.ndarray,
    faces: np.ndarray,
    region_ids: list[int] | None = None,
) -> _ComponentRecord:
    """Build a _ComponentRecord directly from (vertices, faces) without trimesh/MeshData overhead."""
    verts = np.ascontiguousarray(vertices, dtype=np.float64)
    f_idx = np.ascontiguousarray(faces, dtype=np.int64)
    n_faces = len(f_idx)
    f_arr = np.arange(n_faces, dtype=np.int64)

    a = verts[f_idx[:, 0]]
    b = verts[f_idx[:, 1]]
    c = verts[f_idx[:, 2]]
    e1 = b - a
    e2 = c - a
    cx = e1[:, 1] * e2[:, 2] - e1[:, 2] * e2[:, 1]
    cy = e1[:, 2] * e2[:, 0] - e1[:, 0] * e2[:, 2]
    cz = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    areas = 0.5 * np.sqrt(cx * cx + cy * cy + cz * cz)
    total_area = float(np.sum(areas))

    if total_area > 1e-12:
        m = (a + b + c) / 3.0
        w = areas / total_area
        centroid = np.einsum("f,fi->i", w, m)
        da = a - centroid
        db = b - centroid
        dc = c - centroid
        dm = m - centroid
        cov = (
            (
                np.einsum("f,fi,fj->ij", w, da, da)
                + np.einsum("f,fi,fj->ij", w, db, db)
                + np.einsum("f,fi,fj->ij", w, dc, dc)
            )
            / 12.0
            + 0.75 * np.einsum("f,fi,fj->ij", w, dm, dm)
        )
    else:
        centroid = verts.mean(axis=0)
        centered = verts - centroid
        cov = (centered.T @ centered) / max(len(verts), 1)

    cov = 0.5 * (cov + cov.T)
    evals, evecs = np.linalg.eigh(cov)
    if np.linalg.det(evecs) < 0.0:
        evecs[:, 0] *= -1.0

    max_ev = max(float(evals[2]), 1e-12)
    rel_01 = abs(float(evals[1] - evals[0])) / max_ev
    rel_12 = abs(float(evals[2] - evals[1])) / max_ev

    centered_v = verts - centroid
    proj = centered_v @ evecs

    if rel_01 < 0.02 and rel_12 >= 0.02:
        theta, du, dv = _min_area_2d_obb_angle(proj[:, :2])
        c_t, s_t = float(np.cos(theta)), float(np.sin(theta))
        e0_new = c_t * evecs[:, 0] + s_t * evecs[:, 1]
        e1_new = -s_t * evecs[:, 0] + c_t * evecs[:, 1]
        evecs[:, 0] = e0_new
        evecs[:, 1] = e1_new
        d2 = float(proj[:, 2].max() - proj[:, 2].min())
        dims = sorted((du, dv, d2))
    elif rel_12 < 0.02 and rel_01 >= 0.02:
        theta, du, dv = _min_area_2d_obb_angle(proj[:, 1:3])
        c_t, s_t = float(np.cos(theta)), float(np.sin(theta))
        e1_new = c_t * evecs[:, 1] + s_t * evecs[:, 2]
        e2_new = -s_t * evecs[:, 1] + c_t * evecs[:, 2]
        evecs[:, 1] = e1_new
        evecs[:, 2] = e2_new
        d0 = float(proj[:, 0].max() - proj[:, 0].min())
        dims = sorted((d0, du, dv))
    else:
        span = proj.max(axis=0) - proj.min(axis=0)
        dims = sorted((float(span[0]), float(span[1]), float(span[2])))

    if np.linalg.det(evecs) < 0.0:
        evecs[:, 0] *= -1.0

    if len(verts) > 2048:
        step = max(1, len(verts) // 2048)
        sample_v = np.ascontiguousarray(verts[::step][:2048], dtype=np.float64)
    else:
        sample_v = verts

    return _ComponentRecord(
        comp_id=comp_id,
        face_indices=f_arr,
        vertices=verts,
        sample_vertices=sample_v,
        n_verts=len(verts),
        n_faces=n_faces,
        area=total_area,
        sorted_obb_dims=(dims[0], dims[1], dims[2]),
        centroid=centroid,
        evals=evals,
        evecs=evecs,
        region_ids=list(region_ids) if region_ids is not None else [],
    )


def _fingerprints_compatible(
    rec_a: _ComponentRecord,
    rec_b: _ComponentRecord,
    tol_mm: float,
) -> bool:
    """Fast rigid-invariant prefilter on (n_verts, n_faces, area, sorted_obb_dims)."""
    max_nv = max(rec_a.n_verts, rec_b.n_verts)
    max_nf = max(rec_a.n_faces, rec_b.n_faces)
    if abs(rec_a.n_verts - rec_b.n_verts) > max(2, int(0.05 * max_nv)):
        return False
    if abs(rec_a.n_faces - rec_b.n_faces) > max(4, int(0.05 * max_nf)):
        return False

    max_area = max(rec_a.area, rec_b.area)
    area_tol = max(1.0, 0.02 * max_area, tol_mm * max(rec_a.sorted_obb_dims[2], 1.0) * 0.5)
    if abs(rec_a.area - rec_b.area) > area_tol:
        return False

    for da, db in zip(rec_a.sorted_obb_dims, rec_b.sorted_obb_dims):
        dim_tol = max(2.5 * tol_mm, 0.02 * max(da, db))
        if abs(da - db) > dim_tol:
            return False

    return True


def _rotation_from_axes(
    u_p: np.ndarray,
    r_p: np.ndarray,
    u_q: np.ndarray,
    r_q: np.ndarray,
) -> np.ndarray:
    """Build proper rotation R mapping right-handed frame (u_p, r_p, u_p x r_p) to (u_q, r_q, u_q x r_q)."""
    # Direct 3D cross products avoid NumPy 2.x np.cross / column_stack Python dispatch overhead
    F_p = np.empty((3, 3), dtype=np.float64)
    F_p[:, 0] = u_p
    F_p[:, 1] = r_p
    F_p[0, 2] = u_p[1] * r_p[2] - u_p[2] * r_p[1]
    F_p[1, 2] = u_p[2] * r_p[0] - u_p[0] * r_p[2]
    F_p[2, 2] = u_p[0] * r_p[1] - u_p[1] * r_p[0]

    F_q = np.empty((3, 3), dtype=np.float64)
    F_q[:, 0] = u_q
    F_q[:, 1] = r_q
    F_q[0, 2] = u_q[1] * r_q[2] - u_q[2] * r_q[1]
    F_q[1, 2] = u_q[2] * r_q[0] - u_q[0] * r_q[2]
    F_q[2, 2] = u_q[0] * r_q[1] - u_q[1] * r_q[0]
    return F_q @ F_p.T


def _rotations_from_axes_batch(
    u_p: np.ndarray,
    r_p: np.ndarray,
    u_q: np.ndarray,
    r_q_batch: np.ndarray,
) -> np.ndarray:
    """Vectorized batch rotation builder returning shape (K, 3, 3) for K roll directions r_q_batch (K, 3)."""
    k = len(r_q_batch)
    F_p_T = np.empty((3, 3), dtype=np.float64)
    F_p_T[0, :] = u_p
    F_p_T[1, :] = r_p
    F_p_T[2, 0] = u_p[1] * r_p[2] - u_p[2] * r_p[1]
    F_p_T[2, 1] = u_p[2] * r_p[0] - u_p[0] * r_p[2]
    F_p_T[2, 2] = u_p[0] * r_p[1] - u_p[1] * r_p[0]

    F_q = np.empty((k, 3, 3), dtype=np.float64)
    F_q[:, :, 0] = u_q[None, :]
    F_q[:, :, 1] = r_q_batch
    F_q[:, 0, 2] = u_q[1] * r_q_batch[:, 2] - u_q[2] * r_q_batch[:, 1]
    F_q[:, 1, 2] = u_q[2] * r_q_batch[:, 0] - u_q[0] * r_q_batch[:, 2]
    F_q[:, 2, 2] = u_q[0] * r_q_batch[:, 1] - u_q[1] * r_q_batch[:, 0]
    return F_q @ F_p_T


def _get_proto_axisym_ref(
    proto: _ComponentRecord,
    unique_idx: int,
) -> tuple[int, np.ndarray, float, float, np.ndarray] | None:
    """Lazily compute and cache the prototype's farthest off-axis roll reference vertex."""
    if proto._axisym_ref_computed:
        return proto._axisym_ref
    proto._axisym_ref_computed = True
    u_p = proto.evecs[:, unique_idx]
    dp = proto.vertices - proto.centroid
    proj_p = dp @ u_p
    perp_p = dp - proj_p[:, None] * u_p[None, :]
    r_p_sq = np.einsum("ij,ij->i", perp_p, perp_p)
    best_idx = int(np.argmax(r_p_sq))
    ref_r = float(np.sqrt(r_p_sq[best_idx]))
    if ref_r > 1e-4:
        ref_proj = float(proj_p[best_idx])
        ref_dir_p = perp_p[best_idx] / ref_r
        proto._axisym_ref = (unique_idx, u_p, ref_r, ref_proj, ref_dir_p)
    else:
        proto._axisym_ref = None
    return proto._axisym_ref


def _generate_primary_candidates(
    proto: _ComponentRecord,
    inst: _ComponentRecord,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Generate the 4 standard right-handed PCA principal-frame sign alignments."""
    V_p_T = proto.evecs.T
    V_q = inst.evecs
    c_p = proto.centroid
    c_q = inst.centroid

    # Vectorized (4, 3, 3) rotations and (4, 3) translations
    V_q_signed = V_q[None, :, :] * _RH_SIGNS_ARR[:, None, :]
    R_batch = V_q_signed @ V_p_T
    t_batch = c_q[None, :] - np.einsum("kij,j->ki", R_batch, c_p)
    return [(R_batch[k], t_batch[k]) for k in range(4)]


def _generate_degenerate_candidates(
    proto: _ComponentRecord,
    inst: _ComponentRecord,
    tol_mm: float,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Generate octahedral or axisymmetric roll candidates for degenerate PCA eigenvalues."""
    V_p = proto.evecs
    V_q = inst.evecs
    c_p = proto.centroid
    c_q = inst.centroid

    max_ev = max(float(proto.evals[2]), 1e-12)
    rel_01 = abs(float(proto.evals[1] - proto.evals[0])) / max_ev
    rel_12 = abs(float(proto.evals[2] - proto.evals[1])) / max_ev

    if rel_01 < 0.03 and rel_12 < 0.03:
        # Triply-degenerate (cube, sphere, etc.): vectorized 24 proper axis permutations
        R_batch = (V_q @ _OCTAHEDRAL_PERMS_ARR) @ V_p.T
        t_batch = c_q[None, :] - np.einsum("kij,j->ki", R_batch, c_p)
        return [(R_batch[k], t_batch[k]) for k in range(len(R_batch))]

    unique_idx: int | None = None
    if rel_01 < 0.03 and rel_12 >= 0.03:
        unique_idx = 2
    elif rel_12 < 0.03 and rel_01 >= 0.03:
        unique_idx = 0

    if unique_idx is None:
        return []

    ref = _get_proto_axisym_ref(proto, unique_idx)
    if ref is None:
        return []
    _, u_p, ref_r, ref_proj, ref_dir_p = ref

    u_q = V_q[:, unique_idx]
    dq = inst.vertices - c_q
    proj_q_base = dq @ u_q
    perp_q_base = dq - proj_q_base[:, None] * u_q[None, :]
    r_q_norms = np.sqrt(np.einsum("ij,ij->i", perp_q_base, perp_q_base))

    match_tol = max(2.0 * tol_mm, 0.02 * max(proto.sorted_obb_dims[2], 1.0))
    r_mask = (np.abs(r_q_norms - ref_r) <= match_tol) & (r_q_norms >= 1e-6)

    candidates: list[tuple[np.ndarray, np.ndarray]] = []
    for sign in (1.0, -1.0):
        u_q_s = u_q * sign
        proj_q = proj_q_base * sign
        match_indices = np.flatnonzero(r_mask & (np.abs(proj_q - ref_proj) <= match_tol))
        if len(match_indices) == 0:
            continue
        if len(match_indices) > 16:
            step = max(1, len(match_indices) // 16)
            match_indices = match_indices[::step][:16]
        r_q_dirs = perp_q_base[match_indices] / r_q_norms[match_indices, None]
        R_batch = _rotations_from_axes_batch(u_p, ref_dir_p, u_q_s, r_q_dirs)
        t_batch = c_q[None, :] - np.einsum("kij,j->ki", R_batch, c_p)
        for k in range(len(R_batch)):
            candidates.append((R_batch[k], t_batch[k]))

    return candidates


def _generate_candidate_transforms(
    proto: _ComponentRecord,
    inst: _ComponentRecord,
    tol_mm: float,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Enumerate 4 right-handed PCA sign alignments, plus degenerate-eigenvalue roll candidates."""
    candidates = _generate_primary_candidates(proto, inst)
    candidates.extend(_generate_degenerate_candidates(proto, inst, tol_mm))
    return candidates


def _kabsch_refine(
    P_sub: np.ndarray,
    Q_all: np.ndarray,
    tree_Q: cKDTree,
    R_init: np.ndarray,
    t_init: np.ndarray,
    max_iters: int = 12,
) -> tuple[np.ndarray, np.ndarray]:
    """Refine rigid transform (R, t) with iterative nearest-neighbor Kabsch SVD (det(R) == +1)."""
    R = R_init.copy()
    t = t_init.copy()
    c_p = P_sub.mean(axis=0)
    P_centered_T = (P_sub - c_p).T

    for _ in range(max_iters):
        P_cur = P_sub @ R.T + t[None, :]
        dists, idx = tree_Q.query(P_cur)
        if float(np.max(dists)) < 1e-6:
            break

        Q_match = Q_all[idx]
        c_q = Q_match.mean(axis=0)
        H = P_centered_T @ (Q_match - c_q)

        U, _, Vt = np.linalg.svd(H)
        R_new = Vt.T @ U.T
        if np.linalg.det(R_new) < 0.0:
            Vt[-1, :] *= -1.0
            R_new = Vt.T @ U.T
        t_new = c_q - R_new @ c_p

        dR = float(np.linalg.norm(R_new - R))
        dt = float(np.linalg.norm(t_new - t))
        R, t = R_new, t_new
        if dR < 1e-7 and dt < 1e-6:
            break

    return R, t


def _verify_bidirectional_error(
    proto: _ComponentRecord,
    inst: _ComponentRecord,
    R: np.ndarray,
    t: np.ndarray,
) -> float:
    """Return bidirectional maximum Hausdorff registration error (mm) using cKDTree."""
    tree_q = inst.get_tree()
    p_transformed = proto.vertices @ R.T + t[None, :]
    d_pq, _ = tree_q.query(p_transformed)
    err_pq = float(np.max(d_pq))

    tree_p = proto.get_tree()
    # Inverse rigid transform: R^T (q - t)
    q_inv = (inst.vertices - t[None, :]) @ R
    d_qp, _ = tree_p.query(q_inv)
    err_qp = float(np.max(d_qp))

    return max(err_pq, err_qp)


def _align_components(
    proto: _ComponentRecord,
    inst: _ComponentRecord,
    tol_mm: float,
) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Attempt rigid alignment from proto -> inst; return (R, t, max_err_mm) if <= tol_mm."""
    tree_q = inst.get_tree()
    P_sub = proto.sample_vertices
    scored: list[tuple[float, np.ndarray, np.ndarray]] = []

    # Stage 1: Test the 4 primary PCA sign alignments first and short-circuit on match
    primary = _generate_primary_candidates(proto, inst)
    for R0, t0 in primary:
        d0, _ = tree_q.query(P_sub @ R0.T + t0[None, :])
        max_d0 = float(np.max(d0))
        if max_d0 <= tol_mm * 0.5:
            R_ref, t_ref = _kabsch_refine(P_sub, inst.vertices, tree_q, R0, t0, max_iters=6)
            err = _verify_bidirectional_error(proto, inst, R_ref, t_ref)
            if err <= tol_mm:
                return R_ref, t_ref, err
        scored.append((float(np.mean(d0)), R0, t0))

    # Try refining the best primary candidate if already close before generating roll candidates
    scored.sort(key=lambda item: item[0])
    if scored and scored[0][0] <= tol_mm * 2.0:
        _, R0, t0 = scored[0]
        R_ref, t_ref = _kabsch_refine(P_sub, inst.vertices, tree_q, R0, t0, max_iters=12)
        err = _verify_bidirectional_error(proto, inst, R_ref, t_ref)
        if err <= tol_mm:
            return R_ref, t_ref, err

    # Stage 2: Enumerate degenerate-eigenvalue (octahedral / axisymmetric roll) candidates
    degenerate = _generate_degenerate_candidates(proto, inst, tol_mm)
    for R0, t0 in degenerate:
        d0, _ = tree_q.query(P_sub @ R0.T + t0[None, :])
        max_d0 = float(np.max(d0))
        if max_d0 <= tol_mm * 0.5:
            R_ref, t_ref = _kabsch_refine(P_sub, inst.vertices, tree_q, R0, t0, max_iters=6)
            err = _verify_bidirectional_error(proto, inst, R_ref, t_ref)
            if err <= tol_mm:
                return R_ref, t_ref, err
        scored.append((float(np.mean(d0)), R0, t0))

    scored.sort(key=lambda item: item[0])

    best_result: tuple[np.ndarray, np.ndarray, float] | None = None
    best_err = tol_mm + 1.0

    # Refine top candidates (all 4 standard flips + top axisymmetric candidates)
    for _, R0, t0 in scored[:8]:
        R_ref, t_ref = _kabsch_refine(P_sub, inst.vertices, tree_q, R0, t0, max_iters=12)
        err = _verify_bidirectional_error(proto, inst, R_ref, t_ref)
        if err <= tol_mm and err < best_err:
            best_err = err
            best_result = (R_ref, t_ref, err)
            if err < 1e-3:
                break

    return best_result


def find_mesh_component_instances(
    mesh: MeshData,
    regions: Sequence[FaceRegion],
    tol_mm: float = 0.5,
) -> list[ComponentPrototypeGroup]:
    """Cluster physically disconnected mesh components into rigidly congruent prototype groups.

    Args:
        mesh: Preprocessed triangle mesh (units in mm).
        regions: Segmented FaceRegion list from ``segment_mesh``.
        tol_mm: Maximum allowed bidirectional cKDTree registration error in mm.

    Returns:
        List of ``ComponentPrototypeGroup``, each containing ``proto_comp_id``,
        its ``region_ids``, and all matched ``(comp_id, R_3x3, t_3)`` instances
        (including the prototype itself with identity transform).
    """
    comp_face_lists, face_to_comp = _extract_connected_components(mesh)
    num_comps = len(comp_face_lists)
    if num_comps == 0:
        return []

    comp_regions = _assign_regions_to_components(regions, face_to_comp, num_comps)

    records: list[_ComponentRecord] = []
    for comp_id, f_arr in enumerate(comp_face_lists):
        v_ids = np.unique(mesh.faces[f_arr])
        verts = np.ascontiguousarray(mesh.vertices[v_ids], dtype=np.float64)
        if len(verts) > 2048:
            step = max(1, len(verts) // 2048)
            sample_verts = np.ascontiguousarray(verts[::step][:2048], dtype=np.float64)
        else:
            sample_verts = verts

        centroid, evals, evecs, area, sorted_obb_dims = _compute_surface_pca(mesh, f_arr, verts)
        records.append(
            _ComponentRecord(
                comp_id=comp_id,
                face_indices=f_arr,
                vertices=verts,
                sample_vertices=sample_verts,
                n_verts=len(verts),
                n_faces=len(f_arr),
                area=area,
                sorted_obb_dims=sorted_obb_dims,
                centroid=centroid,
                evals=evals,
                evecs=evecs,
                region_ids=comp_regions[comp_id],
            )
        )

    # Sort by area descending so bucket-based neighbor search only checks nearby areas
    order = sorted(range(num_comps), key=lambda idx: records[idx].area, reverse=True)
    assigned = [False] * num_comps
    groups: list[ComponentPrototypeGroup] = []

    I3 = np.eye(3, dtype=np.float64)
    Z3 = np.zeros(3, dtype=np.float64)

    for pos_i, i in enumerate(order):
        if assigned[i]:
            continue
        proto = records[i]
        assigned[i] = True
        instances: list[tuple[int, np.ndarray, np.ndarray]] = [(proto.comp_id, I3.copy(), Z3.copy())]
        errors: list[float] = [0.0]

        max_area_diff_cutoff = max(
            1.0,
            0.02 * proto.area,
            tol_mm * max(proto.sorted_obb_dims[2], 1.0) * 0.5,
        )

        for pos_j in range(pos_i + 1, num_comps):
            j = order[pos_j]
            if assigned[j]:
                continue
            inst = records[j]
            # Early exit since order is sorted descending by area
            if proto.area - inst.area > max_area_diff_cutoff:
                break
            if not _fingerprints_compatible(proto, inst, tol_mm):
                continue

            aligned = _align_components(proto, inst, tol_mm)
            if aligned is not None:
                R, t, err = aligned
                assigned[j] = True
                instances.append((inst.comp_id, R, t))
                errors.append(err)

        groups.append(
            ComponentPrototypeGroup(
                proto_comp_id=proto.comp_id,
                region_ids=list(proto.region_ids),
                instances=instances,
                fingerprint=proto.fingerprint,
                max_errors_mm=errors,
            )
        )

    # Preserve deterministic ordering by proto_comp_id
    groups.sort(key=lambda g: g.proto_comp_id)
    return groups
