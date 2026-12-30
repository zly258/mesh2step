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


def test_measured_heightfield_extension_reproves_actual_adjacent_source_only():
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from mesh2step.reconstructors.source_residual_primitives import extend_measured_heightfields
    n=9
    u,v=np.meshgrid(np.linspace(-1,1,n),np.linspace(-1,1,n),indexing='ij')
    vertices=np.c_[u.ravel(),v.ravel(),(.15*u*u+.05*v*v+.02*u*v).ravel()]
    triangles=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j;b=a+n
            triangles.extend([(a,b,b+1),(a,b+1,a+1)])
    count=len(triangles);missing=2*(3*(n-1)+3)
    extra=vertices[np.asarray(triangles[missing])]+[5,0,0]
    vertices=np.vstack((vertices,extra))
    triangles=np.asarray(triangles+[tuple(range(n*n,n*n+3))],np.int64)
    t=trimesh.Trimesh(vertices,triangles,process=False)
    m=SimpleNamespace(vertices=t.vertices,faces=t.faces,face_normals=t.face_normals,
        face_areas=t.area_faces,face_adjacency=t.face_adjacency)
    ix=np.delete(np.arange(count),missing);proof=[]
    result=_fit_source_heightfield_patch(m.faces[ix],m.vertices,.035,grid_n=40,
        with_source_trim=True,multi_trim=True,dense=True,proof_records=proof,force_measured_small=True)
    assert result is not None and result[1] is not None and proof
    spec=result[1];old=proof[0]
    specs,left,updates,extension=extend_measured_heightfields(m,[(ix,spec)],np.array([missing,count]),
                                  .035,{id(spec[0]):old})
    assert np.array_equal(left,[count])
    assert np.array_equal(specs[0][0],np.arange(count))
    assert updates[id(old)]['source_triangles']==count
    assert updates[id(old)]['added_source_triangles']==1
    assert updates[id(old)]['continuous_height_bound_mm']<=.035
    assert old['source_triangles']==count-1 # untouched fallback proof
    assert extension[0]['kind']=='measured_heightfield_extension'
    # A geometrically plausible but unproven chart has no authority to
    # consume new source faces.
    unchanged,unclaimed,no_updates,no_proofs=extend_measured_heightfields(
        m,[(ix,spec)],np.array([missing,count]),.035,{})
    assert np.array_equal(unchanged[0][0],ix)
    assert np.array_equal(unclaimed,[missing,count])
    assert not no_updates and not no_proofs

def test_connected_measured_heightfield_group_reproves_complete_source_patch():
    from types import SimpleNamespace
    import trimesh
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from mesh2step.reconstructors.source_residual_primitives import extend_measured_heightfield_groups
    n=9
    u,v=np.meshgrid(np.linspace(-1,1,n),np.linspace(-1,1,n),indexing='ij')
    vertices=np.c_[u.ravel(),v.ravel(),(.15*u*u+.05*v*v+.02*u*v).ravel()]
    triangles=[];missing=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j;b=a+n
            if 3<=i<5 and 3<=j<5:missing.extend((len(triangles),len(triangles)+1))
            triangles.extend([(a,b,b+1),(a,b+1,a+1)])
    count=len(triangles)
    extra=vertices[np.asarray(triangles[missing[0]])]+[5,0,0]
    vertices=np.vstack((vertices,extra))
    triangles=np.asarray(triangles+[tuple(range(n*n,n*n+3))],np.int64)
    t=trimesh.Trimesh(vertices,triangles,process=False)
    m=SimpleNamespace(vertices=t.vertices,faces=t.faces,face_normals=t.face_normals,
        face_areas=t.area_faces,face_adjacency=t.face_adjacency)
    keep=np.setdiff1d(np.arange(count),missing);proof=[]
    r=_fit_source_heightfield_patch(m.faces[keep],m.vertices,.035,grid_n=40,
        with_source_trim=True,multi_trim=True,dense=True,proof_records=proof,
        force_measured_small=True,require_continuous_proof=True)
    assert r is not None and r[1] is not None and proof
    old=proof[0];spec=r[1];residual=np.asarray(missing+[count])
    specs,left,updates,ext=extend_measured_heightfield_groups(m,[(keep,spec)],residual,.035,{id(spec[0]):old})
    assert np.array_equal(left,[count]) and np.array_equal(specs[0][0],np.arange(count))
    assert len(ext)==1 and ext[0]['added_source_triangles']==8
    assert updates[id(old)]['source_triangles']==count
    assert updates[id(old)]['continuous_height_bound_mm']<=.035
    assert old['source_triangles']==count-8
    # Revoke the chart's proven source ownership. No source gets claimed.
    s,l,u,p=extend_measured_heightfield_groups(m,[(keep,spec)],residual,.035,{})
    assert np.array_equal(l,residual) and np.array_equal(s[0][0],keep) and not u and not p

def test_single_measured_boundary_triangle_requires_strong_actual_normal_contact():
    from types import SimpleNamespace
    import trimesh
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from mesh2step.reconstructors.source_residual_primitives import extend_measured_heightfield_groups
    n=9
    u,v=np.meshgrid(np.linspace(-1,1,n),np.linspace(-1,1,n),indexing='ij')
    vertices=np.c_[u.ravel(),v.ravel(),(.04*u*u+.015*v*v+.008*u*v).ravel()]
    triangles=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j;b=a+n
            triangles.extend([(a,b,b+1),(a,b+1,a+1)])
    t=trimesh.Trimesh(vertices,np.asarray(triangles),process=False)
    m=SimpleNamespace(vertices=t.vertices,faces=t.faces,face_normals=t.face_normals.copy(),
        face_areas=t.area_faces,face_adjacency=t.face_adjacency)
    count=len(triangles);missing=2*(n-2)*(n-1)
    contacts=[int(a if b==missing else b) for a,b in m.face_adjacency if missing in (a,b)]
    assert len(contacts)==1 and m.face_normals[missing]@m.face_normals[contacts[0]]>=.995
    keep=np.delete(np.arange(count),missing);proof=[]
    r=_fit_source_heightfield_patch(m.faces[keep],m.vertices,.035,grid_n=40,
        with_source_trim=True,multi_trim=True,dense=True,proof_records=proof,
        force_measured_small=True,require_continuous_proof=True,axis_index=2)
    assert r is not None and r[1] is not None and proof
    spec=r[1];old=proof[0]
    s,l,u,e=extend_measured_heightfield_groups(m,[(keep,spec)],np.array([missing]),.035,{id(spec[0]):old})
    assert not len(l) and np.array_equal(s[0][0],np.arange(count)) and len(e)==1
    assert u[id(old)]['continuous_height_bound_mm']<=.035
    m.face_normals[missing]*=-1
    s,l,u,e=extend_measured_heightfield_groups(m,[(keep,spec)],np.array([missing]),.035,{id(spec[0]):old})
    assert np.array_equal(l,[missing]) and not u and not e


def test_terminal_cylinder_refit_keeps_all_actual_source_triangles():
    from mesh2step.reconstructors.source_residual_primitives import extend_terminal_source_charts
    m=side_mesh(circle(8,96))
    ix=np.arange(20)
    f={'origin':np.zeros(3),'axis':np.array([0.,0.,1.]),'radius':8.}
    spec=_cylinder_spec(m.vertices,m.faces[ix],f,.035)
    assert spec is not None
    a,left,updates,new,proof=extend_terminal_source_charts(m,[(ix,spec)],np.array([20,21,100,101]),.035,{})
    assert np.array_equal(left,[100,101]) and np.array_equal(a[0][0],np.arange(22))
    assert len(proof)==1 and proof[0]['added_source_triangles']==2
    assert not updates and not new
    assert proof[0]['kind']=='terminal_cylinder_refit'


def test_terminal_source_gate_does_not_consume_disconnected_or_reversed_source():
    from mesh2step.reconstructors.source_residual_primitives import extend_terminal_source_charts
    m=side_mesh(circle(8,96));ix=np.arange(20)
    f={'origin':np.zeros(3),'axis':np.array([0.,0.,1.]),'radius':8.}
    spec=_cylinder_spec(m.vertices,m.faces[ix],f,.035)
    assert spec is not None
    m.face_normals=m.face_normals.copy();m.face_normals[20]*=-1
    a,left,updates,new,proof=extend_terminal_source_charts(m,[(ix,spec)],np.array([20,100]),.035,{})
    assert np.array_equal(left,[20,100]) and np.array_equal(a[0][0],ix)
    assert not updates and not new and not proof
    a,left,updates,new,proof=extend_terminal_source_charts(m,[(ix,spec)],np.arange(20,45),.035,{})
    assert np.array_equal(left,np.arange(20,45)) and not proof


def test_terminal_narrow_source_triangle_reproves_trim_without_deletion():
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from mesh2step.reconstructors.source_residual_primitives import extend_terminal_source_charts
    n=9
    u,w=np.meshgrid(np.linspace(-1,1,n),np.linspace(-1,1,n),indexing='ij')
    v=np.c_[u.ravel(),w.ravel(),(.04*u*u+.015*w*w+.008*u*w).ravel()]
    t=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j;b=a+n;t.extend([(a,b,b+1),(a,b+1,a+1)])
    k=2*(3*(n-1)+3);a,b,c=t[k]
    p=(v[a]+v[b])*.5*.995+v[c]*.005;p[2]+=.0005
    v=np.vstack((v,p));d=len(v)-1;t[k]=(a,b,d);t.extend([(b,c,d),(c,a,d)])
    raw=trimesh.Trimesh(v,t,process=False)
    m=SimpleNamespace(vertices=raw.vertices,faces=raw.faces,face_normals=raw.face_normals.copy(),
        face_areas=raw.area_faces,face_adjacency=raw.face_adjacency)
    ix=np.delete(np.arange(len(t)),k);proof=[]
    old=_fit_source_heightfield_patch(m.faces[ix],m.vertices,.035,grid_n=40,with_source_trim=True,
        multi_trim=True,dense=True,axis_index=2,proof_records=proof,force_measured_small=True,
        require_continuous_proof=True)
    assert old is not None and old[1] is not None and proof
    spec=old[1];v0=m.vertices.copy();f0=m.faces.copy()
    a,left,updates,new,ext=extend_terminal_source_charts(m,[(ix,spec)],np.array([k]),.035,{id(spec[0]):proof[0]})
    assert not len(left) and np.array_equal(a[0][0],np.arange(len(t)))
    assert len(ext)==1 and ext[0]['kind']=='terminal_measured_sliver'
    assert .85<=ext[0]['contact_normal_dot']<.97 and ext[0]['source_shared_edges']>=2
    assert ext[0]['continuous_height_bound_mm']<=.035 and ext[0]['source_triangle_altitude_mm']<=.0035
    assert np.array_equal(m.vertices,v0) and np.array_equal(m.faces,f0)
    m.face_normals[k]*=-1
    a,left,updates,new,ext=extend_terminal_source_charts(m,[(ix,spec)],np.array([k]),.035,{id(spec[0]):proof[0]})
    assert np.array_equal(left,[k]) and not ext


def test_connected_normal_svd_only_claims_measured_cylinder_stations():
    from mesh2step.reconstructors.source_residual_primitives import recover_connected_residual_cylinders
    m=side_mesh(circle(8,96))
    ix=np.r_[np.arange(16),np.arange(80,96)]
    specs,left,proofs=recover_connected_residual_cylinders(m,ix,.035)
    assert not len(left) and len(proofs)==2
    assert np.array_equal(np.sort(np.concatenate([k for k,_ in specs])),ix)
    assert all(p['observed_normal_stations']>=4 and abs(p['radius_mm']-8)<1.e-5 for p in proofs)


def test_connected_normal_svd_rejects_coarse_and_degenerate_surface():
    from mesh2step.reconstructors.source_residual_primitives import recover_connected_residual_cylinders
    for m in (side_mesh(circle(8,8)),side_mesh([(0,0),(1,0),(2,0),(3,0),(4,0),(5,0),(6,0),(7,0)])):
        ix=np.arange(len(m.faces))
        specs,left,proofs=recover_connected_residual_cylinders(m,ix,.035)
        assert not specs and not proofs and np.array_equal(left,ix)


def test_shared_owner_terminal_packets_need_actual_contacts_and_complete_source_proof():
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from mesh2step.reconstructors.source_residual_primitives import extend_shared_owner_terminal_packets
    n=9
    u,v=np.meshgrid(np.linspace(-1,1,n),np.linspace(-1,1,n),indexing='ij')
    vertices=np.c_[u.ravel(),v.ravel(),(.1*u*u+.05*v*v+.02*u*v).ravel()]
    triangles=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j;b=a+n
            triangles.extend([(a,b,b+1),(a,b+1,a+1)])
    count=len(triangles);missing=[2*(2*(n-1)+2),2*(5*(n-1)+5)]
    extra=vertices[np.asarray(triangles[missing[0]])]+[5,0,0]
    vertices=np.vstack((vertices,extra));triangles=np.asarray(triangles+[tuple(range(n*n,n*n+3))],np.int64)
    t=trimesh.Trimesh(vertices,triangles,process=False)
    m=SimpleNamespace(vertices=t.vertices,faces=t.faces,face_normals=t.face_normals,face_areas=t.area_faces,face_adjacency=t.face_adjacency)
    keep=np.setdiff1d(np.arange(count),missing);proof=[]
    r=_fit_source_heightfield_patch(m.faces[keep],m.vertices,.035,grid_n=40,with_source_trim=True,multi_trim=True,dense=True,proof_records=proof,force_measured_small=True,require_continuous_proof=True)
    assert r is not None and r[1] is not None and proof
    old=proof[0];s=r[1]
    out,left,updates,ext=extend_shared_owner_terminal_packets(m,[(keep,s)],np.asarray(missing+[count]),.035,{id(s[0]):old})
    assert np.array_equal(left,[count]) and np.array_equal(out[0][0],np.arange(count))
    assert len(ext)==1 and ext[0]['added_source_triangles']==2
    assert updates[id(old)]['continuous_height_bound_mm']<=.035
    assert old['source_triangles']==count-2


def test_terminal_connected_packets_allow_only_real_connected_cylinder_sources():
    from mesh2step.reconstructors.source_residual_primitives import extend_terminal_connected_packets
    m=side_mesh(circle(8,96))
    ix=np.arange(20)
    fit={'origin':np.zeros(3),'axis':np.array([0,0,1.]),'radius':8.}
    spec=_cylinder_spec(m.vertices,m.faces[ix],fit,.035)
    assert spec is not None
    initial_vertices=m.vertices.copy();initial_faces=m.faces.copy()
    out,left,updates,proof=extend_terminal_connected_packets(m,[(ix,spec)],np.array([20,21,22,23,100,101]),.035,{})
    assert np.array_equal(left,[100,101])
    assert np.array_equal(out[0][0],np.arange(24))
    assert sum(p['added_source_triangles'] for p in proof)==4
    assert all(p['kind']=='original_measured_cylinder' for p in proof)
    assert not updates and np.array_equal(initial_vertices,m.vertices) and np.array_equal(initial_faces,m.faces)


def test_terminal_cylinder_slivers_require_actual_trim_proof():
    from mesh2step.reconstructors.source_residual_primitives import extend_terminal_connected_packets
    theta=np.r_[np.arange(10)*.02,.1801,.2,.22]
    m=side_mesh(8.*np.c_[np.cos(theta),np.sin(theta)])
    ix=np.arange(18);residual=np.array([18,19])
    fit={'origin':np.zeros(3),'axis':np.array([0,0,1.]),'radius':8.}
    spec=_cylinder_spec(m.vertices,m.faces[ix],fit,.035)
    assert spec is not None
    out,left,_,proof=extend_terminal_connected_packets(m,[(ix,spec)],residual,.035,{})
    assert not len(left) and np.array_equal(out[0][0],np.arange(20))
    assert sum(p['sliver_source_triangles'] for p in proof)==2
    # A real source fold with an opposed actual normal must never be absorbed.
    altered=SimpleNamespace(**vars(m));altered.face_normals=m.face_normals.copy();altered.face_normals[residual]*=-1.
    out,left,_,proof=extend_terminal_connected_packets(altered,[(ix,spec)],residual,.035,{})
    assert np.array_equal(left,residual) and not proof


def test_dense_terminal_source_group_requires_measured_connected_source_domain():
    from mesh2step.reconstructors.source_residual_primitives import recover_dense_terminal_source_groups
    m=side_mesh(circle(8,96));ix=np.arange(20)
    fit={'origin':np.zeros(3),'axis':np.array([0.,0.,1.]),'radius':8.}
    spec=_cylinder_spec(m.vertices,m.faces[ix],fit,.035)
    assert spec is not None
    out,left,updates,new,proof=recover_dense_terminal_source_groups(m,[(ix,spec)],np.array([20,21,22,23,100,101]),.035,{})
    assert np.array_equal(left,[100,101])
    assert np.array_equal(out[0][0],np.arange(24))
    assert not updates and not new
    assert sum(p['added_source_triangles'] for p in proof)==4
    # Deliberately opposed measured source normals cannot enter by proximity.
    altered=SimpleNamespace(**vars(m));altered.face_normals=m.face_normals.copy();altered.face_normals[20:24]*=-1.
    out,left,updates,new,proof=recover_dense_terminal_source_groups(altered,[(ix,spec)],np.array([20,21,22,23]),.035,{})
    assert np.array_equal(left,[20,21,22,23]) and not proof
