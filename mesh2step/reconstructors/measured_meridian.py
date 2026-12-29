"""Native spline meridian with independently measured circular endpoints."""
from __future__ import annotations
import numpy as np


def build_measured_meridian(region,fit,mesh,cfg):
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.Geom import Geom_SurfaceOfRevolution
    from OCP.gp import gp_Pnt,gp_Dir,gp_Ax1,gp_Vec
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from ..geometry.fitting import _orthonormal_basis
    from ..geometry.brep_sampling import sampled_patch_matches_source
    try:
        from OCP.collections import HArray1_gp_Pnt as Points
    except ImportError:
        from OCP.TColgp import TColgp_HArray1OfPnt as Points
    p=fit.params
    if not p.get("source_measured_meridian"):return None
    axis=np.asarray(p["axis"],float);origin=np.asarray(p["origin"],float)
    profile=np.asarray(p["profile"],float);x,_=_orthonormal_basis(axis)
    try:
        arr=Points(1,len(profile))
        for i,q in enumerate(profile,1):arr.SetValue(i,gp_Pnt(*map(float,origin+q[0]*x+q[1]*axis)))
        it=GeomAPI_Interpolate(arr,False,1e-10)
        it.Perform()
        if not it.IsDone():return None
        curve=it.Curve()
        surf=Geom_SurfaceOfRevolution(curve,gp_Ax1(gp_Pnt(*origin),gp_Dir(*axis)))
        mk=BRepBuilderAPI_MakeFace(surf,0.,2*np.pi,curve.FirstParameter(),curve.LastParameter(),1e-8)
        if not mk.IsDone():return None
        face=mk.Face()
        # Reject meridians that fold, overshoot measured bounds, or acquire
        # a nonphysical extra loop between observed profiles.
        coords=np.array([curve.Value(float(v)).Coord() for v in np.linspace(curve.FirstParameter(),curve.LastParameter(),257)])
        rel=coords-origin;uv=np.c_[rel@x,rel@axis]
        if np.any(np.diff(uv[:,0])<-1e-6):return None
        if np.max(np.maximum(profile.min(0)-uv,uv-profile.max(0)))>min(.0005,cfg.rms_threshold_mm*.01):return None
        point=gp_Pnt();du=gp_Vec();dv=gp_Vec();surf.D1(.5,(curve.FirstParameter()+curve.LastParameter())*.5,point,du,dv)
        n=np.array(du.Crossed(dv).Coord());n/=max(np.linalg.norm(n),1e-12)
        ids=region.face_indices
        j=np.argmin(np.linalg.norm(mesh.face_centroids[ids]-np.array(point.Coord()),axis=1))
        if n@mesh.face_normals[ids[j]]<0:face.Reverse()
        if not BRepCheck_Analyzer(face).IsValid():return None
        g=GProp_GProps();BRepGProp.SurfaceProperties_s(face,g)
        if abs(g.Mass()-region.area)>.03*region.area:return None
        # Source-only, tighter patch gate: local scale rather than nominal
        # torus radius dictates allowable chord reconstruction.
        tol=min(float(cfg.rms_threshold_mm),.005,max(.001,.2*float(np.linalg.norm(np.ptp(profile,axis=0)))))
        if not sampled_patch_matches_source([face],mesh.vertices,mesh.faces[ids],tol,sample_count=512):return None
        return face
    except Exception:
        return None
