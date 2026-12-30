"""Rounded polygon head supported by its actual six tangent side faces."""
import numpy as np
import trimesh
from dataclasses import replace
from mesh2step.core.types import MeshData,PipelineConfig,PrimitiveFit,PrimitiveType
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.fitting import fit_region_primitive
from mesh2step.geometry.source_polygon_tangent import recover_polygon_tangent_regions


def _fixture():
    n=6
    ang=(np.arange(n)+.5)*2*np.pi/n
    rad=1.7
    # Six straight hex sides; each rounded side is a cylinder tangent
    # to the independently measured plane of its corresponding base edge.
    hr=[(-3.,2.)]+[(rad*np.sin(t),2-rad*(1-np.cos(t))) for t in np.linspace(0,np.pi/2,34)]
    vertices=np.vstack([np.c_[a*np.cos(ang)/np.cos(np.pi/n),a*np.sin(ang)/np.cos(np.pi/n),np.full(n,h)] for h,a in hr])
    rot=trimesh.transformations.rotation_matrix(.71,[1,2,3])[:3,:3]
    vertices=vertices@rot.T+[7.,-3.,2.]
    faces=[];side=[];head=[]
    for k in range(len(hr)-1):
        for j in range(n):
            a=k*n+j;b=k*n+(j+1)%n;c=b+n;d=a+n
            group=[len(faces),len(faces)+1];faces.extend(((a,b,c),(a,c,d)))
            if k==0:side.append(group)
            else:head.extend(group)
    for j in range(1,n-1):
        head.append(len(faces));faces.append(((len(hr)-1)*n,(len(hr)-1)*n+j,(len(hr)-1)*n+j+1))
    tm=trimesh.Trimesh(vertices,np.asarray(faces),process=False)
    m=MeshData(np.asarray(tm.vertices),np.asarray(tm.faces),np.asarray(tm.face_normals),np.asarray(tm.area_faces),
        np.asarray(tm.triangles_center),np.asarray(tm.face_adjacency),np.asarray(tm.face_adjacency_angles),
        np.asarray(tm.face_adjacency_edges),np.zeros(len(tm.face_adjacency),bool),float(np.linalg.norm(tm.extents)),False)
    rs=[_region(m,np.asarray(x)) for x in side+[head]]
    labels=np.zeros(len(m.faces),int)
    cfg=PipelineConfig()
    for i,r in enumerate(rs):
        r.region_id=i;labels[r.face_indices]=i
    for a,b in labels[m.face_adjacency]:
        if a!=b:rs[a].neighbor_ids.add(int(b));rs[b].neighbor_ids.add(int(a))
    fits={r.region_id:fit_region_primitive(m,r,cfg) for r in rs}
    fits[n]=PrimitiveFit(n,PrimitiveType.SPHERE,{},.1,.2,.3)
    return m,rs,fits,cfg,rad,n


def test_polygon_rim_recovers_all_cylindrical_sides_and_cap():
    m,rs,fits,cfg,rad,n=_fixture()
    out,of=recover_polygon_tangent_regions(m,rs,fits,cfg)
    assert len(out)==13
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r in out])),np.arange(len(m.faces)))
    head=[of[r.region_id] for r in out if of[r.region_id].params.get("source_polygon_tangent_partition")]
    cylinders=[f for f in head if f.ptype==PrimitiveType.CYLINDER]
    assert len(cylinders)==6 and len(head)==7
    assert all(abs(f.params["radius"]-rad)<1e-5 for f in cylinders)
    assert sum(f.ptype==PrimitiveType.PLANE for f in head)==1


def test_polygon_rim_does_not_invent_missing_tangent_plane():
    m,rs,fits,cfg,_,_=_fixture()
    fits[0]=replace(fits[0],ptype=PrimitiveType.FREEFORM)
    out,_=recover_polygon_tangent_regions(m,rs,fits,cfg)
    assert out is rs
