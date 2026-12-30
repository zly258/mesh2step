"""A local cross-bore source partition must retain foreign source triangles."""
import numpy as np
import trimesh
from mesh2step.core.types import MeshData,PipelineConfig,PrimitiveFit,PrimitiveType
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.source_cross_bore import recover_cross_bore_source
from mesh2step.geometry.fitting import fit_region_primitive

def test_cross_bore_source_partition_is_complete():
    # Exact ordinary intersecting cylindrical source patches sharing a
    # measured seam, with an independent primary-axis patch.
    n=128;theta=np.linspace(-.8,.8,n)
    x=2.5*np.cos(theta);z=2.5*np.sin(theta);y=np.sqrt(16-z*z)
    vertices=np.vstack((np.c_[x,y,z],np.c_[x,np.full(n,7.),z],
                        np.c_[x,np.full(n,10.),z],np.c_[np.full(n,10.),y,z]))
    faces=[]
    def band(row1,row2):
        ids=[]
        for i in range(n-1):
            a=row1*n+i;b=a+1;c=row2*n+i+1;d=c-1
            ids.extend([len(faces),len(faces)+1]);faces.extend([(a,b,c),(a,c,d)])
        return np.asarray(ids)
    primary=band(0,1);anchor=band(1,2);secondary=band(0,3)
    t=trimesh.Trimesh(vertices,np.asarray(faces),process=False)
    m=MeshData(np.asarray(t.vertices),np.asarray(t.faces),np.asarray(t.face_normals),np.asarray(t.area_faces),
        np.asarray(t.triangles_center),np.asarray(t.face_adjacency),np.asarray(t.face_adjacency_angles),
        np.asarray(t.face_adjacency_edges),np.zeros(len(t.face_adjacency),bool),float(np.linalg.norm(t.extents)),False)
    foreign=int(secondary[0])
    groups=[np.r_[primary,foreign],anchor,np.setdiff1d(secondary,[foreign])]
    rs=[_region(m,x) for x in groups]
    for i,r in enumerate(rs):r.region_id=i
    labels=np.full(len(m.faces),-1,np.int64)
    for r in rs:labels[r.face_indices]=r.region_id
    for x,y in labels[m.face_adjacency]:
        if x!=y:rs[x].neighbor_ids.add(int(y));rs[y].neighbor_ids.add(int(x))
    fits={0:PrimitiveFit(0,PrimitiveType.CYLINDER,{"origin":np.zeros(3),"axis":np.array([0.,1.,0.]),"radius":2.5,"outward":False},1.,2.,.5),
          1:PrimitiveFit(1,PrimitiveType.CYLINDER,{"origin":np.zeros(3),"axis":np.array([0.,1.,0.]),"radius":2.5,"outward":False},0.,0.,1.),
          2:PrimitiveFit(2,PrimitiveType.CYLINDER,{"origin":np.zeros(3),"axis":np.array([1.,0.,0.]),"radius":4.,"outward":False},0.,0.,1.),
          }
    out,of=recover_cross_bore_source(m,rs,fits,PipelineConfig())
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r in out])),np.arange(len(m.faces)))
    assert any(of[r.region_id].params.get("source_cross_bore_partition") for r in out)
    matched=next(r for r in out if foreign in r.face_indices)
    assert abs(abs(of[matched.region_id].params["axis"][0])-1.)<1e-6
    # Without independent secondary support the mixed region must remain
    # unchanged: no invented cylinder or dropped triangle.
    from dataclasses import replace
    unsupported=dict(fits)
    unsupported[2]=replace(fits[2],ptype=PrimitiveType.FREEFORM)
    unchanged,unfit=recover_cross_bore_source(m,rs,unsupported,PipelineConfig())
    assert len(unchanged)==len(rs)
    assert np.array_equal(unchanged[0].face_indices,rs[0].face_indices)
