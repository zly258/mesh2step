"""Exact distance to a native trimmed curve or face boundary."""
from __future__ import annotations
import numpy as np

def _nearest_native_point(point, shape):
    from OCP.gp import gp_Pnt
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    v = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, point))).Vertex()
    distance = BRepExtrema_DistShapeShape(v, shape)
    if not distance.IsDone() or not distance.NbSolution():
        raise ValueError("native boundary distance unavailable")
    xyz=np.asarray(distance.PointOnShape2(1).Coord(),float)
    d=float(distance.Value())
    if not np.isfinite(xyz).all() or not np.isfinite(d) or abs(np.linalg.norm(xyz-point)-d)>1e-6:
        raise ValueError("invalid native boundary witness")
    return d,xyz
