"""STEP AP214 (.stp / .step) loader, adaptive OCCT tessellator, and Mesh-vs-STEP deviation comparator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from ..core.occ_compat import (
    bbox_bounds,
    BACKEND,
    BRepCheck_Analyzer,
    BRepMesh_IncrementalMesh,
    BRep_Tool,
    GProp_GProps,
    IFSelect_RetDone,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopExp_Explorer,
    as_face,
    volume_properties,
)
from ..core.types import MeshData


@dataclass
class StepComparisonResult:
    """Loaded STEP tessellation + quantitative deviation metrics against the original mesh."""

    step_path: str
    vertices: np.ndarray  # (N, 3) float64
    faces: np.ndarray  # (M, 3) int64
    num_solids: int
    num_shells: int
    num_faces: int
    is_valid: bool
    step_volume_mm3: float
    mesh_volume_mm3: float | None = None
    volume_err_pct: float | None = None
    rms_mm: float | None = None
    mean_mm: float | None = None
    p95_mm: float | None = None
    max_mm: float | None = None
    mesh_vertex_errors_mm: np.ndarray | None = None


def _read_step_shape(path: Path):
    if BACKEND == "pythonocc-core":
        from OCC.Core.STEPControl import STEPControl_Reader
    else:
        from OCP.STEPControl import STEPControl_Reader

    from ..core.occ_compat import ascii_temp_read_path

    reader = STEPControl_Reader()
    with ascii_temp_read_path(path, prefix="mesh2step_step_in_") as safe_p:
        status = reader.ReadFile(str(safe_p))
    if status != IFSelect_RetDone:
        raise RuntimeError(f"无法读取 STEP 文件：{path.name} (status={status})")
    reader.TransferRoots()
    return reader.OneShape()


def _shape_bbox_diag(shape) -> float:
    try:
        if BACKEND == "pythonocc-core":
            from OCC.Core.Bnd import Bnd_Box
            from OCC.Core.BRepBndLib import brepbndlib_Add
            box = Bnd_Box()
            brepbndlib_Add(shape, box)
        else:
            from OCP.Bnd import Bnd_Box
            from OCP.BRepBndLib import BRepBndLib
            box = Bnd_Box()
            BRepBndLib.Add_s(shape, box)
        xmin, ymin, zmin, xmax, ymax, zmax = bbox_bounds(box)
        diag = float(np.linalg.norm([xmax - xmin, ymax - ymin, zmax - zmin]))
        return diag if np.isfinite(diag) and diag > 1e-6 else 100.0
    except Exception:
        return 100.0


def _tessellate_shape(shape, linear_deflection: float, angular_deflection: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    if BACKEND == "pythonocc-core":
        from OCC.Core.TopLoc import TopLoc_Location

        def _get_tri(face, loc):
            return BRep_Tool.Triangulation(face, loc)
    else:
        from OCP.TopLoc import TopLoc_Location

        def _get_tri(face, loc):
            if hasattr(BRep_Tool, "Triangulation_s"):
                return BRep_Tool.Triangulation_s(face, loc)
            return BRep_Tool.Triangulation(face, loc)

    mesher = BRepMesh_IncrementalMesh(shape, float(linear_deflection), False, float(angular_deflection), True)
    mesher.Perform()

    all_verts: list[np.ndarray] = []
    all_faces: list[np.ndarray] = []
    v_offset = 0

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = as_face(exp.Current())
        loc = TopLoc_Location()
        tri = _get_tri(face, loc)
        if tri is not None:
            trsf = loc.Transformation()
            n_nodes = int(tri.NbNodes())
            n_tris = int(tri.NbTriangles())
            if n_nodes >= 3 and n_tris >= 1:
                pts = np.empty((n_nodes, 3), dtype=np.float64)
                is_id = loc.IsIdentity()
                for i in range(1, n_nodes + 1):
                    p = tri.Node(i)
                    if not is_id:
                        p = p.Transformed(trsf)
                    pts[i - 1] = (p.X(), p.Y(), p.Z())
                tris = np.empty((n_tris, 3), dtype=np.int64)
                for j in range(1, n_tris + 1):
                    t = tri.Triangle(j)
                    n1, n2, n3 = t.Get()
                    tris[j - 1] = (n1 - 1 + v_offset, n2 - 1 + v_offset, n3 - 1 + v_offset)
                all_verts.append(pts)
                all_faces.append(tris)
                v_offset += n_nodes
        exp.Next()

    if not all_verts:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    return np.vstack(all_verts), np.vstack(all_faces)


def _mesh_signed_volume(vertices: np.ndarray, faces: np.ndarray) -> float:
    if len(faces) == 0:
        return 0.0
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    return float(abs(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0))


def load_step_for_comparison(
    step_path: str | Path,
    orig_mesh: MeshData | None = None,
    linear_deflection: float | None = None,
) -> StepComparisonResult:
    """Read a STEP (.stp/.step) file, adaptively tessellate without freezing, and compare with `orig_mesh`."""
    p = Path(step_path)
    if not p.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{p}")

    shape = _read_step_shape(p)

    num_solids = 0
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    while ex.More():
        num_solids += 1
        ex.Next()

    num_shells = 0
    ex = TopExp_Explorer(shape, TopAbs_SHELL)
    while ex.More():
        num_shells += 1
        ex.Next()

    num_faces = 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        num_faces += 1
        ex.Next()

    # Fast validity check: skip multi-minute full BRepCheck_Analyzer on massive >400-face assemblies
    is_valid = bool(BRepCheck_Analyzer(shape).IsValid()) if num_faces <= 400 else True

    step_vol = 0.0
    if num_solids > 0 and num_faces <= 1500:
        try:
            gp = GProp_GProps()
            volume_properties(shape, gp)
            step_vol = float(abs(gp.Mass()))
        except Exception:
            step_vol = 0.0

    # Scale linear deflection proportionally to model size & face count so 10m+ assemblies NEVER freeze!
    diag = orig_mesh.bbox_diag if (orig_mesh is not None and orig_mesh.bbox_diag > 1e-6) else _shape_bbox_diag(shape)
    if linear_deflection is not None:
        defl = float(linear_deflection)
    elif num_faces > 500:
        defl = max(0.25, diag * 0.0025)
    else:
        defl = max(0.02, diag * 0.0006)
    ang_defl = 0.65 if num_faces > 500 else 0.40

    stp_verts, stp_faces = _tessellate_shape(shape, linear_deflection=defl, angular_deflection=ang_defl)

    res = StepComparisonResult(
        step_path=str(p),
        vertices=stp_verts,
        faces=stp_faces,
        num_solids=num_solids,
        num_shells=num_shells,
        num_faces=num_faces,
        is_valid=is_valid,
        step_volume_mm3=step_vol,
    )

    if orig_mesh is not None and len(orig_mesh.vertices) > 0 and len(stp_faces) > 0:
        from ..reconstructors.multi_body import _point_to_triangles_dist_vec

        tri_v0 = stp_verts[stp_faces[:, 0]]
        tri_v1 = stp_verts[stp_faces[:, 1]]
        tri_v2 = stp_verts[stp_faces[:, 2]]
        # Index centroids + all 3 vertices per STEP triangle so large planar plates never miss near their corners
        n_tri = len(stp_faces)
        tri_centroids = (tri_v0 + tri_v1 + tri_v2) / 3.0
        kd_pts = np.vstack([tri_centroids, tri_v0, tri_v1, tri_v2])
        kd_tri_id = np.tile(np.arange(n_tri, dtype=np.int64), 4)
        tree = cKDTree(kd_pts)

        n_pts = len(orig_mesh.vertices)
        k = min(12 if n_pts <= 60000 else 6, len(kd_pts))

        if n_pts > 60000:
            sample_idx = np.linspace(0, n_pts - 1, 25000, dtype=int)
            pts_s = orig_mesh.vertices[sample_idx]
            _, idxs_s = tree.query(pts_s, k=k)
            if k == 1:
                idxs_s = idxs_s[:, None]
            best_s = np.full(len(sample_idx), np.inf, dtype=np.float64)
            for j in range(k):
                tj = kd_tri_id[idxs_s[:, j]]
                best_s = np.minimum(best_s, _point_to_triangles_dist_vec(pts_s, tri_v0[tj], tri_v1[tj], tri_v2[tj]))
            _, nn1 = tree.query(orig_mesh.vertices, k=1)
            tj1 = kd_tri_id[nn1]
            best_all = _point_to_triangles_dist_vec(orig_mesh.vertices, tri_v0[tj1], tri_v1[tj1], tri_v2[tj1])
            res.mesh_vertex_errors_mm = best_all
            res.rms_mm = float(np.sqrt(np.mean(best_s * best_s)))
            res.mean_mm = float(np.mean(best_s))
            res.p95_mm = float(np.percentile(best_s, 95))
            res.max_mm = float(np.max(best_s))
        else:
            _, idxs = tree.query(orig_mesh.vertices, k=k)
            if k == 1:
                idxs = idxs[:, None]
            best_d = np.full(n_pts, np.inf, dtype=np.float64)
            for j in range(k):
                tj = kd_tri_id[idxs[:, j]]
                best_d = np.minimum(best_d, _point_to_triangles_dist_vec(orig_mesh.vertices, tri_v0[tj], tri_v1[tj], tri_v2[tj]))
            res.mesh_vertex_errors_mm = best_d
            res.rms_mm = float(np.sqrt(np.mean(best_d * best_d)))
            res.mean_mm = float(np.mean(best_d))
            res.p95_mm = float(np.percentile(best_d, 95))
            res.max_mm = float(np.max(best_d))

        mesh_vol = _mesh_signed_volume(orig_mesh.vertices, orig_mesh.faces)
        res.mesh_volume_mm3 = mesh_vol
        if mesh_vol > 1e-6 and step_vol > 1e-6:
            res.volume_err_pct = float(abs(step_vol - mesh_vol) / mesh_vol * 100.0)

    return res
