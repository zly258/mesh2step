import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig,PrimitiveFit,PrimitiveType
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.region_refinement import _recover_toroidal_fragments


def _band(tmp_path):
    R,r=2.,.025;n,m=360,24
    u=np.arange(n)*2*np.pi/n;v=np.linspace(.1,1.4,m+1)
    uu,vv=np.meshgrid(u,v,indexing='ij')
    vertices=np.c_[((R+r*np.cos(vv))*np.cos(uu)).ravel(),
                   ((R+r*np.cos(vv))*np.sin(uu)).ravel(),
                   (r*np.sin(vv)).ravel()]
    tris=[]
    for i in range(n):
        for j in range(m):
            a=i*(m+1)+j;b=((i+1)%n)*(m+1)+j
            tris.extend(((a,b,b+1),(a,b+1,a+1)))
    p=tmp_path/'torus_band.stl';trimesh.Trimesh(vertices,np.asarray(tris),process=False).export(p)
    cfg=PipelineConfig(input_unit='mm');mesh=load_and_preprocess(p,cfg)
    # Only a measured patch of the full surface is represented; its real
    # open boundary loops remain open throughout segmentation.
    ids=np.arange(18,dtype=np.int64)
    main=_region(mesh,np.delete(np.arange(len(mesh.faces)),ids));main.region_id=0;main.neighbor_ids={1}
    tiny=_region(mesh,ids);tiny.region_id=1;tiny.neighbor_ids={0}
    fit=PrimitiveFit(0,PrimitiveType.TORUS,dict(center=np.zeros(3),axis=np.array([0.,0.,1.]),major_radius=R,minor_radius=r,outward=True),1e-7,1e-6,1.)
    other=PrimitiveFit(1,PrimitiveType.CYLINDER,{},1e-5,1e-4,1.)
    return mesh,main,tiny,fit,other,cfg


def test_dense_torus_fragment_rejoins_without_dropping_triangles(tmp_path):
    m,a,b,fit,other,cfg=_band(tmp_path)
    rs,fs=_recover_toroidal_fragments(m,[a,b],{0:fit,1:other},cfg)
    assert len(rs)==1 and fs[0].params['source_toroidal_fragments']==1
    assert len(rs[0].boundary_loops)==2
    assert np.array_equal(rs[0].face_indices,np.arange(len(m.faces)))


def test_fragment_with_wrong_orientation_is_not_absorbed(tmp_path):
    m,a,b,fit,other,cfg=_band(tmp_path)
    m.face_normals[b.face_indices]*=-1
    rs,_=_recover_toroidal_fragments(m,[a,b],{0:fit,1:other},cfg)
    assert len(rs)==2
