"""Lightweight OCCT tessellation and NumPy point-to-triangle distance."""
from __future__ import annotations

import numpy as np
from ..core.occ_compat import BRepMesh_IncrementalMesh, BRep_Tool, TopAbs_FACE, TopExp_Explorer, TopoDS_Shape, as_face as _as_face
from OCP.TopLoc import TopLoc_Location

def _get_triangulation(face, loc):
    if hasattr(BRep_Tool, "Triangulation_s"):
        return BRep_Tool.Triangulation_s(face, loc)
    return BRep_Tool.Triangulation(face, loc)


def _requires_sequential_tessellation(shape) -> bool:
    """Bound OCCT parallel allocation on dense trimmed spline faces.

    Per-face meshing uses the same angular/linear error and never drops a
    face. The independent source audit does not require a welded render mesh.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_BSplineSurface,GeomAbs_BezierSurface
    from OCP.TopAbs import TopAbs_EDGE
    exp=TopExp_Explorer(shape,TopAbs_FACE)
    spline_edges=0
    while exp.More():
        f=_as_face(exp.Current())
        if BRepAdaptor_Surface(f).GetType() in (GeomAbs_BSplineSurface,GeomAbs_BezierSurface):
            edge=TopExp_Explorer(f,TopAbs_EDGE)
            while edge.More():
                spline_edges+=1
                if spline_edges>=256:return True
                edge.Next()
        exp.Next()
    return False


def _extract_brep_triangulation(
    shape: TopoDS_Shape,
    linear_deflection: float = 0.05,
    angular_deflection: float = 0.18,
    *, face_witnesses: list[np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Tessellate every OCCT face; never silently sample an incomplete shape."""
    sequential=_requires_sequential_tessellation(shape)
    if not sequential:
        mesher = BRepMesh_IncrementalMesh(
            shape, float(linear_deflection), False, float(angular_deflection), True
        )
        # The shape-taking OCCT constructor performs meshing. Avoid repeating it
        # on the hot readback/audit path; retain the explicit fallback for bindings
        # that do not perform immediately.
        if not mesher.IsDone():
            mesher.Perform()
        if not mesher.IsDone():
            raise ValueError("OCCT tessellation did not complete")

    all_verts: list[np.ndarray] = []
    all_tris: list[np.ndarray] = []
    vert_offset = 0

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = _as_face(exp.Current())
        loc = TopLoc_Location()
        if sequential:
            mesher=BRepMesh_IncrementalMesh(face,float(linear_deflection),False,float(angular_deflection),False)
            if not mesher.IsDone():mesher.Perform()
            if not mesher.IsDone():raise ValueError("OCCT sequential tessellation incomplete")
        tri = _get_triangulation(face, loc)
        if tri is None or tri.NbNodes() < 3 or tri.NbTriangles() <= 0:
            raise ValueError("OCCT tessellation missing a face; source comparison is incomplete")
        if tri is not None:
            n_nodes = tri.NbNodes()
            n_tris = tri.NbTriangles()
            _node = tri.Node
            if loc.IsIdentity():
                pts = np.array(
                    [_node(i).Coord() for i in range(1, n_nodes + 1)],
                    dtype=np.float64,
                )
            else:
                trsf = loc.Transformation()
                pts = np.array(
                    [_node(i).Transformed(trsf).Coord() for i in range(1, n_nodes + 1)],
                    dtype=np.float64,
                )

            _tri = tri.Triangle
            tris = (
                np.array([_tri(j).Get() for j in range(1, n_tris + 1)], dtype=np.int64)
                - 1
                + vert_offset
            )

            if (not np.isfinite(pts).all() or np.min(tris) < vert_offset
                    or np.max(tris) >= vert_offset + n_nodes):
                raise ValueError("OCCT tessellation contains invalid coordinates or triangle indices")
            if face_witnesses is not None:
                # One deterministic interior witness from the largest
                # tessellated triangle of each native face. Area-random
                # samples alone can miss an entire small CAD face.
                local=pts[tris-vert_offset]
                area2=np.linalg.norm(np.cross(local[:,1]-local[:,0],local[:,2]-local[:,0]),axis=1)
                j=int(np.argmax(area2))
                if area2[j]<=0 or not np.isfinite(area2[j]):
                    raise ValueError("OCCT face has zero-area tessellation")
                face_witnesses.append(local[j].mean(axis=0))
            all_verts.append(pts)
            all_tris.append(tris)
            vert_offset += n_nodes
        exp.Next()

    if not all_verts:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    return np.vstack(all_verts), np.vstack(all_tris)


def _point_to_triangles_dist_vec(
    p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray
) -> np.ndarray:
    """Vectorized exact Euclidean distance from points p to triangles (a, b, c).

    All inputs have shape (..., 3). Returns distances of shape (...).
    Uses the standard Voronoi-region projection (Ericson, Real-Time Collision Detection).
    """
    ab = b - a
    ac = c - a
    ap = p - a

    d1 = np.einsum("...i,...i->...", ab, ap)
    d2 = np.einsum("...i,...i->...", ac, ap)

    bp = p - b
    d3 = np.einsum("...i,...i->...", ab, bp)
    d4 = np.einsum("...i,...i->...", ac, bp)

    cp = p - c
    d5 = np.einsum("...i,...i->...", ab, cp)
    d6 = np.einsum("...i,...i->...", ac, cp)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    denom_face = va + vb + vc
    safe_denom_face = np.where(np.abs(denom_face) < 1e-18, 1.0, denom_face)
    v_face = vb / safe_denom_face
    w_face = vc / safe_denom_face
    closest = a + ab * v_face[..., None] + ac * w_face[..., None]

    # Edge BC
    m_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    denom_bc = (d4 - d3) + (d5 - d6)
    w_bc = np.where(
        np.abs(denom_bc) < 1e-18,
        0.0,
        (d4 - d3) / np.where(np.abs(denom_bc) < 1e-18, 1.0, denom_bc),
    )
    closest = np.where(m_bc[..., None], b + (c - b) * w_bc[..., None], closest)

    # Edge AC
    m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    denom_ac = d2 - d6
    w_ac = np.where(
        np.abs(denom_ac) < 1e-18,
        0.0,
        d2 / np.where(np.abs(denom_ac) < 1e-18, 1.0, denom_ac),
    )
    closest = np.where(m_ac[..., None], a + ac * w_ac[..., None], closest)

    # Edge AB
    m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    denom_ab = d1 - d3
    v_ab = np.where(
        np.abs(denom_ab) < 1e-18,
        0.0,
        d1 / np.where(np.abs(denom_ab) < 1e-18, 1.0, denom_ab),
    )
    closest = np.where(m_ab[..., None], a + ab * v_ab[..., None], closest)

    # Vertex C, B, A
    closest = np.where(((d6 >= 0.0) & (d5 <= d6))[..., None], c, closest)
    closest = np.where(((d3 >= 0.0) & (d4 <= d3))[..., None], b, closest)
    closest = np.where(((d1 <= 0.0) & (d2 <= 0.0))[..., None], a, closest)

    diff = p - closest
    return np.sqrt(np.einsum("...i,...i->...", diff, diff))


def sampled_patch_matches_source(shapes, source_vertices, source_faces, tolerance_mm,
                                 sample_count=64):
    """Conservative, bidirectional source-patch check on actual trimmed faces.

    This is a bounded *rejection* check, not a continuous Hausdorff proof.
    In particular, matching an overall bounding box and surface area does
    not prove that a spline has not bulged, bridged a hole, or lost a lobe.
    """
    if not shapes or not len(source_faces) or tolerance_mm<=0:
        return False
    try:
        # Import lazily to avoid a module import cycle with final delivery QA.
        from ..export.step_audit import _sample_surface, _surface_distances
        vids, inverse = np.unique(np.asarray(source_faces,dtype=np.int64).ravel(),return_inverse=True)
        sv=np.asarray(source_vertices,dtype=float)[vids]
        sf=inverse.reshape(-1,3)
        if not np.isfinite(sv).all():
            return False
        deflection=max(.0005,min(.01,tolerance_mm/8))
        vertices=[];faces=[];offset=0
        for shape in shapes:
            vv,ff=_extract_brep_triangulation(shape,linear_deflection=deflection)
            if not len(ff):return False
            vertices.append(vv);faces.append(ff+offset);offset+=len(vv)
        bv,bf=np.vstack(vertices),np.vstack(faces)
        # Every represented patch contributes area-weighted and vertex
        # witnesses. The allowance may not be used to enlarge the limit.
        fwd=_surface_distances(_sample_surface(sv,sf,count=sample_count),bv,bf)
        rev=_surface_distances(_sample_surface(bv,bf,count=sample_count),sv,sf)
        worst=max(float(fwd.max()),float(rev.max()))
        return bool(np.isfinite(worst) and worst+deflection<=tolerance_mm)
    except Exception:
        return False
