"""Measured radial NURBS bands: preserve a non-ideal cylindrical source.

A coarse or noisy polygon ring cannot always be returned as an ideal
cylinder at the user's requested mesh fidelity. This source-only fallback
uses 3-D radial ray / triangle intersections to place non-negative
B-spline control poles on the actual mesh. No assumed design radii,
nominal dimensions, filled holes or invented surface intersections.
"""
from __future__ import annotations

import time
import numpy as np


def _cross2(a,b):return a[...,0]*b[...,1]-a[...,1]*b[...,0]


def _ring_ray_samples(loop,directions,tol):
    a=loop[:,:2];b=np.roll(a,-1,axis=0);seg=b-a
    # All azimuths against measured boundary segments. Exactly one
    # intersection (up to a shared vertex) must exist on every ray.
    de=_cross2(directions[:,None,:],seg[None,:,:])
    with np.errstate(divide="ignore",invalid="ignore"):
        s=_cross2(a[None,:,:],directions[:,None,:])/de
        r=_cross2(a,seg)[None,:]/de
    ok=(abs(de)>1e-10)&(s>=-1e-9)&(s<=1+1e-9)&(r>0)
    if np.any(ok.sum(axis=1)==0):return None
    lo=np.min(np.where(ok,r,np.inf),axis=1);hi=np.max(np.where(ok,r,-np.inf),axis=1)
    if np.any(hi-lo>tol*.001):return None
    axial=loop[:,2]+np.where(ok,s,0.)*(np.roll(loop[:,2],-1)-loop[:,2])
    return np.c_[np.where(ok,r,0.).sum(axis=1)/ok.sum(axis=1),
                 np.where(ok,axial,0.).sum(axis=1)/ok.sum(axis=1)]


def _source_ray_grid(tv,pv,qv,nu,nv,tol,deadline,degree=3):
    """Periodic angular grid and clamped axial Greville samples."""
    u=np.linspace(0.,2*np.pi,nu,endpoint=False)
    directions=np.c_[np.cos(u),np.sin(u)]
    lower=_ring_ray_samples(pv,directions,tol);upper=_ring_ray_samples(qv,directions,tol)
    if lower is None or upper is None or np.min(upper[:,1]-lower[:,1])<=tol:return None
    kv=np.linspace(0.,1.,nv-degree+1)
    expanded=np.r_[np.repeat(kv[0],degree+1),kv[1:-1],np.repeat(kv[-1],degree+1)]
    vs=np.array([expanded[j+1:j+degree+1].mean() for j in range(nv)])
    X=np.zeros((nu,nv,3))
    X[:,0,:2]=lower[:,0,None]*directions;X[:,0,2]=lower[:,1]
    X[:,-1,:2]=upper[:,0,None]*directions;X[:,-1,2]=upper[:,1]
    a,b,c=tv[:,0],tv[:,1],tv[:,2];e=b-a;g=c-a
    normals=np.cross(e,g);ee=np.einsum("ij,ij->i",e,e);gg=np.einsum("ij,ij->i",g,g)
    eg=np.einsum("ij,ij->i",e,g);det=ee*gg-eg*eg
    if np.any(det<=1e-20):return None
    na=np.einsum("ij,ij->i",normals,a)
    ae=np.einsum("ij,ij->i",a,e);ag=np.einsum("ij,ij->i",a,g)
    # Vectorize *all* axial samples at each azimuth; bounded temporary
    # arrays (nv × triangle count), no full mesh-wide search structure.
    eps=max(1e-9,float(np.max(np.abs(tv[:,:,:2])))*1e-10)
    for i,d in enumerate(directions):
        if i%16==0 and time.monotonic()>deadline:return None
        ray=np.r_[d,0.]
        # Conservative angular half-plane rejection. A triangle hit by
        # a radial ray must cross its vertical plane and have at least
        # one vertex in the positive half-space. This omits no possible
        # ray intersection, but avoids the nv × all-source-triangles
        # allocation on every azimuth of a dense measured ring.
        perp=tv[:,:,0]*d[1]-tv[:,:,1]*d[0]
        radial=tv[:,:,0]*d[0]+tv[:,:,1]*d[1]
        ix=np.flatnonzero((perp.min(axis=1)<=eps)&(perp.max(axis=1)>=-eps)&(radial.max(axis=1)>=-eps))
        if not len(ix):return None
        nn=normals[ix];ee_i=ee[ix];gg_i=gg[ix];eg_i=eg[ix];det_i=det[ix]
        ev=e[ix];gv=g[ix]
        rayz=nn@ray
        h=lower[i,1]+vs[1:-1]*(upper[i,1]-lower[i,1]);h=h[:,None]
        with np.errstate(divide="ignore",invalid="ignore"):
            rr=(na[ix][None,:]-h*nn[:,2])/rayz[None,:]
            we=rr*(ev@ray)[None,:]+h*ev[:,2]-ae[ix][None,:]
            wg=rr*(gv@ray)[None,:]+h*gv[:,2]-ag[ix][None,:]
            w0=(we*gg_i-wg*eg_i)/det_i;w1=(wg*ee_i-we*eg_i)/det_i
        valid=(abs(rayz)>1e-12)&(rr>0)&(w0>=-1e-7)&(w1>=-1e-7)&(w0+w1<=1+1e-7)
        count=valid.sum(axis=1)
        if np.any(count==0):return None
        lo=np.min(np.where(valid,rr,np.inf),axis=1);hi=np.max(np.where(valid,rr,-np.inf),axis=1)
        # Refuse genuinely separate radial sheets instead of averaging.
        if np.any(hi-lo>tol*.01):return None
        rad=np.where(valid,rr,0.).sum(axis=1)/count
        X[i,1:-1,:2]=rad[:,None]*d;X[i,1:-1,2]=h[:,0]
    return X,kv


def _radial_surface_source_witness_reject(surface, vertices, triangles, nu, nv, tolerance):
    """Cheap exact point-to-source rejection before native tessellation.

    The periodic side face covers the entire parameter rectangle. Every
    evaluated surface point belongs to this candidate. If one exceeds
    the requested distance to every measured source triangle, this
    candidate cannot satisfy the final bidirectional fidelity gate.
    A passing screen never certifies the shape; actual meshed audit
    is still mandatory.
    """
    from ..export.step_audit import _surface_distances
    us=np.linspace(0.,1.,min(2*nu,128),endpoint=False)
    vs=np.linspace(0.,1.,min(2*nv,11))
    p=np.array([surface.Value(float(u),float(v)).Coord() for u in us for v in vs])
    if not np.isfinite(p).all():return True
    d=_surface_distances(p,vertices,triangles)
    return bool(not np.isfinite(d).all() or float(d.max())>float(tolerance)+1.e-7)


def _radial_candidate_grids(source_triangle_count, source_annulus, has_interior_vertices):
    """Resolve the measured circumferential chord before axial refinement.

    Sparse two-ring sources have no independent axial observations.
    Trying 49,152 poles for a 32-triangle band makes OCCT meshing
    pathological. Try genuine low-axial measured nets first and bound
    speculative controls by the source complexity. The strict source
    acceptance criteria are unchanged; failed nets are not delivered.
    """
    if source_annulus:
        return ((64,4,2),(128,6,2),(192,8,2),(256,12,2),(384,16,2))
    low=((64,4,2),(128,4,2),(192,6,2),(256,6,2),(384,6,2),(512,8,3))
    wider=((128,12,2),(128,24,2),(256,24,2),(384,32,2),(512,32,3))
    cap=max(4096,min(16384,8*int(source_triangle_count)))
    if not has_interior_vertices:
        return tuple(g for g in low+((256,12,2),(384,12,2),(512,16,3)) if g[0]*g[1]<=cap)
    return tuple(g for g in low+wider if g[0]*g[1]<=cap)


def _translated_source_ring_alignment(vertices, triangles, loops, tolerance):
    """Recover only a unique exact source-topology two-ring translation.

    Both rings must use every source vertex; each adjacent station pair
    must be represented by exactly two original triangles. An arbitrary
    loft correspondence is never inferred from visual similarity.
    """
    a,b=map(lambda x:np.asarray(x,dtype=np.int64),loops)
    n=len(a)
    if not 8<=n<=256 or len(b)!=n or len(vertices)!=2*n or len(triangles)!=2*n:return None
    if len(np.unique(np.r_[a,b]))!=len(vertices):return None
    v=np.asarray(vertices,float);t=np.asarray(triangles,int)
    tol=min(1.e-5,float(tolerance)*.01)
    candidates=[]
    for ring in (b,b[::-1]):
        for shift in range(n):
            y=np.roll(ring,shift)
            delta=v[y]-v[a];translation=delta.mean(0)
            if np.linalg.norm(translation)<=tol or np.max(np.linalg.norm(delta-translation,axis=1))>tol:continue
            u=np.full(len(v),-1,np.int64);h=np.full(len(v),-1,np.int64)
            u[a]=np.arange(n);u[y]=np.arange(n);h[a]=0;h[y]=1
            tt=u[t];hh=h[t]
            # Each source facet contains exactly two adjacent stations
            # and both axial ends. Every quad retains both source halves.
            station=np.sort(tt,axis=1)
            lo=station[:,0];hi=station[:,2]
            ok=((hi-lo==1)|((lo==0)&(hi==n-1)))&(hh.min(1)==0)&(hh.max(1)==1)
            if not np.all(ok):continue
            ids=np.where(hi-lo==1,lo,n-1)
            if not np.all(np.bincount(ids,minlength=n)==2):continue
            uu=np.where((ids[:,None]==n-1)&(tt==0),n,tt)
            uv_area=(uu[:,1]-uu[:,0])*(hh[:,2]-hh[:,0])-(uu[:,2]-uu[:,0])*(hh[:,1]-hh[:,0])
            if np.any(uv_area==0) or not (np.all(uv_area>0) or np.all(uv_area<0)):continue
            candidates.append((a,y.copy(),translation.copy(),bool(uv_area[0]<0)))
    return candidates[0] if len(candidates)==1 else None


def _build_translated_source_ring(vertices,triangles,loops,region,tol,deadline,
                                  source_loop_keys,end_planes):
    """Native periodic spline extrusion of measured translated ring edges.

    Circumferential control poles lie on the observed source chords;
    only two axial rows are needed because source correspondence proves
    translation. Independent source distance and actual B-Rep checks
    remain mandatory. No ideal cylinder or new material is inferred.
    """
    alignment=_translated_source_ring_alignment(vertices,triangles,loops,tol)
    if alignment is None:return None
    a,b,translation,reverse=alignment;v=np.asarray(vertices,float)
    # Preserve exact measured mating planes, not projected guesses.
    for key,ring in zip(source_loop_keys,loops):
        match=(end_planes or {}).get(key)
        if match is not None:
            _,origin,normal=match
            if np.max(np.abs((v[ring]-origin)@normal))>min(1.e-5,tol*.01):return None
    from OCP.Geom import Geom_BSplineSurface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt
    try:
        from OCP.TColgp import TColgp_Array2OfPnt as Array2
        from OCP.TColStd import TColStd_Array1OfReal as Array1Double,TColStd_Array1OfInteger as Array1Int
    except ImportError:
        from OCP.collections import Array2_gp_Pnt as Array2,Array1_double as Array1Double,Array1_int as Array1Int
    from ..export.xde_step_writer import audit_source_occurrence_shape
    n=len(a)
    # Low-degree periodic control net and exactly linear axial basis.
    for div in (8,16,32,64):
        nu=n*div
        if nu>2048 or time.monotonic()>deadline:return None
        try:
            x=np.arange(div)[None,:,None]/div
            rings=[]
            for ring in (a,b):
                q=v[ring]
                rings.append((q[:,None,:]+x*(np.roll(q,-1,axis=0)-q)[:,None,:]).reshape(nu,3))
            arr=Array2(1,nu,1,2)
            for i,(p,q) in enumerate(zip(*rings),1):
                arr.SetValue(i,1,gp_Pnt(*map(float,p)));arr.SetValue(i,2,gp_Pnt(*map(float,q)))
            ku=Array1Double(1,nu+1);mu=Array1Int(1,nu+1)
            for i,x in enumerate(np.linspace(0.,1.,nu+1),1):ku.SetValue(i,float(x));mu.SetValue(i,1)
            kv=Array1Double(1,2);mv=Array1Int(1,2)
            for i,x in enumerate((0.,1.),1):kv.SetValue(i,x);mv.SetValue(i,2)
            surface=Geom_BSplineSurface(arr,ku,kv,mu,mv,2,1,True,False)
            if _radial_surface_source_witness_reject(surface,v,triangles,nu,2,tol):continue
            maker=BRepBuilderAPI_MakeFace(surface,1.e-7)
            if not maker.IsDone():continue
            face=maker.Face()
            if reverse:face.Reverse()
            if not BRepCheck_Analyzer(face).IsValid():continue
            props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props,1.e-3)
            if abs(abs(float(props.Mass()))-region.area)>max(1.e-6,.02*region.area):continue
            if time.monotonic()>deadline:return None
            q=audit_source_occurrence_shape(face,v,triangles,tol)
            if not q.get("verified") or q.get("num_faces")!=1 or q.get("free_edges")!=2 or q.get("invalid_faces"):continue
            return face,{"spline_faces":1,"exact_faceted_triangles":0,
                "source_triangle_coverage":len(triangles),"smooth_source_area_ratio":1.,
                "u_poles":nu,"v_poles":2,"degree":2,
                "source_ruled_translation":translation.tolist()}
        except Exception:continue
    return None


def build_source_radial_nurbs(mesh,region,cfg,max_seconds=8.,end_planes=None,source_annulus=False):
    """One periodic native B-spline side face, only after strict source QA.

    Two complete source loops and an annular triangle topology are
    mandatory. Smooth B-spline control poles are actual measured locations;
    convex-hull interpolation avoids enormous oscillations from global
    spline interpolation. Refine only within bounded pole/time budgets.
    """
    if not cfg.enable_freeform_fallback or cfg.safe_mode or len(region.boundary_loops)!=2:return None
    fids=np.asarray(region.face_indices,dtype=np.int64)
    if not (12 if source_annulus else 20)<=len(fids)<=2500:return None
    tol=float(cfg.rms_threshold_mm); deadline=time.monotonic()+float(max_seconds)
    if tol<=0 or max_seconds<=0:return None
    tri=np.asarray(mesh.faces[fids],dtype=np.int64)
    vids,inv=np.unique(tri.ravel(),return_inverse=True);t=inv.reshape(-1,3)
    v=np.asarray(mesh.vertices[vids],float)
    if not np.isfinite(v).all():return None
    # Euler and edge incidence for a source annulus, not a patch with
    # additional holes/pinched boundaries.
    edge=np.sort(np.concatenate([t[:,[0,1]],t[:,[1,2]],t[:,[2,0]]]),axis=1)
    _,counts=np.unique(edge,axis=0,return_counts=True)
    loops=[np.searchsorted(vids,np.asarray(l,dtype=np.int64)) for l in region.boundary_loops]
    if (len(v)-len(counts)+len(t)!=0 or np.any(counts>2) or sum(counts==1)!=sum(map(len,loops))
            or any(len(l)<(6 if source_annulus else 8) or len(np.unique(l))!=len(l) for l in loops)
            or len(np.intersect1d(*loops))):return None
    if not source_annulus:
        ruled=_build_translated_source_ring(v,t,loops,region,tol,deadline,
            [frozenset(map(int,l)) for l in region.boundary_loops],end_planes)
        if ruled is not None:return ruled
        if time.monotonic()>deadline:return None
    p,q=[v[l] for l in loops];c0=p.mean(axis=0);c1=q.mean(axis=0)
    na=np.linalg.svd(p-c0,full_matrices=False)[2][-1];nb=np.linalg.svd(q-c1,full_matrices=False)[2][-1]
    if np.dot(na,nb)<0:nb=-nb
    if abs(np.dot(na,nb))<.995:return None
    n=na+nb;n/=np.linalg.norm(n)
    if np.dot(c1-c0,n)<0:n=-n
    from .analytic_faces import _orthonormal_axes
    x,y,z=_orthonormal_axes(n);o=c0
    uv=np.c_[(v-o)@x,(v-o)@y,(v-o)@z]
    pv,qv=uv[loops[0]],uv[loops[1]]
    source_loop_keys=[frozenset(map(int,l)) for l in region.boundary_loops]
    if qv[:,2].mean()<pv[:,2].mean():
        pv,qv=qv,pv
        source_loop_keys.reverse()
    span=qv[:,2].mean()-pv[:,2].mean()
    if span<=tol or max(np.ptp(pv[:,2]),np.ptp(qv[:,2]))>max(tol*2,span*.30):return None
    tv=uv[t]
    # Work from raw source-only samples. Explicit source-oriented normal
    # direction applied after construction.
    source_centers=v[t].mean(axis=1)-o;rad=source_centers-(source_centers@z)[:,None]*z
    dots=np.einsum("ij,ij->i",mesh.face_normals[fids],rad)
    outward=float(np.sum(dots*mesh.face_areas[fids]))>0
    from OCP.Geom import Geom_BSplineSurface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.gp import gp_Pnt
    try:
        from OCP.TColgp import TColgp_Array2OfPnt as Array2
        from OCP.TColStd import TColStd_Array1OfReal as Array1Double,TColStd_Array1OfInteger as Array1Int
    except ImportError:
        from OCP.collections import Array2_gp_Pnt as Array2,Array1_double as Array1Double,Array1_int as Array1Int
    from ..export.xde_step_writer import audit_source_occurrence_shape
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    from ..core.occ_compat import bbox_bounds
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    source_bounds=np.r_[v.min(0),v.max(0)]
    interior=len(np.unique(np.concatenate(loops)))<len(v)
    # An independently sampled multi-station band in a modest source
    # can genuinely need the previous dense axial net (e.g. a twisted
    # bar). Preserve that native C reference path rather than replace
    # it with facets; the pathological sparse two-ring candidate and
    # large-source speculative fits use the bounded measured route.
    legacy_dense_axial=bool(not source_annulus and interior and len(t)>=500 and len(mesh.faces)<=12000)
    grids=((128,24,2),(256,48,2),(384,80,2),(512,96,3)) if legacy_dense_axial else _radial_candidate_grids(len(t),source_annulus,interior)
    for nu,nv,degree in grids:
        if time.monotonic()>deadline:return None
        try:
            grid=_source_ray_grid(tv,pv,qv,nu,nv,tol,deadline,degree)
            if grid is None:continue
            X,kv=grid;W=o+X[:,:,0,None]*x+X[:,:,1,None]*y+X[:,:,2,None]*z
            for key,index in zip(source_loop_keys,(0,-1)):
                match=(end_planes or {}).get(key)
                if match is not None:
                    _,origin,normal=match
                    W[:,index]-=((W[:,index]-origin)@normal)[:,None]*normal
            arr=Array2(1,nu,1,nv)
            for i,row in enumerate(W,1):
                for j,pp in enumerate(row,1):arr.SetValue(i,j,gp_Pnt(*map(float,pp)))
            ku=Array1Double(1,nu+1);mu=Array1Int(1,nu+1)
            for i,a in enumerate(np.linspace(0.,1.,nu+1),1):ku.SetValue(i,float(a));mu.SetValue(i,1)
            k2=Array1Double(1,len(kv));m2=Array1Int(1,len(kv))
            for i,a in enumerate(kv,1):k2.SetValue(i,float(a));m2.SetValue(i,degree+1 if i in (1,len(kv)) else 1)
            surf=Geom_BSplineSurface(arr,ku,k2,mu,m2,degree,degree,True,False)
            if not legacy_dense_axial:
                if _radial_surface_source_witness_reject(surf,v,t,nu,nv,tol):continue
                if time.monotonic()>deadline:return None
            fm=BRepBuilderAPI_MakeFace(surf,1e-7)
            if not fm.IsDone():continue
            face=fm.Face()
            if not outward:face.Reverse()
            if not BRepCheck_Analyzer(face).IsValid():continue
            # Convex control hull is bounded by actual source samples; still
            # measure actual trimmed CAD topology and compare every source.
            bbox=Bnd_Box();BRepBndLib.AddOptimal_s(face,bbox,False,False)
            if np.max(np.abs(np.asarray(bbox_bounds(bbox))-source_bounds))>tol:continue
            props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props,1e-3)
            if abs(abs(float(props.Mass()))-region.area)>max(1e-6,.02*region.area):continue
            # Use actual native face and spatial source witnesses, not
            # area-weighted points alone (which can miss a local crease).
            if not legacy_dense_axial and time.monotonic()>deadline:return None
            audit=audit_source_occurrence_shape(face,v,t,tol)
            if not audit["verified"]:continue
            return face,{"spline_faces":1,"exact_faceted_triangles":0,"source_triangle_coverage":len(t),
                         "smooth_source_area_ratio":1.,"u_poles":nu,"v_poles":nv,"degree":degree}
        except Exception:
            continue
    return None
