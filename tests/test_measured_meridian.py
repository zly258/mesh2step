import numpy as np
import pytest
import trimesh

from mesh2step.core.types import MeshData,PrimitiveFit,PrimitiveType,PipelineConfig
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.measured_meridian import measured_ring,repeated_meridian,recover_measured_meridian_fragments
from mesh2step.reconstructors.measured_meridian import build_measured_meridian


def example():
    # Measured noncircular meridian, complete rings. Artificially split
    # a narrow strip from one endpoint into a wrong small planar patch.
    n=360;v=np.linspace(.05,1.0,18);u=np.arange(n)*2*np.pi/n
    r=2.0-.032*np.sin(v);z=.026*(1-np.cos(v))
    points=np.array([np.c_[rr*np.cos(u),rr*np.sin(u),np.full(n,zz)] for rr,zz in zip(r,z)]).reshape(-1,3)
    facets=[];bad=[]
    for i in range(len(v)-1):
        for j in range(n):
            a=i*n+j;b=i*n+(j+1)%n;c=(i+1)*n+j;d=(i+1)*n+(j+1)%n
            if i<8 and 4<=j<7:bad.extend([len(facets),len(facets)+1])
            facets.extend([[a,b,c],[b,d,c]])
    facets=np.array(facets)
    t=trimesh.Trimesh(vertices=points,faces=facets,process=False)
    # Use the loader's actual MeshData signature.
    mesh=MeshData(np.asarray(t.vertices).copy(),np.asarray(t.faces),np.asarray(t.face_normals),np.asarray(t.area_faces),np.asarray(t.triangles_center),
                  np.asarray(t.face_adjacency),np.asarray(t.face_adjacency_angles),np.asarray(t.face_adjacency_edges),
                  np.zeros(len(t.face_adjacency),bool),float(np.linalg.norm(t.extents)),False)
    fids=np.arange(len(facets));seed=fids[~np.isin(fids,bad)]
    from dataclasses import replace
    a=replace(_region(mesh,seed),region_id=0,neighbor_ids={1})
    b=replace(_region(mesh,np.array(bad)),region_id=1,neighbor_ids={0})
    f=PrimitiveFit(0,PrimitiveType.TORUS,{"center":np.array([0.,0.,.026]),"axis":np.array([0.,0.,1.]),"major_radius":2.,"minor_radius":.029,"outward":True},.0001,.0002,1.)
    g=PrimitiveFit(1,PrimitiveType.PLANE,{"origin":points[0],"normal":np.array([1.,0.,0.])},.001,.003,1.)
    # Derive orientation from actual mesh, rather than assuming winding.
    c=mesh.face_centroids[seed];rvec=c.copy();rvec[:,2]=0
    nrm=rvec*(1-2/np.linalg.norm(rvec,axis=1))[:,None];nrm[:,2]=c[:,2]-.026
    f.params["outward"]=bool(np.median(np.sum(nrm*mesh.face_normals[seed],axis=1))>0)
    return mesh,[a,b],{0:f,1:g}


def test_measured_ring_rejects_partial():
    a=np.linspace(0,2*np.pi,80,endpoint=False);p=np.c_[2*np.cos(a),2*np.sin(a),np.zeros(len(a))]
    c=measured_ring(p,np.array([0.,0.,1.]),1e-6)
    assert c is not None and abs(c[2]-2)<1e-8
    assert measured_ring(p[:40],np.array([0.,0.,1.]),1e-6) is None


def test_measured_meridian_fragment_recovery():
    mesh,regs,fits=example();cfg=PipelineConfig()
    out,ff=recover_measured_meridian_fragments(mesh,regs,fits,cfg)
    assert len(out)==1
    f=ff[0]
    assert f.params["source_measured_meridian"]
    assert f.params["source_ring_count"]==18
    assert len(out[0].face_indices)==len(mesh.faces)
    assert build_measured_meridian(out[0],f,mesh,cfg) is not None


def test_nonmatching_fragment_is_not_absorbed():
    mesh,regs,fits=example();cfg=PipelineConfig()
    ids=np.unique(mesh.faces[regs[1].face_indices])
    # Move a vertex exclusively owned by the false patch.
    private=np.setdiff1d(ids,np.unique(mesh.faces[regs[0].face_indices]))
    assert len(private)>0
    mesh.vertices[private[0],0]+=.0001
    out,ff=recover_measured_meridian_fragments(mesh,regs,fits,cfg)
    assert len(out)==2


def test_closed_meridian_transaction_checks_actual_readback(tmp_path,monkeypatch):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from OCP.TopAbs import TopAbs_FACE
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from mesh2step.export.step_audit import _shape_map,_map_items
    from mesh2step.core.occ_compat import as_face
    from mesh2step.export import delivery_recovery as recovery,step_audit,step_exporter
    from types import SimpleNamespace
    from copy import deepcopy
    shape=BRepPrimAPI_MakeBox(1.,1.,1.).Shape()
    comp=TopoDS_Compound();bb=BRep_Builder();bb.MakeCompound(comp)
    for f in _map_items(_shape_map(shape,TopAbs_FACE)):
        bb.Add(comp,BRepBuilderAPI_Copy(as_face(f),True,False).Shape())
    mesh=SimpleNamespace(preprocess_report={})
    d={"quality_grade":"C","brep_valid":True,"is_solid":False,"num_faces":6,"num_edges":24,
       "free_edges":24,"invalid_faces":0,"nonmanifold_edges":0,"surface_types":{"GeomAbs_Plane":6},
       "deviation":{"source_watertight":True,"source_connected_components":1,
                    "mesh_to_step":{"max_mm":.002},"step_to_mesh":{"max_mm":.002},
                    "brep_tessellation_deflection_mm":.001,"bbox_max_difference_mm":.001}}
    final=deepcopy(d);final.update(quality_grade="A",is_solid=True,num_solids=1,free_edges=0)
    final["deviation"]["volume_relative_difference"]=.0001
    monkeypatch.setattr(step_audit,"read_step_shape",lambda path:comp)
    monkeypatch.setattr(step_exporter,"export_step",lambda shape,path,**kw:path.write_bytes(b"candidate"))
    p=tmp_path/"result.step";p.write_bytes(b"original")
    bad=deepcopy(final);bad["deviation"]["volume_relative_difference"]=.011
    monkeypatch.setattr(recovery,"audit_delivery",lambda *args:bad)
    assert recovery.try_verified_meridian_solid(p,mesh,PipelineConfig(),d,["SOURCE_MEASURED_MERIDIAN: test"]) is None
    assert p.read_bytes()==b"original"
    monkeypatch.setattr(recovery,"audit_delivery",lambda *args:final)
    assert recovery.try_verified_meridian_solid(p,mesh,PipelineConfig(),d,[]) is None
    assert p.read_bytes()==b"original"
    result=recovery.try_verified_meridian_solid(p,mesh,PipelineConfig(),d,["SOURCE_MEASURED_MERIDIAN: test"])
    assert result["quality_grade"]=="A" and result["verified_meridian_sew"]["preserved_native_faces"]==6
    assert p.read_bytes()==b"candidate"

def test_complete_measured_meridian_without_misclassified_fragments():
    from dataclasses import replace
    m,regs,fits=example()
    r=replace(_region(m,np.arange(len(m.faces))),region_id=0,neighbor_ids=set())
    out,ff=recover_measured_meridian_fragments(m,[r],{0:fits[0]},PipelineConfig())
    assert len(out)==1
    assert ff[0].params["source_measured_meridian"]
    assert ff[0].params["source_fragment_count"]==0
    assert ff[0].params["source_ring_count"]==18
    assert build_measured_meridian(out[0],ff[0],m,PipelineConfig()) is not None


def test_meridian_transaction_preserves_verified_inward_shell(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from OCP.TopAbs import TopAbs_FACE
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.gp import gp_Pnt
    from mesh2step.export.step_audit import _shape_map,_map_items,audit_delivery
    from mesh2step.core.occ_compat import as_face
    from mesh2step.export.step_exporter import export_step
    from mesh2step.export.delivery_recovery import try_verified_meridian_solid
    from types import SimpleNamespace
    import trimesh
    outer=BRepPrimAPI_MakeBox(10.,10.,10.).Shape()
    inner=BRepPrimAPI_MakeBox(gp_Pnt(3,3,3),2.,2.,2.).Shape()
    comp=TopoDS_Compound();bb=BRep_Builder();bb.MakeCompound(comp)
    for shape in (outer,inner):
        for f in _map_items(_shape_map(shape,TopAbs_FACE)):
            bb.Add(comp,BRepBuilderAPI_Copy(as_face(f),True,False).Shape())
    a=trimesh.creation.box(extents=[10,10,10]);a.apply_translation([5,5,5])
    b=trimesh.creation.box(extents=[2,2,2]);b.apply_translation([4,4,4]);b.invert()
    source=trimesh.util.concatenate([a,b])
    mesh=SimpleNamespace(vertices=np.asarray(source.vertices),faces=np.asarray(source.faces),preprocess_report={})
    p=tmp_path/"raw.step";export_step(comp,p,use_xde=False)
    raw=p.read_bytes()
    d=audit_delivery(p,mesh,.05)
    assert d["quality_grade"]=="C" and d["free_edges"]>0
    # A second positive source component is not evidence of an inward cavity.
    b.invert();positive=trimesh.util.concatenate([a,b])
    pm=SimpleNamespace(vertices=np.asarray(positive.vertices),faces=np.asarray(positive.faces),preprocess_report={})
    assert try_verified_meridian_solid(p,pm,PipelineConfig(),audit_delivery(p,pm,.05),["SOURCE_MEASURED_MERIDIAN: fixture"]) is None
    assert p.read_bytes()==raw
    final=try_verified_meridian_solid(p,mesh,PipelineConfig(),d,["SOURCE_MEASURED_MERIDIAN: fixture"])
    assert final and final["quality_grade"]=="A"
    assert final["num_solids"]==1 and final["num_shells"]==2 and final["num_faces"]==12
    assert final["source_shell_identity"]["void_shells"]==1
    assert final["verified_meridian_sew"]["source_void_shells"]==1
