"""Measured interior evidence prefers a linear chamfer, not a spurious sphere."""
import numpy as np,trimesh
from mesh2step.core.types import MeshData,PipelineConfig,PrimitiveFit,PrimitiveType
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.region_refinement import _prefer_source_supported_chamfer

def test_two_measured_rings_conical_chamfer():
    n=128;theta=np.linspace(0,2*np.pi,n,endpoint=False)
    rings=[np.c_[4*np.cos(theta),4*np.sin(theta),np.full(n,-3.)],
           np.c_[4*np.cos(theta),4*np.sin(theta),np.zeros(n)],
           np.c_[4.2*np.cos(theta),4.2*np.sin(theta),np.full(n,.2)]]
    v=np.vstack(rings);f=[]
    for i in (0,1):
        for j in range(n):
            k=(j+1)%n;a=i*n+j;b=i*n+k;c=b+n;d=a+n
            f.extend([(a,b,c),(a,c,d)])
    t=trimesh.Trimesh(v,np.asarray(f),process=False)
    m=MeshData(v,np.asarray(t.faces),np.asarray(t.face_normals),np.asarray(t.area_faces),np.asarray(t.triangles_center),
        np.asarray(t.face_adjacency),np.asarray(t.face_adjacency_angles),np.asarray(t.face_adjacency_edges),
        np.zeros(len(t.face_adjacency),bool),float(np.linalg.norm(t.extents)),False)
    r1=_region(m,np.arange(2*n));r1.region_id=0;r1.neighbor_ids={1}
    r2=_region(m,np.arange(2*n,4*n));r2.region_id=1;r2.neighbor_ids={0}
    fits={0:PrimitiveFit(0,PrimitiveType.CYLINDER,dict(origin=np.zeros(3),axis=np.array([0.,0.,1.]),radius=4.,outward=True),0.,0.,1.),
          1:PrimitiveFit(1,PrimitiveType.SPHERE,dict(center=np.array([0.,0.,-4.]),radius=np.sqrt(32.),outward=True,normal_rms_deg=2.),0.,0.,1.)}
    # Use the exact sphere through both observed circular rings.
    h=(.2**2+4.2**2-4.**2)/(2*.2)
    fits[1].params['center']=np.array([0.,0.,h]);fits[1].params['radius']=np.hypot(h,4.)
    new=_prefer_source_supported_chamfer(m,[r1,r2],fits,PipelineConfig())
    assert new[1].ptype==PrimitiveType.CONE
    assert abs(new[1].params['half_angle']-np.pi/4)<1e-6
