"""Recover source-supported planar trims from projected triangle domains.

The old trim path requires every noisy boundary loop to be individually
simple, disjoint and correctly nested. A measured flange can have a pinch or overlapping projected triangles.
Construct disjoint material patches without erasing overlapping source
triangle identities, filling holes, or deleting source membership.
"""
from __future__ import annotations
import numpy as np


def build_source_planar_patches(mesh, region, fit, cfg):
    """One or more native planar faces, or None if evidence is insufficient.

    Only near-planar triangles are eligible. GEOS constructs the planar
    union of every projected source triangle without buffer/snap/repair.
    Area, exact source boundaries and bidirectional source witnesses
    constrain the result; the final assembly audit still applies.
    """
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon,BRepBuilderAPI_MakeFace
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt,gp_Dir,gp_Pln,gp_Ax3
    from shapely.geometry import Polygon
    from shapely.geometry.polygon import orient
    from shapely.ops import unary_union
    from .analytic_faces import _orthonormal_axes
    from ..geometry.brep_sampling import sampled_patch_matches_source

    ids=np.asarray(region.face_indices,dtype=np.int64)
    if not 3<=len(ids)<=3000:return None
    t=np.asarray(mesh.faces[ids],dtype=np.int64);v=np.asarray(mesh.vertices,dtype=float)
    if len(t)!=len(ids) or not np.isfinite(v[np.unique(t)]).all():return None
    o=np.asarray(fit.params["origin"],float)
    x,y,z=_orthonormal_axes(np.asarray(fit.params["normal"],float))
    tol=float(cfg.rms_threshold_mm)
    if tol<=0 or np.max(np.abs((v[np.unique(t)]-o)@z))>tol*.35:return None
    # Project every actual triangle onto the independently fitted plane.
    xy=np.c_[(v-o)@x,(v-o)@y]
    tri=xy[t];polys=[Polygon(p) for p in tri]
    if any(not p.is_valid or p.area<=1e-16 for p in polys):return None
    pln=gp_Pln(gp_Ax3(gp_Pnt(*map(float,o)),gp_Dir(*map(float,z)),gp_Dir(*map(float,x))))

    def make_face(poly):
        if not poly.is_valid or poly.is_empty:return None
        poly=orient(poly,sign=1.);wires=[]
        for loop in (poly.exterior,*poly.interiors):
            pts=np.asarray(loop.coords[:-1],float)
            if len(pts)<3:return None
            mk=BRepBuilderAPI_MakePolygon()
            for a,b in pts:
                p=o+a*x+b*y;mk.Add(gp_Pnt(*map(float,p)))
            mk.Close()
            if not mk.IsDone():return None
            wires.append(mk.Wire())
        fm=BRepBuilderAPI_MakeFace(pln,wires[0],True)
        for inner in wires[1:]:fm.Add(inner)
        if not fm.IsDone():return None
        face=fm.Face()
        if not BRepCheck_Analyzer(face).IsValid():return None
        props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props)
        if abs(abs(float(props.Mass()))-poly.area)>max(poly.area*1e-7,1e-8):return None
        return face

    remaining=[(np.arange(len(ids),dtype=np.int64),0)];faces=[];face_count=0
    while remaining:
        ix,level=remaining.pop()
        try:
            domain=unary_union([polys[int(i)] for i in ix])
            if domain.geom_type=="Polygon":parts=[domain]
            elif domain.geom_type=="MultiPolygon":parts=list(domain.geoms)
            else:parts=[]
            total=sum(polys[int(i)].area for i in ix)
            # Never collapse an overlapping sheet into the same face:
            # even tiny coverage loss can leave an unmatched seam.
            # Only floating-point roundoff of the planar union is allowed.
            if (not parts or not domain.is_valid or
                abs(total-domain.area)>max(1e-9,total*1e-8)):
                made=None
            else:
                made=[make_face(p) for p in parts]
                if any(f is None for f in made):made=None
        except Exception:
            made=None
        if made is not None:
            faces.extend(made);face_count+=len(made);continue
        # Preserve original triangle membership. Separate invalid trim
        # domains along source triangle edges, not arbitrary cut planes.
        if level>=4 or len(ix)<6:return None
        centers=tri[ix].mean(axis=1);axis=np.linalg.svd(centers-centers.mean(0),full_matrices=False)[2][0]
        rank=np.argsort(centers@axis,kind="stable");mid=len(rank)//2
        if mid==0:return None
        remaining.extend(((ix[rank[:mid]],level+1),(ix[rank[mid:]],level+1)))
    if not faces or face_count>=len(ids)*.65:return None
    if not sampled_patch_matches_source(faces,v,t,tol,sample_count=min(512,max(128,len(t)))):
        return None
    return faces
