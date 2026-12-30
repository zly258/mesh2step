"""Measured smooth strip with explicit incompatible source triangle residual."""
from __future__ import annotations
import numpy as np

def measured_smooth_strip_partition(vertices, triangles, tolerance_mm, *, diagnostic=False):
    """Partition only source-supported smooth ruled geometry, retain other faces.

    Original source triangles whose chord error exceeds the local error budget
    are returned individually for separate reconstruction or exact reference.
    """
    from scipy.interpolate import make_interp_spline
    from scipy.spatial import cKDTree
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from shapely.geometry import Polygon
    from .organic_surface import _trace_patch_boundary_loops
    from OCP.Geom import Geom_BSplineSurface
    from OCP.gp import gp_Pnt
    try:
        from OCP.TColgp import TColgp_Array2OfPnt as Array2
        from OCP.TColStd import TColStd_Array1OfReal as Array1Real,TColStd_Array1OfInteger as Array1Int
    except ImportError:
        from OCP.collections import Array2_gp_Pnt as Array2,Array1_double as Array1Real,Array1_int as Array1Int
    v=np.asarray(vertices,float);t=np.asarray(triangles,np.int64)
    if not 300<=len(t)<=100000 or tolerance_mm<=0:return None
    p=v[t];normal=np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]);nn=np.linalg.norm(normal,axis=1)
    if np.any(nn<1e-10):return None
    normal/=nn[:,None];axis=int(np.argmin(np.max(np.abs(normal),axis=0)))
    if np.max(np.abs(normal[:,axis]))>.15:return None
    dims=[i for i in range(3) if i!=axis];ids,iv=np.unique(t,return_inverse=True);iv=iv.reshape(-1,3);q=v[ids]
    lo,hi=q[:,axis].min(),q[:,axis].max()
    if hi-lo<10*tolerance_mm:return None
    loop0=_trace_patch_boundary_loops(t)
    if loop0 is None or len(loop0)!=1:return None
    loop=np.asarray(loop0[0]);b=v[loop];up=b[:,axis]>(lo+hi)*.5;ch=np.flatnonzero(up!=np.roll(up,-1))
    if len(ch)!=2:return None
    k0,k1=(ch+1)%len(loop);a=np.roll(loop,-k0);n=(k1-k0)%len(loop);chains=[a[:n],a[n:][::-1]]
    if min(map(len,chains))<8:return None
    ref=v[max(chains,key=len)][:,dims];ds=np.linalg.norm(np.diff(ref,axis=0),axis=1)
    if np.min(ds)<1e-7:return None
    s=np.r_[0,np.cumsum(ds)];end=s[-1];curve=make_interp_spline(s,ref,k=3);d1=curve.derivative();d2=d1.derivative()
    ss=np.linspace(0,end,min(12000,max(1024,len(ref)*8)));tree=cKDTree(curve(ss))
    def project(xyz):
        xy=xyz[:,dims];_,j=tree.query(xy);u=ss[j]
        for _ in range(8):
            d=curve(u)-xy;a=d1(u);b=d2(u)
            den=np.einsum('ij,ij->i',a,a)+np.einsum('ij,ij->i',d,b)
            if np.any(np.abs(den)<1e-8):return None
            u=np.clip(u-np.einsum('ij,ij->i',d,a)/den,0,end)
        return u,np.linalg.norm(curve(u)-xy,axis=1)
    pr=project(q)
    if pr is None:return None
    u,e=pr
    if e.max()>tolerance_mm*.25:return None
    uv=np.c_[u,q[:,axis]-lo];loopj=np.searchsorted(ids,loop);poly=uv[loopj]
    a=.5*np.sum(poly[:,0]*np.roll(poly[:,1],-1)-poly[:,1]*np.roll(poly[:,0],-1))
    if a<0:
        ref=ref[::-1];curve=make_interp_spline(s[-1]-s[::-1],ref,k=3)
        uv[:,0]=end-uv[:,0]
    if np.max(np.maximum(curve.c-q[:,dims].max(0),q[:,dims].min(0)-curve.c))>tolerance_mm*.5:return None
    triuv=uv[iv];a=triuv[:,1]-triuv[:,0];b=triuv[:,2]-triuv[:,0];ar=(a[:,0]*b[:,1]-a[:,1]*b[:,0])*.5
    if np.any(ar<=1e-10):return None
    # Use actual source triangle barycentric UV; verify actual candidate
    # height/profile against each centroid and three midpoints (not only
    # vertices, which would hide coarse elongated chord deviations).
    err=e[iv].max(1)
    for ww in ([1/3,1/3,1/3],[.5,.5,0],[0,.5,.5],[.5,0,.5]):
        puv=np.einsum('j,ijk->ik',ww,triuv);xyz=np.einsum('j,ijk->ik',ww,p)
        err=np.maximum(err,np.linalg.norm(curve(puv[:,0])-xyz[:,dims],axis=1))
    good=err<=tolerance_mm*.65
    if diagnostic:print("STRIP_CHORDS",len(t),int(good.sum()),int((~good).sum()),float(nn[good].sum()/nn.sum()),float(err.max()),flush=True)
    if nn[good].sum() < nn.sum()*.60:return None
    # Prefer contiguous source intervals rather than many tiny trim holes.
    # Find largest contiguous prefix/suffix separated at an actual source
    # station; it must contain at least 45% of physical area and no bad chord.
    cent=triuv[:,:,0].mean(1)
    if np.any(~good):
        low=cent[~good].min();high=cent[~good].max()
        g1=good&(cent<low);g2=good&(cent>high)
        g=g1 if nn[g1].sum()>=nn[g2].sum() else g2
        if nn[g].sum()>=nn.sum()*.45:good=g
    # Source-index edge adjacency, no guessed connections across holes.
    ed=np.sort(np.concatenate([t[:,[0,1]],t[:,[1,2]],t[:,[2,0]]]),axis=1);owners=np.tile(np.arange(len(t)),3)
    order=np.lexsort((ed[:,1],ed[:,0]));ed=ed[order];ow=owners[order]
    eq=(ed[1:]==ed[:-1]).all(1);a=ow[:-1][eq];b=ow[1:][eq];keep=good[a]&good[b]
    graph=coo_matrix((np.ones(int(keep.sum())),(a[keep],b[keep])),shape=(len(t),len(t)))
    _,lab=connected_components(graph,directed=False);groups=np.unique(lab[good])
    uq,mult=np.unique(curve.t,return_counts=True);uk=Array1Real(1,len(uq));um=Array1Int(1,len(uq))
    for i,(k,m) in enumerate(zip(uq,mult),1):uk.SetValue(i,float(k));um.SetValue(i,int(m))
    vk=Array1Real(1,2);vm=Array1Int(1,2);vk.SetValue(1,0.);vk.SetValue(2,float(hi-lo));vm.SetValue(1,2);vm.SetValue(2,2)
    poles=Array2(1,len(curve.c),1,2)
    for i,xy in enumerate(curve.c,1):
        xyz=np.zeros(3);xyz[dims]=xy;xyz[axis]=lo;poles.SetValue(i,1,gp_Pnt(*xyz));xyz[axis]=hi;poles.SetValue(i,2,gp_Pnt(*xyz))
    surf=Geom_BSplineSurface(poles,uk,vk,um,vm,3,1,False,False)
    accepted=[];covered=np.zeros(len(t),bool);alpha=np.linspace(0,1,9)
    for gid in groups:
        ff=np.flatnonzero((lab==gid)&good)
        if len(ff)<8:continue
        loops=_trace_patch_boundary_loops(t[ff])
        if not loops:continue
        ul=[uv[np.searchsorted(ids,np.asarray(l))] for l in loops]
        sign=np.array([.5*np.sum(a[:,0]*np.roll(a[:,1],-1)-a[:,1]*np.roll(a[:,0],-1)) for a in ul]);out=np.flatnonzero(sign>0)
        if len(out)!=1 or len(loops)>48:continue
        order=[int(out[0])]+[i for i in range(len(loops)) if i!=out[0]]
        polygon=Polygon(ul[order[0]],holes=[ul[i] for i in order[1:]])
        if not polygon.is_valid or abs(polygon.area-ar[ff].sum())>max(1e-5,polygon.area*1e-7):continue
        ok=True
        for l,puv in zip(loops,ul):
            src=v[np.asarray(l)];p3=src[:,None,:]*(1-alpha[None,:,None])+np.roll(src,-1,axis=0)[:,None,:]*alpha[None,:,None];pv=puv[:,None,:]*(1-alpha[None,:,None])+np.roll(puv,-1,axis=0)[:,None,:]*alpha[None,:,None]
            if np.max(np.linalg.norm(curve(pv[:,:,0])-p3[:,:,dims],axis=2))>tolerance_mm*.8:ok=False;break
        if not ok:continue
        spec=(surf,[(np.asarray(loops[i]),ul[i]) for i in order])
        accepted.append((ff,spec));covered[ff]=True
    if not accepted or nn[covered].sum()<nn.sum()*.40:return None
    if diagnostic:print("STRIP_COVERED",len(accepted),int(covered.sum()),int((~covered).sum()),float(nn[covered].sum()/nn.sum()),flush=True)
    return accepted,np.flatnonzero(~covered)
