"""Measured source chart support; native candidates require independent readback."""
from __future__ import annotations
import numpy as np

def fit_measured_heightfield(uvw, boundary_uvw, tolerance, *, sizes=(8,12,16,24,32,48,64,96), bounded_height=False, source_triangles=None, proof_limit_mm=None,require_continuous_proof=False):
    """Fit tensor-product cubic spline to actual source witnesses.

    The height chart is not a mesh simplification. No source observations are
    dropped; the independent trim, bidirectional and topology gates still apply.
    """
    from scipy.interpolate import BSpline
    from scipy.sparse import csr_matrix, eye, diags, kron
    from scipy.sparse.linalg import spsolve
    from OCP.Geom import Geom_BSplineSurface
    try:
        from OCP.TColgp import TColgp_Array2OfPnt
        from OCP.TColStd import TColStd_Array1OfReal,TColStd_Array1OfInteger
    except ImportError:
        from OCP.collections import Array2_gp_Pnt as TColgp_Array2OfPnt, Array1_double as TColStd_Array1OfReal, Array1_int as TColStd_Array1OfInteger
    from OCP.gp import gp_Pnt
    if tolerance<=0 or len(uvw)<12 or len(uvw)>600000:return None
    k=3
    uvw=np.asarray(uvw,dtype=float);edge=np.asarray(boundary_uvw,dtype=float)
    values=np.vstack((uvw,edge))
    lo=values[:,:2].min(0);hi=values[:,:2].max(0);span=hi-lo
    if min(span)<1e-6:return None
    norm=np.clip((values[:,:2]-lo)/span,0,1)
    z=values[:,2]
    for n in sizes:
        knots=np.r_[np.zeros(k),np.linspace(0,1,n-k+1),np.ones(k)]
        u=BSpline.design_matrix(norm[:,0],knots,k);v=BSpline.design_matrix(norm[:,1],knots,k)
        a=u.data.reshape(-1,4);b=v.data.reshape(-1,4)
        ix=u.indices.reshape(-1,4);jx=v.indices.reshape(-1,4)
        A=csr_matrix(((a[:,:,None]*b[:,None,:]).ravel(),(ix[:,:,None]*n+jx[:,None,:]).ravel(),np.arange(0,16*(len(values)+1),16)),shape=(len(values),n*n))
        # Edge measurements are especially important for sharing actual topology.
        weights=np.ones(len(values));weights[len(uvw):]=4.
        W=A.multiply(weights[:,None]).tocsr()
        c=A.T@W;rhs=W.T@z
        D=diags([np.ones(n-2),-2*np.ones(n-2),np.ones(n-2)],[0,1,2],shape=(n-2,n))
        dx=kron(eye(n),D);dy=kron(D,eye(n));reg=dx.T@dx+dy.T@dy
        coef=spsolve((c+1e-5*reg+1e-9*eye(n*n)).tocsc(),rhs)
        if not np.all(np.isfinite(coef)):continue
        if bounded_height:
            coef=np.clip(coef,z.min()-tolerance*.15,z.max()+tolerance*.15)
        err=np.abs(A@coef-z)
        if err.max()>tolerance*.7 or (len(edge) and err[len(uvw):].max()>tolerance*.55):continue
        zgrid=coef.reshape(n,n)
        proof=None
        if source_triangles is not None and proof_limit_mm is not None:
            from .source_chart_bound import height_error_bound
            try:
                proof=height_error_bound(source_triangles,zgrid,lo[0]+knots*span[0],lo[1]+knots*span[1],proof_limit_mm)
            except (ValueError, ArithmeticError, MemoryError):
                proof=None
            if require_continuous_proof and proof is None:return None
        unique,mult=np.unique(knots,return_counts=True)
        au=TColStd_Array1OfReal(1,len(unique));av=TColStd_Array1OfReal(1,len(unique));am=TColStd_Array1OfInteger(1,len(unique))
        for i,(p,m) in enumerate(zip(unique,mult),1):
            au.SetValue(i,float(lo[0]+p*span[0]));av.SetValue(i,float(lo[1]+p*span[1]));am.SetValue(i,int(m))
        gr=np.array([knots[i+1:i+k+1].mean() for i in range(n)])
        poles=TColgp_Array2OfPnt(1,n,1,n);zgrid=coef.reshape(n,n)
        for i in range(n):
            for j in range(n):poles.SetValue(i+1,j+1,gp_Pnt(float(lo[0]+gr[i]*span[0]),float(lo[1]+gr[j]*span[1]),float(zgrid[i,j])))
        surf=Geom_BSplineSurface(poles,au,av,am,am,k,k,False,False)
        if source_triangles is not None and proof_limit_mm is not None:
            return surf,float(err.max()),n,proof
        return surf, float(err.max()),n
    return None
