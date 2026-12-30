""" smooth ruled source trim with independently sampled stations."""
from __future__ import annotations
import numpy as np

def measured_unpaired_ruled_spec(vertices,triangles,tolerance_mm):
    from scipy.interpolate import BSpline
    from shapely.geometry import Polygon
    from .organic_surface import _trace_patch_boundary_loops
    from OCP.Geom import Geom_BSplineSurface
    try:
        from OCP.TColgp import TColgp_Array2OfPnt as Array2
        from OCP.TColStd import TColStd_Array1OfReal as Array1Real,TColStd_Array1OfInteger as Array1Int
    except ImportError:
        from OCP.collections import Array2_gp_Pnt as Array2,Array1_double as Array1Real,Array1_int as Array1Int
    from OCP.gp import gp_Pnt
    t=np.asarray(triangles,dtype=int);v=np.asarray(vertices,float)
    if not 8<=len(t)<=5000:return None
    data=v[t];norm=np.cross(data[:,1]-data[:,0],data[:,2]-data[:,0]);norm/=np.linalg.norm(norm,axis=1)[:,None]
    ax=int(np.argmin(np.max(np.abs(norm),axis=0)))
    if np.max(np.abs(norm[:,ax]))>1e-4:return None
    dims=[i for i in range(3) if i!=ax]
    ids=np.unique(t);q=v[ids];lo,hi=q[:,ax].min(),q[:,ax].max()
    if hi-lo<10*tolerance_mm:return None
    loops=_trace_patch_boundary_loops(t)
    if loops is None or len(loops)!=1:return None
    loop=np.asarray(loops[0]);b=v[loop]
    # Two axial end chains, separated by two actual source end edges.
    upper=b[:,ax]>(hi+lo)*.5
    changes=np.flatnonzero(upper!=np.roll(upper,-1))
    if len(changes)!=2:return None
    k0=(changes[0]+1)%len(loop);k1=(changes[1]+1)%len(loop)
    a=np.roll(loop,-k0);n=(k1-k0)%len(loop);chains=[a[:n],a[n:][::-1]]
    if min(map(len,chains))<4:return None
    if np.linalg.norm(v[chains[0][0],dims]-v[chains[1][0],dims])>tolerance_mm or np.linalg.norm(v[chains[0][-1],dims]-v[chains[1][-1],dims])>tolerance_mm:return None
    ref=v[max(chains,key=len)][:,dims];d=np.diff(ref,axis=0);length=np.linalg.norm(d,axis=1)
    if np.min(length)<1e-7:return None
    s=np.r_[0,np.cumsum(length)]
    # Measure the actual source points from both chains against one reference
    # polyline, not a guessed circle or approximate nominal dimensions.
    xy=q[:,dims];diff=xy[:,None,:]-ref[:-1]
    lam=np.clip(np.einsum('ijk,jk->ij',diff,d)/(length**2),0,1)
    residual=np.linalg.norm(diff-lam[:,:,None]*d,axis=2)
    j=np.argmin(residual,axis=1)
    if np.max(residual[np.arange(len(q)),j])>tolerance_mm*.7:return None
    par=s[j]+length[j]*lam[np.arange(len(q)),j]
    mapping={int(i):float(p) for i,p in zip(ids,par)}
    uv=np.array([[mapping[int(i)],v[i,ax]-lo] for i in loop])
    area=.5*np.sum(uv[:,0]*np.roll(uv[:,1],-1)-uv[:,1]*np.roll(uv[:,0],-1))
    if area<0:par=s[-1]-par;uv[:,0]=s[-1]-uv[:,0];mapping={int(i):float(p) for i,p in zip(ids,par)}
    if not Polygon(uv).is_valid:return None
    # All source triangle samples are evaluated using their projected UV.
    index={int(i):j for j,i in enumerate(ids)}
    uv_tri=np.array([[[par[index[int(i)]],v[i,ax]-lo] for i in tri] for tri in t])
    ab,ac=uv_tri[:,1]-uv_tri[:,0],uv_tri[:,2]-uv_tri[:,0]
    signed=(ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0])*.5
    poly=Polygon(uv)
    if np.any(signed<=1e-10) or abs(poly.area-signed.sum())>max(1e-6,poly.area*1e-7):return None
    source=np.concatenate((q, data.mean(1),(data[:,0]+data[:,1])*.5,(data[:,1]+data[:,2])*.5,(data[:,2]+data[:,0])*.5))
    p=np.concatenate((par,uv_tri[:,:,0].mean(1),(uv_tri[:,0,0]+uv_tri[:,1,0])*.5,(uv_tri[:,1,0]+uv_tri[:,2,0])*.5,(uv_tri[:,2,0]+uv_tri[:,0,0])*.5))
    y=source[:,dims];k=3
    for nctrl in (8,12,16,24,32,48,64,96,128):
        knots=np.r_[np.repeat(0.,k),np.linspace(0,s[-1],nctrl-k+1),np.repeat(s[-1],k)]
        mat=BSpline.design_matrix(np.clip(p,0,s[-1]),knots,k).toarray()
        cp=np.linalg.lstsq(mat,y,rcond=1e-10)[0]
        err=np.linalg.norm(mat@cp-y,axis=1)
        if err.max()>tolerance_mm*.45:continue
        if np.max(np.maximum(cp-y.max(0),y.min(0)-cp))>tolerance_mm*.5:continue
        uq,mult=np.unique(knots,return_counts=True);uk=Array1Real(1,len(uq));um=Array1Int(1,len(uq))
        for i,(u,mm) in enumerate(zip(uq,mult),1):uk.SetValue(i,float(u));um.SetValue(i,int(mm))
        vk=Array1Real(1,2);vm=Array1Int(1,2);vk.SetValue(1,0);vk.SetValue(2,float(hi-lo));vm.SetValue(1,2);vm.SetValue(2,2)
        poles=Array2(1,len(cp),1,2)
        for i,xy in enumerate(cp,1):
            xyz=np.zeros(3);xyz[dims]=xy;xyz[ax]=lo;poles.SetValue(i,1,gp_Pnt(*xyz));xyz[ax]=hi;poles.SetValue(i,2,gp_Pnt(*xyz))
        surf=Geom_BSplineSurface(poles,uk,vk,um,vm,3,1,False,False)

        return surf,loop,uv
    return None
