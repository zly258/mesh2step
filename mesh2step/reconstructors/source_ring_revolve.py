"""Recover an independently observed multi-ring, piecewise-linear meridian.

The source must be one positive, closed mesh with complete coaxial rings.
Every source triangle is checked against the observed meridian graph and
circumferential support. No nominal profile, missing material or CAD reference
is inferred. The native revolved solid still passes independent STEP readback.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import numpy as np


@dataclass
class MeasuredMeridian:
    axis: np.ndarray
    origin: np.ndarray
    profile: np.ndarray
    ring_count: int
    ring_residual_mm: float
    source_triangle_count: int


def _ring_groups(uv, tol):
    # Shift the grid to avoid separating a measured ring solely because
    # its coordinates lie on a rounding boundary.
    best = None
    for sx, sy in ((0., 0.), (.5, 0.), (0., .5), (.5, .5)):
        key = np.round(uv / tol + [sx, sy]).astype(np.int64)
        _, inv, counts = np.unique(key, axis=0, return_inverse=True, return_counts=True)
        if not 12 <= len(counts) <= 512 or counts.min() < 24:
            continue
        sums = np.zeros((len(counts), 2))
        np.add.at(sums, inv, uv)
        q = sums / counts[:, None]
        err = float(np.linalg.norm(uv-q[inv], axis=1).max())
        if err <= tol and (best is None or len(q) < len(best[0])):
            best = (q, inv, err)
    return best


def recover_measured_ring_profile(mesh, axis, origin, tol):
    from ..geometry.fitting import _orthonormal_basis
    from shapely.geometry import Polygon

    vertices = np.asarray(mesh.vertices, float)
    triangles = np.asarray(mesh.faces, np.int64)
    axis = np.asarray(axis, float).copy()
    origin = np.asarray(origin, float).copy()
    if not np.isfinite(axis).all() or np.linalg.norm(axis) <= 1e-9:
        return None
    axis /= np.linalg.norm(axis)
    x, y = _orthonormal_basis(axis)
    rel = vertices-origin
    z = rel@axis
    radial = rel-z[:,None]*axis
    rho = np.linalg.norm(radial, axis=1)
    if rho.min() <= 10*tol:
        return None  # only annular meridians; axis poles are not inferred
    grouped = _ring_groups(np.c_[z,rho],tol)
    if grouped is None:
        return None
    q, inv, err = grouped
    theta = np.mod(np.arctan2(radial@y,radial@x),2*np.pi)
    def covered(angles):
        a = np.sort(angles)
        return len(a)>=24 and np.max(np.diff(np.r_[a,a[0]+2*np.pi]))<=.32
    for i in range(len(q)):
        if not covered(theta[inv==i]):
            return None

    # Map each triangle to the farthest two observed meridian vertices.
    # Intermediate points are permitted only when exactly collinear.
    nodes = inv[triangles]
    profile_triangles = q[nodes]
    pairs = np.array([[0,1],[1,2],[2,0]])
    lengths = np.linalg.norm(profile_triangles[:,pairs[:,0]]-profile_triangles[:,pairs[:,1]],axis=2)
    longest = lengths.argmax(1)
    start = nodes[np.arange(len(nodes)),pairs[longest,0]]
    end = nodes[np.arange(len(nodes)),pairs[longest,1]]
    a,b = np.minimum(start,end),np.maximum(start,end)
    ab = q[b]-q[a]
    norm = np.linalg.norm(ab,axis=1)
    if np.any(norm <= tol):
        # A triangle entirely within one ring could represent unobserved
        # material in an end cap; do not infer it.
        return None
    diff = profile_triangles-q[a,None,:]
    residual = np.abs(diff[:,:,0]*ab[:,None,1]-diff[:,:,1]*ab[:,None,0])/norm[:,None]
    if float(residual.max()) > 2*tol:
        return None

    # Deduplicate meridian segments. If a long segment skips intermediate
    # observed rings, subdivide only at collinear points actually seen.
    # Require full azimuthal support for EVERY resulting edge.
    unique, groups = np.unique(np.c_[a,b],axis=0,return_inverse=True)
    centers = vertices[triangles].mean(1)-origin
    angles = np.mod(np.arctan2(centers@y,centers@x),2*np.pi)
    graph = defaultdict(set)
    support = defaultdict(list)
    for k,(i,j) in enumerate(unique):
        direction = q[j]-q[i]
        param = (q-q[i])@direction/(direction@direction)
        distance = np.linalg.norm(q-q[i]-param[:,None]*direction,axis=1)
        ids = np.flatnonzero((param>=-1e-8)&(param<=1+1e-8)&(distance<=2*tol))
        ids = ids[np.argsort(param[ids])]
        if len(ids)<2 or ids[0]!=i or ids[-1]!=j:
            return None
        group_angles = angles[groups==k]
        for u,v in zip(ids[:-1],ids[1:]):
            if np.linalg.norm(q[u]-q[v]) <= tol:
                return None
            graph[u].add(v);graph[v].add(u)
            support[tuple(sorted((u,v)))].append(group_angles)
    if len(graph)!=len(q) or any(len(v)!=2 for v in graph.values()):
        return None
    if any(not covered(np.concatenate(sets)) for sets in support.values()):
        return None

    # Triangle orientation must be compatible with its measured meridian
    # segment. Validate the dense source, rather than just ring vertices.
    center_z=centers@axis
    center_rad=centers-center_z[:,None]*axis
    rr=np.linalg.norm(center_rad,axis=1)
    if np.any(rr<=tol):
        return None
    pred=ab[:,0,None]*(center_rad/rr[:,None])-ab[:,1,None]*axis
    pred/=norm[:,None]
    dots=np.einsum('ij,ij->i',pred,mesh.face_normals)
    if np.min(np.abs(dots))<.95:
        return None

    path=[0];prev=None;cur=0
    while len(path)<=len(q):
        neighbors=graph[cur]-({prev} if prev is not None else set())
        if not neighbors:
            return None
        nxt=min(neighbors)
        if nxt==0:
            break
        if nxt in path:
            return None
        path.append(nxt);prev,cur=cur,nxt
    if nxt!=0 or len(path)!=len(q):
        return None
    poly=q[path]
    if not Polygon(poly).is_valid or Polygon(poly).area<=tol*tol:
        return None

    # Eliminate observed collinear intermediate rings, not corners.
    alive=list(range(len(poly)))
    while True:
        removed=False
        for k,i in enumerate(alive):
            a,b=poly[alive[k-1]],poly[alive[(k+1)%len(alive)]]
            d=b-a;dd=d@d
            if dd<=tol*tol:
                return None
            p=(poly[i]-a)@d/dd
            if 0<p<1 and np.linalg.norm(poly[i]-a-p*d)<=2*tol:
                alive.pop(k);removed=True;break
        if not removed:
            break
    poly=poly[alive]
    if len(poly)<8 or not Polygon(poly).is_valid:
        return None
    return MeasuredMeridian(axis,origin,poly,len(q),err,len(triangles))


def build_ring_revolve(mesh, regions, fits, cfg):
    """Conservative analytic shortcut; return None on any evidence failure."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.gp import gp_Pnt,gp_Ax1,gp_Dir
    from ..core.types import PrimitiveType
    from ..geometry.fitting import _orthonormal_basis
    from ..export.step_audit import audit_shape,mesh_source_metrics
    from ..export.xde_step_writer import audit_source_occurrence_shape
    if (cfg.safe_mode or cfg.enable_denoising or cfg.step_export_style!="single_solid"
            or len(regions)<12 or not getattr(mesh,"is_watertight",False)
            or not 1000<=len(mesh.faces)<=500000 or (getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied")):
        return None
    tol=max(1e-6,min(5e-5,float(cfg.rms_threshold_mm)*1e-4))
    axes=[]
    # The independent fitted cylinder/cone support supplies a measured
    # rotation axis; no global axis guessed from desired part geometry.
    anchor_types=(PrimitiveType.CYLINDER,PrimitiveType.CONE)
    for r in sorted(regions,key=lambda r:fits[r.region_id].max_error):
        f=fits[r.region_id]
        if f.ptype not in anchor_types or f.max_error>tol or len(r.face_indices)<48:
            continue
        a=np.asarray(f.params["axis"],float).copy()
        o=np.asarray(f.params["origin"],float).copy()
        a/=max(np.linalg.norm(a),1e-12)
        if not np.isfinite(a).all() or not np.isfinite(o).all():
            continue
        if any(abs(a@b)>1-1e-9 and np.linalg.norm(np.cross(o-p,b))<tol for b,p in axes):
            continue
        axes.append((a,o))
        if len(axes)>=4:break
    if not axes:
        return None
    source=mesh_source_metrics(mesh.vertices,mesh.faces)
    if not source["is_volume"] or source["components"]!=1:
        return None
    for axis,origin in axes:
        try:
            profile=recover_measured_ring_profile(mesh,axis,origin,tol)
            if profile is None:
                continue
            x,_=_orthonormal_basis(profile.axis)
            mk=BRepBuilderAPI_MakePolygon()
            for z,r in profile.profile:
                v=profile.origin+z*profile.axis+r*x
                mk.Add(gp_Pnt(*map(float,v)))
            mk.Close()
            if not mk.IsDone():
                continue
            fp=BRepBuilderAPI_MakeFace(mk.Wire())
            if not fp.IsDone():
                continue
            rev=BRepPrimAPI_MakeRevol(fp.Face(),gp_Ax1(gp_Pnt(*map(float,profile.origin)),gp_Dir(*map(float,profile.axis))),2*np.pi)
            if not rev.IsDone():
                continue
            shape=rev.Shape()
            if not BRepCheck_Analyzer(shape).IsValid():
                continue
            a=audit_shape(shape)
            if (not a["is_solid"] or a["num_solids"]!=1 or a["free_edges"] or a["invalid_faces"]
                    or a["num_faces"]!=len(profile.profile)):
                continue
            pre=audit_source_occurrence_shape(shape,mesh.vertices,mesh.faces,float(cfg.rms_threshold_mm))
            if not pre.get("verified"):
                continue
            return shape,{"source_rings":profile.ring_count,"profile_edges":len(profile.profile),
                          "ring_residual_mm":profile.ring_residual_mm,
                          "source_triangle_count":profile.source_triangle_count,
                          "axis_anchor":"independently_fitted_source_cylinder_or_cone",
                          "pre_export_source_check":pre}
        except Exception:
            continue
    return None
