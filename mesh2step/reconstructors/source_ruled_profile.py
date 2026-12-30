""" source-measured two-station extruded strip reconstruction."""
from __future__ import annotations
import numpy as np

def measured_ruled_strip_spec(vertices,triangles,tolerance_mm):
    """Return original-index trim for two identical open profile stations.

    Two planes and one-to-one corresponding source vertices are required.
    Every original triangle must cover one measured profile segment; no
    interpolation of a gap or invented material is permitted.
    """
    from scipy.spatial import cKDTree
    from scipy.interpolate import make_interp_spline
    from .organic_surface import _trace_patch_boundary_loops
    from OCP.Geom import Geom_BSplineSurface
    try:
        from OCP.TColgp import TColgp_Array2OfPnt as Array2
        from OCP.TColStd import TColStd_Array1OfReal as Array1Real,TColStd_Array1OfInteger as Array1Int
    except ImportError:
        from OCP.collections import Array2_gp_Pnt as Array2,Array1_double as Array1Real,Array1_int as Array1Int
    from OCP.gp import gp_Pnt
    v=np.asarray(vertices,float);t=np.asarray(triangles,int)
    if not 8<=len(t)<=5000 or tolerance_mm<=0:return None
    ids=np.unique(t);q=v[ids];tol=min(1e-4,tolerance_mm*.01)
    for ax in range(3):
        dims=[i for i in range(3) if i!=ax]
        lo=q[:,ax].min();hi=q[:,ax].max()
        if hi-lo<10*tol:continue
        keys,inv,cnt=np.unique(np.round(q[:,dims]/tol).astype(np.int64),axis=0,return_inverse=True,return_counts=True)
        if len(keys)<4 or not np.all(cnt==2):continue
        order_indices=np.argsort(inv).reshape(-1,2);pairs=q[order_indices]
        if np.max(np.linalg.norm(pairs[:,0,dims]-pairs[:,1,dims],axis=1))>tol:continue
        if np.min(np.abs(pairs[:,0,ax]-pairs[:,1,ax]))<10*tol:continue
        lower=ids[order_indices[np.arange(len(keys)),np.argmin(pairs[:,:,ax],axis=1)]]
        ring={int(i):int(k) for i,k in zip(ids,inv)}
        break
    else:return None
    ri=np.array([[ring[int(i)] for i in tri] for tri in t])
    pair_counts={}
    for tri in ri:
        p=tuple(sorted(set(tri)))
        if len(p)!=2:return None
        pair_counts[p]=pair_counts.get(p,0)+1
    if len(pair_counts)!=len(lower)-1 or any(a!=2 for a in pair_counts.values()):return None
    neighbors=[[] for _ in lower]
    for a,b in pair_counts:neighbors[a].append(b);neighbors[b].append(a)
    ends=[i for i,a in enumerate(neighbors) if len(a)==1]
    if len(ends)!=2 or any(len(x)>2 or not x for x in neighbors):return None
    order=[ends[0]]
    while len(order)<len(lower):
        a=[i for i in neighbors[order[-1]] if i not in order]
        if len(a)!=1:return None
        order.append(a[0])
    loops=_trace_patch_boundary_loops(t)
    if loops is None or len(loops)!=1:return None
    loop=np.asarray(loops[0]);alpha=np.linspace(0,1,9)
    def make(order):
        section=v[lower[np.array(order)]][:,dims];lengths=np.linalg.norm(np.diff(section,axis=0),axis=1)
        if lengths.min()<=tol:return None
        s=np.r_[0,np.cumsum(lengths)]
        sp=make_interp_spline(s,section,k=3)
        sw=s[:-1,None]+lengths[:,None]*alpha
        ref=section[:-1,None,:]+(section[1:]-section[:-1])[:,None,:]*alpha[None,:,None]
        err=np.linalg.norm(sp(sw)-ref,axis=2)
        if err.max()>tolerance_mm*.45:return None
        mapping={index:float(s[i]) for i,index in enumerate(order)}
        uv=np.array([[mapping[ring[int(i)]],v[i,ax]-lo] for i in loop])
        area=.5*np.sum(uv[:,0]*np.roll(uv[:,1],-1)-uv[:,1]*np.roll(uv[:,0],-1))
        if area<=0:return None
        from shapely.geometry import Polygon
        uvtri=np.array([[[mapping[ring[int(i)]],v[i,ax]-lo] for i in tri] for tri in t])
        ab,ac=uvtri[:,1]-uvtri[:,0],uvtri[:,2]-uvtri[:,0]
        signed=(ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0])*.5
        poly=Polygon(uv)
        if not poly.is_valid or np.any(signed<=1e-10) or abs(poly.area-signed.sum())>max(1e-6,poly.area*1e-7):return None
        # Native control points bounded by source extent in its two measured directions.
        cp=sp.c
        if np.max(np.maximum(cp-section.max(0),section.min(0)-cp))>tolerance_mm*.5:return None
        knots,mult=np.unique(sp.t,return_counts=True);u=Array1Real(1,len(knots));um=Array1Int(1,len(knots))
        for i,(k,m) in enumerate(zip(knots,mult),1):u.SetValue(i,float(k));um.SetValue(i,int(m))
        vc=Array1Real(1,2);vm=Array1Int(1,2);vc.SetValue(1,0.);vc.SetValue(2,float(hi-lo));vm.SetValue(1,2);vm.SetValue(2,2)
        poles=Array2(1,len(cp),1,2)
        for i,p in enumerate(cp,1):
            xyz=np.zeros(3);xyz[dims]=p;xyz[ax]=lo;poles.SetValue(i,1,gp_Pnt(*xyz));xyz[ax]=hi;poles.SetValue(i,2,gp_Pnt(*xyz))
        surf=Geom_BSplineSurface(poles,u,vc,um,vm,3,1,False,False)
        return surf,loop,uv
    return make(order) or make(order[::-1])
