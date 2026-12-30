"""Regression witnesses for source graph reconstructions (not real-data scores)."""
import numpy as np
from mesh2step.reconstructors.source_measured_extrusion import (
    _source_chord_error, _bounded_profile, measured_projected_extrusion_spec,
    recover_projected_extrusion_charts,
)


def unpaired_strip():
    # Original measured profile, long axial extrusion, stations sampled
    # differently on two end chains. No nominal curve is provided.
    x=np.linspace(-6,6,13);y=.06*x*x
    vertices=[];lower=[];upper=[]
    for i in range(len(x)):
        lower.append(len(vertices));vertices.append((x[i],y[i],0.2*x[i]))
        upper.append(len(vertices));vertices.append((x[i],y[i],10+.15*x[i]))
    t=[]
    for i in range(len(x)-1):
        mid=len(vertices);xm=(x[i]+x[i+1])/2;ym=(y[i]+y[i+1])/2
        if i%2==0:
            vertices.append((xm,ym,.2*xm))
            t.extend([(lower[i],mid,upper[i]),(mid,upper[i+1],upper[i]),(mid,lower[i+1],upper[i+1])])
        else:
            vertices.append((xm,ym,10+.15*xm))
            t.extend([(lower[i],lower[i+1],mid),(lower[i],mid,upper[i]),(lower[i+1],upper[i+1],mid)])
    return np.asarray(vertices,float),np.asarray(t,np.int64)


def test_source_chord_checks_between_measured_vertices():
    # Endpoints fit, but a triangle UV edge crosses an intermediate
    # measured profile corner a whole millimeter away. Reject it.
    s=np.array([0.,1.,2.]);xy=np.array([[0.,0.],[1.,1.],[2.,0.]])
    u=np.array([[0.,2.,2.]])
    x=np.array([[[0.,0.],[2.,0.],[2.,0.]]])
    assert _source_chord_error(s,xy,u,x,limit=.03) is None


def test_bounded_profile_uses_compact_corner_knots():
    s=np.array([0.,10.,20.,30.]);xy=np.c_[s,[0.,3.,-3.,0.]]
    curve,bound=_bounded_profile(s,xy,.02)
    assert bound<=.02 and len(curve.c)<20
    q=np.linspace(s[0],s[-1],10001)
    expected=np.c_[q,np.interp(q,s,xy[:,1])]
    assert np.max(np.linalg.norm(curve(q)-expected,axis=1))<=bound+1e-10


def test_measured_unpaired_original_trim_and_continuous_bound():
    from mesh2step.reconstructors.organic_surface import _try_share_source_chart_edges
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    v,t=unpaired_strip();proof=[]
    spec=measured_projected_extrusion_spec(v,t,.035,axis_index=2,proof_records=proof)
    assert spec is not None and proof
    assert proof[0]['source_triangles']==len(t)
    assert proof[0]['continuous_source_bound_mm']<=.035*.8
    shared=_try_share_source_chart_edges([spec],np.empty((0,3),dtype=np.int64),v,.035)
    assert shared is not None and shared[1]['brep_valid']
    assert shared[1]['num_faces']==1
    assert sampled_patch_matches_source(shared[0],v,t,.05,128)


def test_bad_source_nonextrusion_rejected_instead_of_fitting_guessed_profile():
    v,t=unpaired_strip();v[-1,1]+=.7
    proof=[]
    assert measured_projected_extrusion_spec(v,t,.035,axis_index=2,proof_records=proof) is None
    assert not proof


def test_projected_group_keeps_all_unclaimed_source_faces():
    import trimesh
    from types import SimpleNamespace
    v,t=unpaired_strip()
    # Separate non-extruded source triangle must remain untouched.
    v=np.vstack([v,[[20.,0.,0.],[21.,1.,.7],[22.,0.,1.3]]])
    t=np.vstack([t,[[len(v)-3,len(v)-2,len(v)-1]]])
    q=trimesh.Trimesh(v,t,process=False)
    mesh=SimpleNamespace(vertices=q.vertices,faces=q.faces,face_normals=q.face_normals,
                         face_areas=q.area_faces,face_adjacency=q.face_adjacency)
    specs,res,proofs=recover_projected_extrusion_charts(mesh,np.arange(len(t)),.035)
    assert len(specs)>0 and len(proofs)>0 and len(t)-1 in res
    assert np.array_equal(np.sort(np.concatenate([g for g,_ in specs]+[res])),np.arange(len(t)))


def test_required_failed_continuous_proof_does_not_make_native_face(monkeypatch):
    from mesh2step.reconstructors.source_ls_surface import fit_measured_heightfield
    import mesh2step.reconstructors.source_chart_bound as bound
    monkeypatch.setattr(bound,"height_error_bound",lambda *args,**kwargs:None)
    u,v=np.meshgrid(np.linspace(0,1,8),np.linspace(0,1,8))
    source=np.c_[u.ravel(),v.ravel(),np.zeros(u.size)]
    tri=source[[0,1,8]][None,:,:]
    failed=fit_measured_heightfield(source,source[:8],.035,source_triangles=tri,proof_limit_mm=.03,require_continuous_proof=True)
    assert failed is None
    allowed=fit_measured_heightfield(source,source[:8],.035,source_triangles=tri,proof_limit_mm=.03)
    assert allowed is not None and allowed[-1] is None


def test_measured_curvature_gate_does_not_accept_planar_as_new_spline():
    import trimesh
    from types import SimpleNamespace
    v,t=unpaired_strip()
    v[:,1]=0.
    q=trimesh.Trimesh(v,t,process=False)
    mesh=SimpleNamespace(vertices=q.vertices,faces=q.faces,face_normals=q.face_normals,
                         face_areas=q.area_faces,face_adjacency=q.face_adjacency)
    specs,res,proofs=recover_projected_extrusion_charts(mesh,np.arange(len(t)),.035,require_measured_curvature=True)
    assert not specs and not proofs
    assert np.array_equal(res,np.arange(len(t)))


def test_projected_reference_refuses_open_or_small_source_volume():
    from types import SimpleNamespace
    from mesh2step.reconstructors.source_projected_reference import build_projected_source_reference
    assert build_projected_source_reference(SimpleNamespace(faces=np.zeros((13228,3),int),vertices=np.zeros((3,3)),is_watertight=False),.035) is None
    assert build_projected_source_reference(SimpleNamespace(faces=np.zeros((100,3),int),vertices=np.zeros((3,3)),is_watertight=True),.035) is None

def test_measured_oblique_chart_rotates_back_to_original_source_frame():
    from mesh2step.reconstructors.organic_surface import _try_share_source_chart_edges
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    from scipy.spatial.transform import Rotation
    v,t=unpaired_strip();R=Rotation.from_euler('xyz',[.23,.59,.14]).as_matrix()
    v=v@R.T+[150.,20.,-89.]
    proof=[];spec=measured_projected_extrusion_spec(v,t,.035,axis_vector=R[:,2],proof_records=proof)
    assert spec is not None and np.allclose(proof[0]['axis_direction_world'],R[:,2])
    assert proof[0]['continuous_source_bound_mm']<=.028
    shared=_try_share_source_chart_edges([spec],np.empty((0,3),dtype=np.int64),v,.035)
    assert shared is not None and shared[1]['brep_valid']
    assert sampled_patch_matches_source(shared[0],v,t,.05,128)

def test_six_face_measured_cylinder_residual_preserves_other_source_facets():
    import trimesh
    from types import SimpleNamespace
    from mesh2step.core.types import PrimitiveType
    from mesh2step.reconstructors.source_measured_extrusion import recover_residual_measured_cylindrical_strips
    theta=np.linspace(-.2,.2,4);xy=10*np.c_[np.cos(theta),np.sin(theta)]
    v=np.vstack([np.c_[xy,np.zeros(4)],np.c_[xy,np.full(4,10.)],[[20.,0.,0.],[21.,0.,0.],[20.,1.,0.]]])
    t=np.asarray([[a,a+1,a+4] for a in range(3)]+[[a+1,a+5,a+4] for a in range(3)]+[[8,9,10]])
    q=trimesh.Trimesh(v,t,process=False)
    m=SimpleNamespace(vertices=q.vertices,faces=q.faces,face_normals=q.face_normals,face_areas=q.area_faces,face_adjacency=q.face_adjacency)
    r=SimpleNamespace(region_id=6,face_indices=np.arange(6))
    fit=SimpleNamespace(ptype=PrimitiveType.CYLINDER,max_error=.00001,params={'axis':np.array([0.,0.,1.])})
    assert measured_projected_extrusion_spec(v,t[:6],.035,axis_index=2) is None # old default unchanged
    specs,left,proof=recover_residual_measured_cylindrical_strips(m,np.arange(7),[r],{6:fit},.035)
    assert len(specs)==1 and np.array_equal(left,[6])
    assert proof[0]['source_triangles']==6 and proof[0]['continuous_source_bound_mm']<=.028
    # A nominal fitted axis without measured curved source support is not enough.
    fit.params['axis']=np.array([1.,0.,0.])
    s,left,p=recover_residual_measured_cylindrical_strips(m,np.arange(7),[r],{6:fit},.035)
    assert not s and not p and np.array_equal(left,np.arange(7))

def test_freeform_residual_axis_is_measured_not_nominal():
    import trimesh
    from types import SimpleNamespace
    from scipy.spatial.transform import Rotation
    from mesh2step.reconstructors.source_measured_extrusion import recover_residual_measured_cylindrical_strips
    theta=np.linspace(-.2,.2,4);xy=10*np.c_[np.cos(theta),np.sin(theta)]
    v=np.vstack([np.c_[xy,np.zeros(4)],np.c_[xy,np.full(4,10.)]])
    t=np.asarray([[a,a+1,a+4] for a in range(3)]+[[a+1,a+5,a+4] for a in range(3)])
    R=Rotation.from_euler('xyz',[.3,.6,.2]).as_matrix()
    q=trimesh.Trimesh(v@R.T,t,process=False)
    m=SimpleNamespace(vertices=q.vertices,faces=q.faces,face_normals=q.face_normals,face_areas=q.area_faces,face_adjacency=q.face_adjacency)
    s,left,p=recover_residual_measured_cylindrical_strips(m,np.arange(6),[],{},.035,include_freeform=True)
    assert len(s)==len(p)==1 and not len(left)
    assert p[0]['kind']=='measured_residual_freeform_extrusion'
    assert abs(np.dot(p[0]['axis_direction_world'],R[:,2]))>.99999
    assert p[0]['continuous_source_bound_mm']<=.028
    # Exact coplanarity cannot be promoted to a new nonplanar chart.
    v[:,1]=0.;q=trimesh.Trimesh(v,t,process=False)
    m=SimpleNamespace(vertices=q.vertices,faces=q.faces,face_normals=q.face_normals,face_areas=q.area_faces,face_adjacency=q.face_adjacency)
    s,left,p=recover_residual_measured_cylindrical_strips(m,np.arange(6),[],{},.035,include_freeform=True)
    assert not s and not p and len(left)==6

def test_loft_exact_witness_checks_trimmed_face_not_support_plane():
    from types import SimpleNamespace
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Pln, gp_Pnt, gp_Dir
    from mesh2step.reconstructors.brep_builder import _loft_has_gross_exact_source_witness
    plane=gp_Pln(gp_Pnt(0.,0.,0.),gp_Dir(0.,0.,1.))
    left=BRepBuilderAPI_MakeFace(plane,0.,1.,0.,1.).Face()
    right=BRepBuilderAPI_MakeFace(plane,1.,2.,0.,1.).Face()
    # Genuine connected, trimmed planar input, 50 triangles, not just
    # vertices on the unbounded support plane. The distant right portion
    # is missing from a candidate containing only the left trim.
    v=np.array([(i/2.5,j/5.,0.) for j in range(6) for i in range(6)])
    f=[]
    for j in range(5):
        for i in range(5):
            a=j*6+i;f.extend([(a,a+1,a+7),(a,a+7,a+6)])
    mesh=SimpleNamespace(vertices=v,faces=np.asarray(f))
    region=SimpleNamespace(face_indices=np.arange(len(f)))
    assert _loft_has_gross_exact_source_witness([left],region,mesh,.1)
    assert not _loft_has_gross_exact_source_witness([left,right],region,mesh,.1)
    mesh.vertices[:,2]=.09
    assert not _loft_has_gross_exact_source_witness([left,right],region,mesh,.1)
    mesh.vertices[:,2]=.25
    assert _loft_has_gross_exact_source_witness([left,right],region,mesh,.1)
    # The early gate is not a source acceptance gate, and stays off for
    # unsupported patch sizes so ordinary independent sampling continues.
    region.face_indices=region.face_indices[:8]
    assert not _loft_has_gross_exact_source_witness([left],region,mesh,.1)
