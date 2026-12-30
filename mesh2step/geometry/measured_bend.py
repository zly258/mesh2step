"""Recover a tangential cylinder–torus–cylinder source partition.

Two complete measured endpoint rings independently supply the cylinder
axes. Only observed complete tangent rings may determine their axial
limits. The remainder must be a single source-connected exact torus
bounded by two verified circular sections. No nominal elbow dimensions
or assumed global axes enter the reconstruction.
"""
from __future__ import annotations
import numpy as np


def _boundary_rings(mesh,region,tol):
    from .measured_meridian import measured_ring
    if len(region.boundary_loops)!=2:return None
    out=[]
    for loop in region.boundary_loops:
        p=mesh.vertices[loop]
        if len(p)<24:return None
        _,_,vt=np.linalg.svd(p-p.mean(axis=0),full_matrices=False)
        ring=measured_ring(p,vt[-1],tol)
        if ring is None:return None
        out.append(ring)
    return out


def split_measured_bend(mesh,region,cfg):
    from .fitting import _orthonormal_basis
    from .revolution_profile import _region,_profile,_connected,_constrained_fit
    from ..core.types import PrimitiveType
    fids=np.asarray(region.face_indices,dtype=np.int64)
    if cfg.safe_mode or cfg.enable_denoising or not 3000<=len(fids)<=50000:return None
    tol=min(1e-4,float(cfg.rms_threshold_mm)*.002)
    if tol<=1e-7:return None
    ends=_boundary_rings(mesh,region,tol*.5)
    if ends is None:return None
    p,a,r1=ends[0];q,b,r2=ends[1]
    if abs(float(a@b))>.98 or abs(r1-r2)>tol:return None
    normal=np.cross(a,b);normal/=np.linalg.norm(normal)
    if abs(float((p-q)@normal))>tol:return None
    lookup=np.full(len(mesh.faces),-1,dtype=np.int64);lookup[fids]=np.arange(len(fids))
    adj=lookup[mesh.face_adjacency];adj=adj[(adj>=0).all(axis=1)]
    tri=mesh.vertices[mesh.faces[fids]]
    remaining=np.ones(len(fids),dtype=bool);parts=[]
    for origin,axis,radius in ends:
        uv,_=_profile(tri.reshape(-1,3),axis,origin)
        matched=(np.abs(uv[:,1]-radius).reshape(-1,3).max(axis=1)<=tol)
        # Select only independent observed, densely sampled complete
        # circles lying on this cylinder. Tangent-adjacent torus points
        # can lie within radial tolerance without being in its axial band.
        verts=mesh.vertices[np.unique(mesh.faces[fids[matched]])]-origin
        if len(verts)<48:return None
        z=verts@axis;rad=verts-z[:,None]*axis;x,y=_orthonormal_basis(axis)
        theta=np.mod(np.arctan2(rad@y,rad@x),2*np.pi)
        order=np.argsort(z,kind="stable")
        groups=np.split(order,np.flatnonzero(np.diff(z[order])>tol*.5)+1)
        levels=[]
        for g in groups:
            if len(g)<24 or np.ptp(z[g])>tol*.5:continue
            az=np.sort(theta[g])
            if np.max(np.diff(np.r_[az,az[0]+2*np.pi]))<=.25:
                levels.append(float(z[g].mean()))
        if len(levels)<2 or min(abs(v) for v in levels)>tol:return None
        lo,hi=min(levels),max(levels)
        if hi-lo<=tol*10 or min(abs(lo),abs(hi))>tol:return None
        heights=uv[:,0].reshape(-1,3)
        mask=matched&((heights>=lo-tol*.5)&(heights<=hi+tol*.5)).all(axis=1)
        if np.any(mask&~remaining):return None
        components=_connected(mask,adj)
        if len(components)!=1 or len(components[0])<48:return None
        ids=components[0];patch=_region(mesh,fids[ids])
        if _boundary_rings(mesh,patch,tol*.5) is None:return None
        fit=_constrained_fit(mesh,fids[ids],axis,origin,"line",np.array([0.,1.,radius]),tol)
        if fit is None or fit.ptype!=PrimitiveType.CYLINDER or fit.max_error>tol:return None
        parts.append((patch,fit));remaining[ids]=False
    components=_connected(remaining,adj)
    if len(components)!=1 or len(components[0])<48:return None
    ids=components[0];patch=_region(mesh,fids[ids]);tangent=_boundary_rings(mesh,patch,tol*.5)
    if tangent is None:return None
    u,ax,r3=tangent[0];v,bx,r4=tangent[1]
    axis=np.cross(ax,bx)
    if np.linalg.norm(axis)<.15:return None
    axis/=np.linalg.norm(axis)
    if abs(float((u-v)@axis))>tol or abs(r3-r4)>tol or abs(r3-r1)>tol:return None
    # Endpoint planes form two radial planes of the torus; their
    # intersection with the common section-centre height gives its axis.
    try:center=np.linalg.solve(np.array([ax,bx,axis]),np.array([ax@u,bx@v,axis@u]))
    except np.linalg.LinAlgError:return None
    major1=float(np.linalg.norm(u-center));major2=float(np.linalg.norm(v-center))
    if abs(major1-major2)>tol or min(major1,major2)<=max(r3,r4)+tol:return None
    fit=_constrained_fit(mesh,fids[ids],axis,center,"circle",np.array([0.,(major1+major2)*.5,(r3+r4)*.5]),tol)
    if fit is None or fit.ptype!=PrimitiveType.TORUS or fit.max_error>tol:return None
    parts.append((patch,fit))
    if not np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in parts])),np.sort(fids)):return None
    return parts
