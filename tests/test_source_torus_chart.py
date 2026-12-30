import numpy as np,trimesh
from types import SimpleNamespace
from mesh2step.reconstructors.source_torus_chart import partition_torus_source,torus_source_spec
from mesh2step.reconstructors.source_analytic_charts import _cylinder_spec
from mesh2step.reconstructors.organic_surface import _try_share_source_chart_edges
from mesh2step.reconstructors.feature_surfaces import _pack_connected_reference_patches
from mesh2step.core.occ_compat import as_shell
from mesh2step.export.step_audit import audit_delivery
from mesh2step.export.step_exporter import export_step
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
from OCP.BRepLib import BRepLib


def source_torus(n=120,m=60,R=12.,r=2.):
    theta,phi=np.meshgrid(np.arange(n)*2*np.pi/n,np.arange(m)*2*np.pi/m,indexing='ij')
    v=np.stack([(R+r*np.cos(phi))*np.cos(theta),(R+r*np.cos(phi))*np.sin(theta),r*np.sin(phi)],-1).reshape(-1,3)
    f=[]
    for i in range(n):
        for j in range(m):
            a=i*m+j;b=((i+1)%n)*m+j;c=((i+1)%n)*m+(j+1)%m;d=i*m+(j+1)%m
            f.extend(((a,b,c),(a,c,d)))
    f=np.array(f);tm=trimesh.Trimesh(vertices=v,faces=f,process=False)
    return SimpleNamespace(vertices=v,faces=f,face_adjacency=tm.face_adjacency,face_areas=tm.area_faces,face_normals=tm.face_normals,is_watertight=tm.is_watertight),{'center':np.zeros(3),'axis':np.array([0.,0.,1.]),'major_radius':R,'minor_radius':r}


def test_source_torus_charts_complete_real_trim_and_step_readback(tmp_path):
    mesh,fit=source_torus()
    ix=np.arange(len(mesh.faces));q=partition_torus_source(mesh,ix,fit,.035)
    assert q is not None
    specs,proof=q
    assert np.array_equal(np.sort(np.concatenate([i for i,_ in specs])),ix)
    assert sum(p['source_triangles'] for p in proof)==len(ix)
    assert max(p['continuous_torus_bound_mm'] for p in proof)<=.028
    joined=_try_share_source_chart_edges([s for _,s in specs],np.empty((0,3),dtype=np.int64),mesh.vertices,.035)
    assert joined is not None
    faces,info=joined;assert info['brep_valid'] and info['free_edges']==0
    shells=_pack_connected_reference_patches(faces);assert len(shells)==1
    solid=BRepBuilderAPI_MakeSolid(as_shell(shells[0])).Solid();BRepLib.OrientClosedSolid_s(solid)
    out=tmp_path/'torus.step';export_step(solid,out,use_xde=False)
    a=audit_delivery(out,mesh,.05)
    assert a['quality_grade']=='A' and a['num_solids']==1 and a['free_edges']==0 and a['invalid_faces']==0
    assert a['surface_types']=={'GeomAbs_Torus':len(specs)}


def test_torus_wrong_radius_rejected_by_continuous_source_bound():
    mesh,fit=source_torus(n=48,m=32)
    fit['minor_radius']+=.3
    ix=np.arange(len(mesh.faces))
    assert partition_torus_source(mesh,ix,fit,.035) is None


def test_micro_cylinder_quarter_fan_needs_dense_measured_radial_support():
    def fan(radius,count):
        theta=np.linspace(0.,1.60,count)
        lower=np.c_[radius*np.cos(theta),radius*np.sin(theta),np.zeros(count)]
        upper=np.array([[radius,0.,1.],[radius*np.cos(theta[-1]),radius*np.sin(theta[-1]),1.]])
        f=np.asarray([(k,k+1,count) for k in range(count-1)]+[(count-1,count+1,count)],np.int64)
        v=np.vstack((lower,upper))
        fit={'origin':np.zeros(3),'axis':np.array([0.,0.,1.]),'radius':radius}
        return _cylinder_spec(v,f,fit,.035)
    assert fan(.025,40) is not None
    assert fan(.025,3) is None
    assert fan(8.,40) is None
