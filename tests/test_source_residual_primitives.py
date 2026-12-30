import numpy as np
import trimesh
from types import SimpleNamespace
from mesh2step.reconstructors.source_residual_primitives import recover_residual_primitives,extend_source_charts
from mesh2step.reconstructors.source_analytic_charts import _cylinder_spec


def side_mesh(profile, height=12.):
    xy=np.asarray(profile,float);n=len(xy)
    v=np.vstack((np.c_[xy,np.zeros(n)],np.c_[xy,np.full(n,height)]))
    faces=[]
    for i in range(n):
        j=(i+1)%n
        faces.extend(([i,j,j+n],[i,j+n,i+n]))
    t=trimesh.Trimesh(v,np.array(faces),process=False)
    return SimpleNamespace(vertices=t.vertices,faces=t.faces,face_normals=t.face_normals,
        face_areas=t.area_faces,face_adjacency=t.face_adjacency)


def circle(radius,count):
    theta=np.arange(count)*2*np.pi/count
    return np.c_[radius*np.cos(theta),radius*np.sin(theta)]


def test_dense_source_cylinder_proved_and_exact_coverage():
    m=side_mesh(circle(8,96))
    ix=np.arange(len(m.faces))
    specs,left,proofs=recover_residual_primitives(m,ix,.035)
    assert len(specs)>0 and len(left)==0
    assert all(p['kind']=='cylinder' for p in proofs)
    assert np.array_equal(np.sort(np.concatenate([k for k,_ in specs])),ix)
    assert all(abs(p['radius_mm']-8)<1.e-5 for p in proofs)


def test_coarse_stock_ring_not_promoted_to_analytic_or_plane():
    m=side_mesh(circle(8,8))
    ix=np.arange(len(m.faces))
    specs,left,proofs=recover_residual_primitives(m,ix,.035)
    assert not specs and not proofs
    assert np.array_equal(left,ix)


def test_rounded_rectangle_broad_planes_distinct_from_fillet_stations():
    xy=[]
    for center,start in [((5,3),0),((-5,3),90),((-5,-3),180),((5,-3),270)]:
        # corners: counterclockwise around actual rounded rectangle
        th=np.deg2rad(np.linspace(start,start+90,25))
        xy.extend(np.c_[center[0]+.6*np.cos(th),center[1]+.6*np.sin(th)])
    m=side_mesh(xy,10.)
    ix=np.arange(len(m.faces))
    specs,left,proofs=recover_residual_primitives(m,ix,.035)
    planes=[p for p in proofs if p['kind']=='plane']
    assert len(planes)==4
    assert all(p['source_triangles']==2 for p in planes)
    assert np.array_equal(np.sort(np.concatenate([k for k,_ in specs]+[left])),ix)
    # Broad planes obstructed the initial radius hypothesis. Removing
    # only those proven stations permits a second measured pass.
    more,remaining,curves=recover_residual_primitives(m,left,.035)
    assert not len(remaining)
    assert len(curves)==4 and all(p['kind']=='cylinder' for p in curves)
    assert all(abs(p['radius_mm']-.6)<1.e-6 for p in curves)
    assert np.array_equal(np.sort(np.concatenate([k for k,_ in specs+more])),ix)


def test_analytic_extension_only_over_adjacent_eligible_source():
    m=side_mesh(circle(8,96))
    ix=np.arange(20)
    f={'origin':np.zeros(3),'axis':np.array([0.,0.,1.]),'radius':8.}
    spec=_cylinder_spec(m.vertices,m.faces[ix],f,.035)
    assert spec is not None
    # 20/21 are adjacent, 100/101 are disconnected within the candidate
    # source subset. They cannot be claimed just because they fit.
    result,left,proof=extend_source_charts(m,[(ix,spec)],np.array([20,21,100,101]),.035)
    assert len(result)==1 and np.array_equal(left,[100,101])
    assert np.array_equal(result[0][0],np.arange(22))
    assert proof[0]['added_source_triangles']==2
