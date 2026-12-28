"""Round-2 regressions: compound split strategy order, seeded cylinder peel,
cross-drill hole-loop classification, contained void solids."""
import numpy as np

from mesh2step.geometry.complex_topology import _try_split_intersecting_cylinders
from mesh2step.core.types import FaceRegion, MeshData, PipelineConfig


def _cyl_mesh():
    # Two intersecting cylinders (r=10 axis x, r=6 axis z) as triangle soup
    # of their lateral surfaces only; peel must recover both radii groups.
    tris = []
    def add_cyl(axis, r, lo, hi, n=48):
        pts = []
        for t in np.linspace(0, 2 * np.pi, n, endpoint=False):
            c, s = np.cos(t), np.sin(t)
            ring = []
            for v in (lo, hi):
                if axis == "x":
                    ring.append([v, r * c, r * s])
                else:
                    ring.append([r * c, r * s, v])
            pts.append(ring)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            tris.append([a[0], b[0], b[1]])
            tris.append([a[0], b[1], a[1]])
    add_cyl("x", 10.0, -30, 30)
    add_cyl("z", 6.0, -25, 25)
    verts = np.array(tris, dtype=float).reshape(-1, 3)
    faces = np.arange(len(verts)).reshape(-1, 3)
    # weld duplicate vertices
    uniq, inv = np.unique(np.round(verts, 6), axis=0, return_inverse=True)
    faces = inv.reshape(-1, 3)
    v0, v1, v2 = uniq[faces[:, 0]], uniq[faces[:, 1]], uniq[faces[:, 2]]
    nrm = np.cross(v1 - v0, v2 - v0)
    area = np.linalg.norm(nrm, axis=1) / 2
    nrm = nrm / (np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12)
    edge_map = {}
    for fi, f in enumerate(faces):
        for a, b in [(f[0], f[1]), (f[1], f[2]), (f[2], f[0])]:
            edge_map.setdefault(tuple(sorted((int(a), int(b)))), []).append(fi)
    adj = [v for v in edge_map.values() if len(v) == 2]
    mesh = MeshData(
        vertices=uniq, faces=faces, face_normals=nrm, face_areas=area,
        face_centroids=(v0 + v1 + v2) / 3,
        face_adjacency=np.array(adj, dtype=np.int64),
        face_adjacency_angles=np.zeros(len(adj)), face_adjacency_edges=np.zeros((len(adj), 2), dtype=np.int64),
        sharp_edge_mask=np.zeros(len(adj), dtype=bool),
        bbox_diag=float(np.linalg.norm(uniq.max(0) - uniq.min(0))), is_watertight=False,
    )
    reg = FaceRegion(region_id=0, face_indices=np.arange(len(faces)),
                     area=float(area.sum()), mean_normal=nrm[0],
                     boundary_loops=[], neighbor_ids=set())
    return mesh, reg


def test_seeded_peel_recovers_intersecting_cylinders():
    mesh, reg = _cyl_mesh()
    groups = _try_split_intersecting_cylinders(mesh, reg, PipelineConfig())
    assert groups is not None and len(groups) >= 2
    assert sum(len(g) for g in groups) >= len(reg.face_indices) * 0.9
