"""Conservative continuous height-error proof for a single-valued source chart."""
from __future__ import annotations
import numpy as np

def _derivative_controls(c,knots,degree,axis):
    """B-spline derivative control values in physical parameter units."""
    x=np.moveaxis(c,axis,0)
    den=knots[degree+1:degree+len(x)]-knots[1:len(x)]
    if len(den)!=len(x)-1 or np.any(den<=0):raise ValueError("knot derivative domain")
    y=degree*np.diff(x,axis=0)/den.reshape((-1,)+(1,)*(x.ndim-1))
    return np.moveaxis(y,0,axis),knots[1:-1],degree-1

def height_error_bound(triangles,coeff,uk,vk,tol,*,max_depth=16,max_triangles=1200000):
    """Prove a graph-surface height bound over every source triangle.

    Source z is affine in UV on each source triangle. B-spline derivative
    control hull bounds the absolute Hessian; Taylor interpolation remainder
    is <= 1/2 H D² for each triangle. Adaptive subdivisions retain source
    heights exactly. This is a conservative bound, not only a sampled max.
    A failed/oversized proof must fall back to independent geometric checks.
    """
    from scipy.interpolate import BSpline
    p=np.asarray(triangles,float);c=np.asarray(coeff,float)
    uk=np.asarray(uk,float);vk=np.asarray(vk,float)
    if (p.ndim!=3 or p.shape[1:]!=(3,3) or not len(p) or c.ndim!=2
            or min(c.shape)<4 or len(p)>max_triangles or not np.isfinite(tol) or tol<=0
            or not np.isfinite(p).all() or not np.isfinite(c).all()):return None
    pu=3;pv=3;nu,nv=c.shape
    # The proof uses an everywhere C2 cubic graph. Do not apply Taylor
    # arguments across an interior knot where a derivative can jump.
    for knots,n in ((uk,nu),(vk,nv)):
        if knots.ndim!=1 or len(knots)!=n+4 or not np.isfinite(knots).all():return None
        unique,counts=np.unique(knots,return_counts=True)
        if (len(unique)<2 or np.any(np.diff(knots)<0) or counts[0]!=4
                or counts[-1]!=4 or np.any(counts[1:-1]!=1)):return None
    if (p[:,:,0].min()<uk[3]-1e-9 or p[:,:,0].max()>uk[-4]+1e-9
            or p[:,:,1].min()<vk[3]-1e-9 or p[:,:,1].max()>vk[-4]+1e-9):return None
    du,tu,ku=_derivative_controls(c,uk,pu,0);dv,tv,kv=_derivative_controls(c,vk,pv,1)
    duu,tuu,kuu=_derivative_controls(du,tu,ku,0)
    dvv,tvv,kvv=_derivative_controls(dv,tv,kv,1)
    duv,tuv,kuv=_derivative_controls(du,vk,pv,1)
    huu=float(np.abs(duu).max());hvv=float(np.abs(dvv).max());huv=float(np.abs(duv).max())
    h=max(huu+huv,hvv+huv)
    if not np.isfinite(h):return None
    # Derivative control hull restricted to each genuine knot cell is
    # often much smaller than the untrimmed global extrapolation hull.
    us=np.unique(uk);vs=np.unique(vk)
    um=(us[:-1]+us[1:])*.5;vm=(vs[:-1]+vs[1:])*.5
    def cell_max(controls,tu,degree_u,tv,degree_v):
        ui=np.clip(np.searchsorted(tu,um,side="right")-1-degree_u,0,controls.shape[0]-degree_u-1)
        vi=np.clip(np.searchsorted(tv,vm,side="right")-1-degree_v,0,controls.shape[1]-degree_v-1)
        out=np.zeros((len(ui),len(vi)))
        for i in range(degree_u+1):
            for j in range(degree_v+1):
                out=np.maximum(out,np.abs(controls[ui[:,None]+i,vi[None,:]+j]))
        return out
    huu_grid=cell_max(duu,tuu,kuu,vk,pv)
    hvv_grid=cell_max(dvv,uk,pu,tvv,kvv)
    huv_grid=cell_max(duv,tu,ku,tuv,kuv)
    def local_h(p):
        lo=p[:,:,:2].min(1);hi=p[:,:,:2].max(1)
        u0=np.clip(np.searchsorted(us,lo[:,0],"right")-1,0,len(um)-1)
        u1=np.clip(np.searchsorted(us,hi[:,0],"left")-1,0,len(um)-1)
        v0=np.clip(np.searchsorted(vs,lo[:,1],"right")-1,0,len(vm)-1)
        v1=np.clip(np.searchsorted(vs,hi[:,1],"left")-1,0,len(vm)-1)
        u1=np.maximum(u1,u0);v1=np.maximum(v1,v0)
        ranges,inv=np.unique(np.c_[u0,u1,v0,v1],axis=0,return_inverse=True)
        values=np.array([[g[a:b+1,c:d+1].max() for g in (huu_grid,huv_grid,hvv_grid)] for a,b,c,d in ranges])
        return values[inv]
    def z_value(uv):
        u=BSpline.design_matrix(np.clip(uv[:,0],uk[pu],uk[-pu-1]),uk,pu)
        v=BSpline.design_matrix(np.clip(uv[:,1],vk[pv],vk[-pv-1]),vk,pv)
        a=u.data.reshape(-1,4);b=v.data.reshape(-1,4);ix=u.indices.reshape(-1,4);jx=v.indices.reshape(-1,4)
        return np.einsum('ij,ik,ijk->i',a,b,c[ix[:,:,None],jx[:,None,:]])
    proof=0.;checked=0
    # The rectangular coordinate spans conservatively bound the Taylor
    # remainder over each triangle, even for obtuse/anisotropic triangles.
    for depth in range(max_depth+1):
        checked+=len(p)
        if checked>max_triangles:return None
        xyz=p.reshape(-1,3);actual=z_value(xyz[:,:2])
        e=np.abs(actual-xyz[:,2]).reshape(-1,3).max(1)
        hh=local_h(p)
        span=np.ptp(p[:,:,:2],axis=1)
        bound=e+.5*(hh[:,0]*span[:,0]**2+2*hh[:,1]*span[:,0]*span[:,1]+hh[:,2]*span[:,1]**2)
        if np.any(e>tol):return None
        good=bound<=tol
        if np.any(good):proof=max(proof,float(bound[good].max()))
        hh=hh[~good]
        p=p[~good]
        if not len(p):return {"continuous_height_bound_mm":proof,"global_hessian_bound":h,"triangles_checked":checked,"maximum_depth":depth}
        if depth==max_depth or checked+2*len(p)>max_triangles:return None
        # Bisect the edge with largest anisotropic Taylor contribution.
        # Splitting a long skinny source triangle into four tiny-width
        # children wastes the proof budget without reducing its long span.
        delta=np.roll(p[:,:,:2],-1,axis=1)-p[:,:,:2]
        score=hh[:,0,None]*delta[:,:,0]**2+2*hh[:,1,None]*np.abs(delta[:,:,0]*delta[:,:,1])+hh[:,2,None]*delta[:,:,1]**2
        edge=np.argmax(score,axis=1);i=np.arange(len(p))
        a=p[i,edge];b=p[i,(edge+1)%3];c0=p[i,(edge+2)%3];mid=(a+b)*.5
        p=np.concatenate((np.stack((a,mid,c0),1),np.stack((mid,b,c0),1)))
    return None
