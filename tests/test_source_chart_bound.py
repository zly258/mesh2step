import numpy as np
from mesh2step.reconstructors.source_chart_bound import height_error_bound

def test_continuous_graph_height_proof_exact_linear_source():
    k=np.r_[np.zeros(4),np.ones(4)]
    # Greville controls are affine, so the native cubic is z=u+2*v.
    uv=np.linspace(0,1,4)
    c=uv[:,None]+2*uv[None,:]
    tri=np.array([[[0.,0.,0.],[1.,0.,1.],[0.,1.,2.]],[[1.,0.,1.],[1.,1.,3.],[0.,1.,2.]]])
    q=height_error_bound(tri,c,k,k,.001)
    assert q is not None and q['continuous_height_bound_mm']<1e-9

def test_continuous_graph_rejects_spike_between_source_vertices():
    k=np.r_[np.zeros(4),np.ones(4)]
    c=np.zeros((4,4));c[1:3,1:3]=1.
    tri=np.array([[[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]],[[1.,0.,0.],[1.,1.,0.],[0.,1.,0.]]])
    assert height_error_bound(tri,c,k,k,.05) is None

def test_proof_refuses_non_c2_interior_knot_and_outside_domain():
    k=np.r_[np.zeros(4),.5,.5, np.ones(4)]
    c=np.zeros((6,6))
    tri=np.array([[[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]]])
    assert height_error_bound(tri,c,k,k,.05) is None
    k=np.r_[np.zeros(4),np.ones(4)]
    tri[0,1,0]=1.01
    assert height_error_bound(tri,np.zeros((4,4)),k,k,.05) is None

def test_anisotropic_bound_on_nonuniform_knots():
    from scipy.interpolate import BSpline
    uk=np.r_[np.zeros(4),1.,3.,7.,np.repeat(10.,4)]
    vk=np.r_[np.zeros(4),.02,.04,.07,np.repeat(.1,4)]
    n=len(uk)-4
    # Smooth but strongly anisotropic, with nonuniform parameter cells.
    cu=np.array([uk[i+1:i+4].mean() for i in range(n)])
    cv=np.array([vk[i+1:i+4].mean() for i in range(n)])
    c=.01*cu[:,None]**2+.2*cv[None,:]**2+.005*cu[:,None]*cv[None,:]
    def evaluate(uv):
        x=BSpline.design_matrix(uv[:,0],uk,3).toarray()
        y=BSpline.design_matrix(uv[:,1],vk,3).toarray()
        return np.einsum('ij,jk,ik->i',x,c,y)
    tri=np.array([[[1.,.005],[7.,.006],[2.,.09]]])
    # Use a moderate tolerance to require real subdivision but allow the
    # measured affine source height approximation.
    xyz=np.concatenate((tri,evaluate(tri.reshape(-1,2)).reshape(1,3,1)),axis=2)
    proof=height_error_bound(xyz,c,uk,vk,.15)
    assert proof is not None
    w=np.random.default_rng(42).dirichlet(np.ones(3),size=8192)
    q=w@xyz[0]
    err=np.abs(evaluate(q[:,:2])-q[:,2]).max()
    assert err<=proof["continuous_height_bound_mm"]+1e-10
