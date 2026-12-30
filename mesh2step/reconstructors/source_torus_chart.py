"""Recover source-trimmed ring torus charts with a continuous error bound."""
from __future__ import annotations
import numpy as np

def _parameters(fit):
    origin=np.asarray(fit["center"],float)
    axis=np.asarray(fit["axis"],float)
    major,minor=float(fit["major_radius"]),float(fit["minor_radius"])
    norm=float(np.linalg.norm(axis))
    if not np.isfinite(np.r_[origin,axis,major,minor]).all() or norm<1e-12 or not major>minor>0:
        return None
    axis=axis/norm
    seed=np.eye(3)[np.argmin(np.abs(axis))]
    u=np.cross(axis,seed);u/=np.linalg.norm(u)
    return origin,axis,u,np.cross(axis,u),major,minor

def _raw_angles(points,origin,axis,u,v,major):
    d=points-origin
    z=d@axis
    radial=d-z[:,None]*axis
    rho=np.linalg.norm(radial,axis=1)
    if np.any(rho<=1e-10):return None
    return np.column_stack((np.arctan2(radial@v,radial@u),np.arctan2(z,rho-major)))

def _unwrap(a):
    a=np.mod(a,2*np.pi)
    order=np.sort(a)
    gaps=np.diff(np.r_[order,order[0]+2*np.pi])
    start=order[(int(np.argmax(gaps))+1)%len(order)]
    return np.mod(a-start,2*np.pi)+start

def _continuous_torus_bound(uv,xyz,origin,axis,u,v,major,minor,limit,*,max_depth=14,max_triangles=300000):
    """Error for the affine barycentric map between paired source and UV triangles.

    Taylor's theorem yields a rigorous norm bound using global Hessian
    component bounds R+r, r, r. Adaptive paired bisection retains the
    original triangle domain and exact boundary; no source point moves.
    """
    p=np.asarray(uv,float);q=np.asarray(xyz,float);checked=0;maximum=0.
    for depth in range(max_depth+1):
        checked+=len(p)
        if checked>max_triangles:return None
        ca=np.cos(p[:,:,0,None]);sa=np.sin(p[:,:,0,None])
        cb=np.cos(p[:,:,1,None]);sb=np.sin(p[:,:,1,None])
        pred=origin+(major+minor*cb)*(ca*u+sa*v)+minor*sb*axis
        err=np.linalg.norm(pred-q,axis=2).max(1)
        if not np.isfinite(err).all() or np.any(err>limit):return None
        w=np.ptp(p,axis=1)
        bound=err+.5*((major+minor)*w[:,0]**2+2*minor*w[:,0]*w[:,1]+minor*w[:,1]**2)
        bad=bound>limit
        if np.any(~bad):maximum=max(maximum,float(bound[~bad].max()))
        if not np.any(bad):return {"continuous_torus_bound_mm":maximum,"triangles_checked":checked,"maximum_depth":depth}
        p=p[bad];q=q[bad]
        if depth==max_depth or checked+2*len(p)>max_triangles:return None
        dv=np.roll(p,-1,axis=1)-p
        edge=np.argmax((major+minor)*dv[:,:,0]**2+minor*dv[:,:,1]**2,axis=1)
        i=np.arange(len(p));a,b,c=p[i,edge],p[i,(edge+1)%3],p[i,(edge+2)%3];x,y,z=q[i,edge],q[i,(edge+1)%3],q[i,(edge+2)%3]
        mid=(a+b)*.5;mid_xyz=(x+y)*.5
        p=np.concatenate((np.stack((a,mid,c),1),np.stack((mid,b,c),1)))
        q=np.concatenate((np.stack((x,mid_xyz,z),1),np.stack((mid_xyz,y,z),1)))
    return None

def torus_source_spec(vertices,triangles,fit,tol):
    from OCP.Geom import Geom_ToroidalSurface
    from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
    from .source_analytic_charts import _loops_for_chart
    params=_parameters(fit)
    if params is None:return None
    origin,axis,u,v,major,minor=params
    ids=np.unique(triangles)
    raw=_raw_angles(vertices[ids],origin,axis,u,v,major)
    if raw is None:return None
    uv=np.column_stack((_unwrap(raw[:,0]),_unwrap(raw[:,1])))
    if np.any(np.ptp(uv,axis=0)>np.pi*1.35):return None
    triuv=uv[np.searchsorted(ids,triangles)]
    if np.any(np.ptp(triuv,axis=1)>np.pi*.75):return None
    continuous=_continuous_torus_bound(triuv,vertices[triangles],*params,tol*.8)
    if continuous is None:return None
    a=triuv[:,1]-triuv[:,0];b=triuv[:,2]-triuv[:,0];sign=a[:,0]*b[:,1]-a[:,1]*b[:,0]
    if np.any(np.abs(sign)<1e-12):return None
    winding=1 if sign.sum()>0 else -1
    loops=_loops_for_chart(vertices,triangles,uv,ids,winding,tol)
    if loops is None:return None
    surface=Geom_ToroidalSurface(gp_Ax3(gp_Pnt(*origin),gp_Dir(*axis),gp_Dir(*u)),major,minor)
    return (surface,loops,winding<0),continuous

def partition_torus_source(mesh,ix,fit,tol):
    from .source_analytic_charts import _connected_indices
    params=_parameters(fit)
    if params is None:return None
    triangles=mesh.faces[ix]
    # Split only actual connected whole source facets, never intersect/create triangles.
    ans=torus_source_spec(mesh.vertices,triangles,fit,tol)
    if ans is not None:return [(ix,ans[0])],[{"source_triangles":len(ix),**ans[1]}]
    uv=_raw_angles(mesh.vertices[triangles].mean(1),*params[:5])
    if uv is None:return None
    uv=np.mod(uv,2*np.pi)
    for count in ((2,1),(1,2),(2,2),(4,2),(2,4),(4,4),(8,4),(4,8),(8,8)):
        label=np.floor(uv[:,0]*count[0]/(2*np.pi)).astype(int)*count[1]+np.floor(uv[:,1]*count[1]/(2*np.pi)).astype(int)
        results=[];proofs=[]
        for tag in np.unique(label):
            for part in _connected_indices(mesh,ix[label==tag]):
                ans=torus_source_spec(mesh.vertices,mesh.faces[part],fit,tol)
                if ans is None:break
                results.append((part,ans[0]))
                proofs.append({"source_triangles":len(part),**ans[1]})
            else:continue
            break
        else:
            if results and np.array_equal(np.sort(np.concatenate([i for i,_ in results])),np.sort(ix)):return results,proofs
    return None
