"""Recover small missing rotational-fillet fragments from repeated source rings.

A noncircular meridian is a measured profile, not a nominal torus. Only
complete, independently observed endpoint circles and a highly redundant,
monotonic radial profile can enter this narrow reconstruction route.
"""
from __future__ import annotations

import numpy as np


def measured_ring(points, axis_hint, tol):
    """Exact observed circle: independently fit centre, radius and ring plane."""
    from .fitting import _fit_circle_2d_kasa, _orthonormal_basis
    from ..reconstructors.analytic_faces import _single_ordered_winding
    if len(points) < 24:
        return None
    mean=points.mean(0)
    _,_,vt=np.linalg.svd(points-mean,full_matrices=False)
    axis=vt[-1]
    if abs(float(axis@axis_hint)) < .99999:
        return None
    if axis@axis_hint<0:axis=-axis
    if np.max(np.abs((points-mean)@axis))>tol:return None
    x,y=_orthonormal_basis(axis)
    uv=np.c_[(points-mean)@x,(points-mean)@y]
    center,radius=_fit_circle_2d_kasa(uv)
    rel=uv-center
    if radius<=0 or np.max(np.abs(np.linalg.norm(rel,axis=1)-radius))>tol:return None
    theta=np.arctan2(rel[:,1],rel[:,0])
    if not _single_ordered_winding(theta):return None
    ordered=np.sort(np.mod(theta,2*np.pi))
    if np.max(np.diff(np.r_[ordered,ordered[0]+2*np.pi]))>.25:return None
    return mean+center[0]*x+center[1]*y,axis,float(radius)


def repeated_meridian(points, origin, axis, tol):
    """Collapse the same measured radial/axial ring into one sample.

    Every sample must have independently observed circumferential support.
    A sparse set of generatrices or an arbitrary spline cannot satisfy this.
    """
    rel=points-origin;h=rel@axis;radial=rel-h[:,None]*axis
    rho=np.linalg.norm(radial,axis=1);q=np.c_[rho,h]
    ids=np.argsort(rho);s=q[ids]
    cuts=np.r_[0,np.flatnonzero(np.diff(s[:,0])>tol)+1,len(s)]
    if not 8<=len(cuts)-1<=128:return None
    rings=[];error=0.
    from .fitting import _orthonormal_basis
    x,y=_orthonormal_basis(axis)
    for i,j in zip(cuts[:-1],cuts[1:]):
        g=s[i:j]
        if j-i<24 or np.max(np.ptp(g,axis=0))>2*tol:return None
        m=g.mean(0);error=max(error,float(np.linalg.norm(g-m,axis=1).max()))
        v=radial[ids[i:j]]
        theta=np.sort(np.mod(np.arctan2(v@y,v@x),2*np.pi))
        # Interior STL rings may be sampled only in some azimuths:
        # long triangles bridge the unsampled sections. Require repeated
        # vertices over >=3 quadrants; the *merged boundary* still must
        # be two full closed circles, and the continuous trimmed face
        # undergoes bidirectional source-patch sampling.
        if np.max(np.diff(np.r_[theta,theta[0]+2*np.pi]))>np.pi/2:return None
        rings.append(m)
    m=np.array(rings);delta=np.diff(m,axis=0)
    if np.any(delta[:,0]<=tol) or np.any(m[:,0]<=tol):return None
    # No unseen radial reversals. A profile can curve towards a plane,
    # but cannot contain a hidden inflection/rejoin in this route.
    if not (np.all(delta[:,1]>=-tol) or np.all(delta[:,1]<=tol)):return None
    return m,error


def _projection(points,origin,axis):
    rel=points-origin;h=rel@axis
    return np.c_[np.linalg.norm(rel-h[:,None]*axis,axis=1),h]


def recover_measured_meridian_fragments(mesh,regions,fits,cfg):
    """Reassign small adjacent patches only when *every* vertex is a seed ring witness."""
    from dataclasses import replace
    from scipy.spatial import cKDTree
    from .revolution_profile import _region
    from ..core.types import PrimitiveFit,PrimitiveType
    if cfg.safe_mode or not cfg.enable_freeform_fallback or len(mesh.faces)<10000:
        return regions,fits
    rm={r.region_id:r for r in regions};used=set();replacements={}
    precision=min(1e-6,float(cfg.rms_threshold_mm)*1e-4)
    if precision<=1e-8:return regions,fits
    for r in sorted(regions,key=lambda q:-len(q.face_indices)):
        rid=r.region_id;f=fits[rid]
        if (rid in used or f.ptype!=PrimitiveType.TORUS or len(r.face_indices)<1000
                or len(r.boundary_loops)!=2 or not precision<f.max_error<=.001
                or f.params["major_radius"]<8*f.params["minor_radius"]):
            continue
        axis_hint=np.asarray(f.params["axis"],float)
        circle=None
        for loop in r.boundary_loops:
            circle=measured_ring(mesh.vertices[loop],axis_hint,precision)
            if circle is not None:break
        if circle is None:continue
        origin,axis,_=circle
        seed_pts=mesh.vertices[np.unique(mesh.faces[r.face_indices])]
        result=repeated_meridian(seed_pts,origin,axis,precision)
        if result is None:continue
        profile,err=result;tree=cKDTree(profile)
        # Retain precisely repeated source rings, but do not claim an
        # unmeasured large gap is an exact analytic torus.
        seed_norm=mesh.face_normals[r.face_indices]
        cent=mesh.face_centroids[r.face_indices]
        c=f.params["center"];a=f.params["axis"];R=f.params["major_radius"]
        def normals(p):
            v=p-c;h=v@a;rad=v-h[:,None]*a;rho=np.linalg.norm(rad,axis=1)
            n=rad*((rho-R)/np.maximum(rho,1e-12))[:,None]+h[:,None]*a
            n/=np.maximum(np.linalg.norm(n,axis=1)[:,None],1e-12)
            return n*(1 if f.params["outward"] else -1)
        seed_dots=np.einsum("ij,ij->i",seed_norm,normals(cent))
        min_dot=float(np.min(seed_dots))
        # Very skinny facets in a thin rotational fillet can have an
        # acute, inaccurate normal even with exact source-ring vertices.
        # Require consistent sign and robust area-weighted support; each
        # newly absorbed fragment must still pass the stricter .5 gate.
        if min_dot<=0 or np.average(seed_dots,weights=mesh.face_areas[r.face_indices])<.8:continue
        group={rid};pending=list(r.neighbor_ids);visited={rid}
        while pending:
            nb=pending.pop()
            if nb in visited or nb in used:continue
            visited.add(nb);rr=rm[nb];g=fits[nb]
            if g.ptype not in (PrimitiveType.PLANE,PrimitiveType.CYLINDER,PrimitiveType.CONE) or len(rr.face_indices)>160:
                continue
            points=mesh.vertices[np.unique(mesh.faces[rr.face_indices])]
            ds,nearest=tree.query(_projection(points,origin,axis))
            if ds.max()>2*precision or len(np.unique(nearest))<3:continue
            dot=np.einsum("ij,ij->i",mesh.face_normals[rr.face_indices],normals(mesh.face_centroids[rr.face_indices]))
            if dot.min()<max(.5,min_dot-.03):continue
            group.add(nb);pending.extend(rr.neighbor_ids)
        # A denser tessellation can preserve the complete measured
        # noncircular meridian in one region rather than create neighbouring
        # misclassified fragments. It still requires the same two measured
        # full-circle ends, exact source ring coverage and native patch gate.
        if len(group)==1 and f.params.get("source_dense_measured_profile"):continue
        ff=np.sort(np.concatenate([rm[i].face_indices for i in group]));reg=_region(mesh,ff)
        if len(reg.boundary_loops)!=2:continue
        ends=[]
        for l in reg.boundary_loops:
            circle2=measured_ring(mesh.vertices[l],axis,precision)
            if circle2 is None:break
            c2,a2,rad=circle2
            rel=c2-origin;h=float(rel@axis)
            if abs(float(a2@axis))<.999999 or np.linalg.norm(rel-h*axis)>2*precision:break
            ends.append([rad,h])
        if len(ends)!=2:continue
        ends=np.asarray(sorted(ends,key=lambda x:x[0]))
        if np.max(np.abs(ends-profile[[0,-1]]))>2*precision:continue
        profile=profile.copy();profile[[0,-1]]=ends
        q=_projection(mesh.vertices[np.unique(mesh.faces[ff])],origin,axis)
        ee=cKDTree(profile).query(q)[0]
        if ee.max()>3*precision:continue
        params={"source_measured_meridian":True,"origin":origin,"axis":axis,
                "profile":profile,"outward":bool(f.params["outward"]),
                "source_ring_count":len(profile),"source_fragment_count":len(group)-1,
                "source_vertex_max_mm":float(ee.max())}
        replacements[rid]=(replace(reg,region_id=rid),PrimitiveFit(rid,PrimitiveType.FREEFORM,params,
                     float(np.sqrt(np.mean(ee*ee))),float(ee.max()),1.))
        used.update(group)
    if not replacements:return regions,fits
    staged=[replacements[r.region_id] if r.region_id in replacements else (r,fits[r.region_id])
            for r in regions if r.region_id not in used or r.region_id in replacements]
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
    for i,(r,f) in enumerate(staged):
        rr=replace(r,region_id=i,neighbor_ids=set());out.append(rr);out_fits[i]=replace(f,region_id=i)
        if np.any(labels[rr.face_indices]>=0):raise ValueError("meridian source overlap")
        labels[rr.face_indices]=i
    if np.any(labels<0):raise ValueError("meridian source loss")
    adj=labels[mesh.face_adjacency];boundary=adj[adj[:,0]!=adj[:,1]]
    for a,b in np.unique(np.sort(boundary,axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits
