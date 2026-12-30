"""Delivered-file topology regressions; don't confuse valid faces with solids."""
import numpy as np
import pytest
from pathlib import Path
from types import SimpleNamespace
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeSphere, BRepPrimAPI_MakeCylinder
from OCP.TopoDS import TopoDS_Compound
from OCP.gp import gp_Pln,gp_Pnt,gp_Dir
from mesh2step.export.step_audit import audit_step, audit_shape, audit_delivery
from mesh2step.export.step_exporter import export_step
import trimesh

@pytest.mark.parametrize("maker", [
    lambda: BRepPrimAPI_MakeBox(3,4,5).Shape(),
    lambda: BRepPrimAPI_MakeSphere(5).Shape(),
    lambda: BRepPrimAPI_MakeCylinder(3,8).Shape(),
])
def test_closed_seam_and_pole_edges(maker, tmp_path):
    step = tmp_path/"closed.step"
    export_step(maker(), step, use_xde=False)
    a = audit_step(step)
    assert a["is_solid"] and a["brep_valid"]
    assert a["num_solids"] == a["valid_solids"] == 1
    assert a["free_edges"] == 0 and a["loose_faces"] == 0


def test_compound_with_loose_valid_face_is_not_solid(tmp_path):
    builder = BRep_Builder()
    c = TopoDS_Compound()
    builder.MakeCompound(c)
    builder.Add(c,BRepPrimAPI_MakeBox(3,4,5).Shape())
    builder.Add(c,BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0,0,30),gp_Dir(0,0,1)),0,10,0,10).Face())
    path=tmp_path/"loose.step"
    export_step(c,path,use_xde=False)
    a=audit_step(path)
    assert a["brep_valid"] and a["num_solids"]==1
    assert not a["is_solid"]
    assert a["loose_faces"]==1 and a["free_edges"]==4
    assert audit_delivery(path)["quality_grade"]=="C"


def test_unreadable_fails_closed(tmp_path):
    p=tmp_path/"bad.step";p.write_text("Not a STEP")
    a=audit_delivery(p)
    assert a["quality_grade"]=="F" and not a["brep_valid"] and not a["is_solid"]


def test_geometric_gate_detects_extra_material(tmp_path):
    m=trimesh.creation.box(extents=[3,4,5]);m.apply_translation([1.5,2,2.5])
    shape=BRepPrimAPI_MakeBox(3,4,5).Shape()
    p=tmp_path/"exact.step";export_step(shape,p,use_xde=False)
    ok=audit_delivery(p,m)
    assert ok["quality_grade"]=="A",ok
    assert ok["deviation"]["native_face_witness_count"]==6
    p=tmp_path/"wrong.step";export_step(BRepPrimAPI_MakeBox(3,4,6).Shape(),p,use_xde=False)
    a=audit_delivery(p,m)
    assert a["is_solid"] and a["quality_grade"]=="C"
    assert a["deviation"]["bbox_max_difference_mm"]>0.9
    assert a["deviation"]["step_to_mesh"]["max_mm"]>0.9


def test_cone_one_loop_source_apex_does_not_create_spurious_hole():
    from mesh2step.core.types import FaceRegion, PrimitiveFit, PrimitiveType
    from mesh2step.reconstructors.analytic_faces import _build_cone_face

    angle=np.linspace(0, 2*np.pi, 32, endpoint=False)
    vertices=np.vstack([np.c_[2*np.cos(angle),2*np.sin(angle),np.zeros(32)], [0,0,4]])
    faces=np.array([[i,(i+1)%32,32] for i in range(32)])
    mesh=SimpleNamespace(vertices=vertices,faces=faces)
    region=FaceRegion(0,np.arange(32),1.,np.array([0,0,1.]),boundary_loops=[np.arange(32)])
    fit=PrimitiveFit(0,PrimitiveType.CONE,dict(origin=np.zeros(3),axis=np.array([0.,0.,1.]),
        ref_radius=2.005,half_angle=-np.arctan(0.5),outward=True),.003,.015,1.0)
    face=_build_cone_face(region,fit,mesh,vertices)
    a=audit_shape(face)
    assert a["brep_valid"] and a["free_edges"]==1 and a["degenerate_edges"]==1,a


def test_ordered_periodic_end_notch_preserves_axial_steps():
    from mesh2step.reconstructors.analytic_faces import _ordered_periodic_end_loop
    u=np.array([0.2,1,2,3,3,3.3,3.3,4,5,6])
    v=np.array([0,0,0,0,-2,-2,0,0,0,0], dtype=float)
    uv = _ordered_periodic_end_loop(u,v)
    assert uv is not None
    assert (3.,0.) in uv and (3.,-2.) in uv and (3.3,-2.) in uv and (3.3,0.) in uv


def test_recognizer_does_not_treat_bosses_or_unknown_cylinders_as_holes():
    from mesh2step.core.types import FaceRegion, PrimitiveFit, PrimitiveType
    from mesh2step.reconstructors.feature_recognizer import recognize_features
    regs=[];fits={}
    for i,ang in enumerate(np.linspace(0,2*np.pi,6,endpoint=False)):
        regs.append(FaceRegion(i,np.array([0]),1.,np.array([0,0,1.])))
        fits[i]=PrimitiveFit(i,PrimitiveType.CYLINDER,dict(origin=np.array([20*np.cos(ang),20*np.sin(ang),0]),axis=np.array([0,0,1.]),radius=2.,outward=True if i<3 else None),0.,0.,1.)
    report=recognize_features(regs,fits,40.)
    assert not any(f["type"] in ("bolt_circle","linear_hole_array","cylindrical_bore_candidate") for f in report["features"])


def test_spatial_segment_matching_agrees_with_brute_force():
    from mesh2step.reconstructors.shared_edge import _pair_segments
    rng=np.random.default_rng(3)
    segments=[{"face":i,"ends":rng.random((2,3))*10} for i in range(30)]
    segments.extend({"face":30+i,"ends":segments[i]["ends"][::-1]+0.01} for i in range(10))
    cand=[]
    for i,a in enumerate(segments):
        for j in range(i+1,len(segments)):
            b=segments[j]
            d=min(max(np.linalg.norm(a["ends"][k]-b["ends"][k]) for k in range(2)),
                  max(np.linalg.norm(a["ends"][k]-b["ends"][1-k]) for k in range(2)))
            if d<=.25: cand.append((d,i,j))
    used=set();expected=[]
    for d,i,j in sorted(cand):
        if i not in used and j not in used:
            used.update([i,j]);expected.append((d,i,j))
    actual=_pair_segments(segments)
    assert [(i,j) for d,i,j in actual]==[(i,j) for d,i,j in expected]


def test_promote_already_closed_shell_is_geometry_preserving(tmp_path):
    from mesh2step.export.step_audit import try_promote_closed_shell, _shape_map, _map_items
    from mesh2step.core.occ_compat import as_shell
    from mesh2step.core.types import PipelineConfig
    from OCP.TopAbs import TopAbs_SHELL
    m=trimesh.creation.box(extents=[3,4,5]);m.apply_translation([1.5,2,2.5])
    shell=as_shell(next(_map_items(_shape_map(BRepPrimAPI_MakeBox(3,4,5).Shape(),TopAbs_SHELL))))
    p=tmp_path/"before.step";export_step(shell,p,use_xde=False)
    before=audit_step(p);assert before["free_edges"]==0 and before["num_solids"]==0
    assert try_promote_closed_shell(p,m,PipelineConfig())
    after=audit_step(p)
    assert after["is_solid"] and after["num_faces"]==before["num_faces"] and after["num_edges"]==before["num_edges"]


def test_assembly_stl_fast_split_applies_declared_metre_units(tmp_path):
    from mesh2step.io.mesh_loader import _weld_and_split_stl_components_fast
    m=trimesh.creation.box(extents=[0.01,0.02,0.03]);p=tmp_path/"meter.stl";m.export(p)
    pieces=_weld_and_split_stl_components_fast(p,"m")
    assert len(pieces)==1
    assert np.allclose(np.ptp(pieces[0][0],axis=0),[10,20,30],atol=1e-5)


def test_explicit_surface_reference_export_cannot_be_accepted(tmp_path):
    from mesh2step.pipeline import convert_mesh_to_step
    from mesh2step.core.types import PipelineConfig
    stl=tmp_path/"box.stl";out=tmp_path/"reference.step"
    trimesh.creation.box(extents=[3,4,5]).export(stl)
    rep=convert_mesh_to_step(stl,out,PipelineConfig(step_export_style="editable_regions"))
    assert rep.brep_valid and not rep.is_solid and rep.quality_grade=="C"


def test_reference_simplification_retains_original_boundary_and_closed_surface():
    from mesh2step.reconstructors.feature_surfaces import _simplify_region_tris_vertex_cluster
    def boundary(v,t):
        e=np.sort(np.concatenate([t[:,[0,1]],t[:,[1,2]],t[:,[2,0]]]),axis=1)
        e,n=np.unique(e,axis=0,return_counts=True)
        assert not np.any(n>2)
        return {tuple(sorted(map(tuple, v[edge]))) for edge in e[n==1]}
    vertices=np.array([(x,y,0.) for y in range(21) for x in range(21)])
    triangles=[]
    for y in range(20):
        for x in range(20):
            i=y*21+x
            triangles.extend([(i,i+1,i+22),(i,i+22,i+21)])
    triangles=np.array(triangles)
    v,t=_simplify_region_tris_vertex_cluster(vertices,triangles,96)
    assert boundary(v,t)==boundary(vertices,triangles)
    assert len(t)<=len(triangles)
    m=trimesh.creation.icosphere(subdivisions=3,radius=10)
    v,t=_simplify_region_tris_vertex_cluster(m.vertices,m.faces,150)
    assert not boundary(v,t)
    assert trimesh.Trimesh(v,t,process=False).is_watertight


def test_speculative_region_candidate_rejects_displaced_or_missing_geometry():
    from mesh2step.reconstructors.brep_builder import _region_candidate_matches_source
    from mesh2step.core.types import PipelineConfig, FaceRegion
    vertices=np.array([[0,0,0],[10,0,0],[10,5,0],[0,5,0]],dtype=float)
    mesh=SimpleNamespace(vertices=vertices, faces=np.array([[0,1,2],[0,2,3]]))
    region=FaceRegion(0,np.array([0,1]),50.,np.array([0,0,1.]))
    def face(z,xmax):
        return BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0,0,z),gp_Dir(0,0,1)),0,xmax,0,5).Face()
    assert _region_candidate_matches_source([face(0,10)],region,mesh,PipelineConfig())
    assert not _region_candidate_matches_source([face(20,10)],region,mesh,PipelineConfig())
    assert not _region_candidate_matches_source([face(0,5)],region,mesh,PipelineConfig())


def test_audit_bvh_exact_even_with_long_thin_triangles():
    from mesh2step.export.step_audit import _surface_distances
    from mesh2step.geometry.brep_sampling import _point_to_triangles_dist_vec
    rng=np.random.default_rng(23)
    triangles=rng.normal(size=(5000,3,3)) * 10
    triangles[-1]=[[-1000.,0.,0.],[1000.,0.,0.],[0.,0.1,0.]]
    vertices=triangles.reshape(-1,3);faces=np.arange(len(vertices)).reshape(-1,3)
    points=np.vstack([rng.normal(size=(15,3))*15, [100.,0.01,0.001]])
    fast=_surface_distances(points,vertices,faces)
    brute=np.array([np.min(_point_to_triangles_dist_vec(np.broadcast_to(p,triangles[:,0].shape),
                      triangles[:,0],triangles[:,1],triangles[:,2])) for p in points])
    assert np.allclose(fast,brute,atol=1e-10)


def test_curved_fallback_cannot_use_mean_normal_to_flip_source_facets():
    from mesh2step.reconstructors.brep_builder import _coherent_region_normals
    from mesh2step.core.types import FaceRegion
    normals=np.array([[0,0,1],[0,.6,.8],[0,0,-1]])
    mesh=SimpleNamespace(face_normals=normals)
    assert _coherent_region_normals(mesh,FaceRegion(0,np.array([0,1]),1.,np.array([0,0,1.])))
    assert not _coherent_region_normals(mesh,FaceRegion(1,np.arange(3),1.,np.array([0,0,1.])))


def test_even_closed_faceted_fallback_is_reference_only(tmp_path):
    from mesh2step.safe_worker import _apply_delivery_audit
    p=tmp_path/"reference.step"
    export_step(BRepPrimAPI_MakeBox(3,4,5).Shape(),p,use_xde=False)
    mesh=trimesh.creation.box(extents=[3,4,5]);mesh.apply_translation([1.5,2,2.5])
    assert audit_delivery(p,mesh)["quality_grade"]=="A"
    payload={"warnings":["FACETED_REFERENCE: region 1: 4 planar facets; not analytic recovery"]}
    r=_apply_delivery_audit(payload,p,mesh=mesh)
    assert r["quality_grade"]=="C" and r["is_solid"]


def test_open_shell_faces_distinguished_from_genuinely_standalone_faces():
    from OCP.TopoDS import TopoDS_Shell
    from OCP.BRep import BRep_Builder
    shell=TopoDS_Shell();builder=BRep_Builder();builder.MakeShell(shell)
    face=BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0,0,0),gp_Dir(0,0,1)),0,2,0,3).Face()
    builder.Add(shell,face)
    a=audit_shape(shell)
    assert a["faces_outside_solids"]==1 and a["standalone_faces"]==0
    assert not a["is_solid"]
    b=audit_shape(face)
    assert b["faces_outside_solids"]==1 and b["standalone_faces"]==1


def test_partial_fillet_rebuild_is_discarded(monkeypatch):
    import mesh2step.reconstructors.brep_builder as b
    from mesh2step.core.types import PipelineConfig
    sharp=BRepPrimAPI_MakeBox(1,1,1).Shape()
    original=BRepPrimAPI_MakeBox(2,2,2).Shape()
    candidates=[SimpleNamespace(region_id=1),SimpleNamespace(region_id=2)]
    mesh=SimpleNamespace(vertices=np.array([[0.,0.,0.]]))
    calls=[]
    monkeypatch.setattr(b,"detect_fillet_strips",lambda *a: candidates)
    monkeypatch.setattr(b,"_snap_vertices_for_fillet_strip",lambda *a: (mesh.vertices,[]))
    def rebuild(*args,**kwargs):
        calls.append(bool(kwargs.get("skip_region_ids")))
        return (sharp if calls[-1] else original, True,True,1.,[])
    monkeypatch.setattr(b,"_build_solid_from_regions",rebuild)
    monkeypatch.setattr(b,"apply_fillets_to_solid",lambda *a: (sharp,1))
    monkeypatch.setattr(b,"evaluate_brep_deviation",lambda *a,**k: (0.,0.))
    shape,info=b.reconstruct_brep(mesh,[],{},PipelineConfig(),rag={})
    assert calls==[True,False] and shape.IsSame(original) and info["fillets_rebuilt"]==0


def test_cli_session_initial_fit_share_region_labels(tmp_path):
    from mesh2step.session import ReverseEngineeringSession
    from mesh2step.core.types import PipelineConfig, PrimitiveType
    from mesh2step.geometry.segmentation import segment_mesh
    from mesh2step.geometry.fitting import fit_region_primitive
    from mesh2step.geometry.region_refinement import refine_automatic_regions
    from mesh2step.io.mesh_loader import load_and_preprocess
    p=tmp_path/"box.stl";trimesh.creation.box(extents=[5,7,9]).export(p)
    cfg=PipelineConfig(enable_regularization=False)
    mesh=load_and_preprocess(p,cfg)
    regions,rag,_=segment_mesh(mesh,cfg)
    fits={}
    for r in regions:
        f=fit_region_primitive(mesh,r,cfg)
        if f.rms_error>cfg.rms_threshold_mm*1.5:
            f.ptype=PrimitiveType.FREEFORM
        fits[r.region_id]=f
    rr,ff,rg,labels=refine_automatic_regions(mesh,regions,fits,cfg)
    sess=ReverseEngineeringSession(cfg)
    sess.load_mesh(p)
    assert np.array_equal(sess.face_labels,labels)
    assert sess.rag==rg
    assert [f.ptype for f in sess.fits.values()]==[f.ptype for f in ff.values()]


def test_coarse_cylinder_opt_in_requires_complete_ring_and_preserves_faces():
    from mesh2step.core.types import PipelineConfig, PrimitiveType
    from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast
    from mesh2step.geometry.complex_topology import _rebuild_regions_and_rag
    from mesh2step.geometry.fitting import _fit_cylinder,_fit_plane
    from mesh2step.geometry.region_refinement import _merge_coarse_cylinder_bands
    a=np.arange(12)*2*np.pi/12
    ring=np.c_[4*np.cos(a),4*np.sin(a),np.zeros(12)]
    v=np.vstack([ring,ring+[0,0,20]])
    t=[];labels=[]
    for i in range(12):
        j=(i+1)%12
        t.extend([(i,j,j+12),(i,j+12,i+12)])
        labels.extend([max(0,i-1)]*2)
    cfg=PipelineConfig(recover_coarse_cylinders=True)
    m=_build_meshdata_from_vf_fast(v,np.asarray(t),cfg)
    regs,_,_=_rebuild_regions_and_rag(m,np.array(labels))
    fits={}
    for r in regs:
        fidx=r.face_indices
        args=(m.vertices[np.unique(m.faces[fidx])],m.face_centroids[fidx],m.face_normals[fidx],m.face_areas[fidx])
        f=_fit_cylinder(*args,m.bbox_diag) if r.region_id==0 else _fit_plane(*args)
        f.region_id=r.region_id;fits[r.region_id]=f
    merged,ff=_merge_coarse_cylinder_bands(m,regs,fits,cfg)
    assert len(merged)==1 and ff[0].ptype==PrimitiveType.CYLINDER
    assert ff[0].params["coarse_ring_inferred"]
    assert np.array_equal(merged[0].face_indices,np.arange(len(t)))


def test_cylinder_trim_failure_never_fills_source_opening():
    from mesh2step.core.types import FaceRegion,PrimitiveFit,PrimitiveType
    from mesh2step.reconstructors.analytic_faces import _build_cylinder_face
    a=np.arange(36)*2*np.pi/36
    lo=np.c_[4*np.cos(a),4*np.sin(a),np.zeros(36)]
    v=np.vstack([lo,lo+[0,0,20]])
    t=np.array([[i,(i+1)%36,(i+1)%36+36] for i in range(36)])
    m=SimpleNamespace(vertices=v,faces=t)
    reg=FaceRegion(0,np.arange(36),100.,np.array([1.,0,0]),boundary_loops=[np.arange(36),np.arange(36,72),np.array([1,37])])
    fit=PrimitiveFit(0,PrimitiveType.CYLINDER,dict(origin=np.zeros(3),axis=np.array([0.,0.,1.]),radius=4.,outward=True),0.,0.,1.)
    assert _build_cylinder_face(reg,fit,m,v) is None


@pytest.mark.parametrize("mirror",[1.,-1.])
def test_steep_partial_cone_recognized_in_both_mirrored_orientations(mirror):
    from mesh2step.core.types import PipelineConfig,FaceRegion,PrimitiveType
    from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast
    from mesh2step.geometry.fitting import fit_region_primitive
    n=45
    u=np.linspace(.1,np.pi/2+.1,n)
    alpha=np.pi/3
    lo=np.c_[5*np.cos(u),5*np.sin(u),np.zeros(n)]
    r=5+2*np.tan(alpha)
    hi=np.c_[r*np.cos(u),r*np.sin(u),np.full(n,2.)]
    v=np.vstack([lo,hi]);v[:,0]*=mirror
    t=[]
    for i in range(n-1):
        t.extend([(i,i+1,i+1+n),(i,i+1+n,i+n)])
    t=np.array(t)
    if mirror<0:t=t[:,::-1]
    cfg=PipelineConfig()
    m=_build_meshdata_from_vf_fast(v,t,cfg)
    area=m.face_areas.sum()
    reg=FaceRegion(0,np.arange(len(t)),area,np.mean(m.face_normals,axis=0))
    f=fit_region_primitive(m,reg,cfg)
    assert f.ptype==PrimitiveType.CONE
    assert f.max_error<1e-4
    assert abs(abs(f.params["half_angle"])-alpha)<1e-3


def test_bore_adjacent_half_patches_merge_but_separate_coaxial_bores_do_not():
    from mesh2step.core.types import PrimitiveFit,PrimitiveType,FaceRegion
    from mesh2step.reconstructors.feature_recognizer import recognize_features
    vertices=[];triangles=[];regs=[];fits={}
    for section,(z0,z1) in enumerate([(0.,10.),(30.,40.)]):
        for k in range(2):
            ang=np.linspace(k*np.pi,(k+1)*np.pi,17)
            pts=np.vstack([np.c_[2*np.cos(ang),2*np.sin(ang),np.full(17,z)] for z in (z0,z1)])
            off=len(vertices);vertices.extend(pts)
            tri_off=len(triangles)
            for j in range(16):
                triangles.extend([(off+j,off+j+1,off+j+18),(off+j,off+j+18,off+j+17)])
            rid=section*2+k
            regs.append(FaceRegion(rid,np.arange(tri_off,len(triangles)),20.,np.array([1.,0.,0.]),neighbor_ids={section*2+1-k}))
            fits[rid]=PrimitiveFit(rid,PrimitiveType.CYLINDER,dict(axis=np.array([0.,0.,1.]),origin=np.array([0.,0.,z0]),radius=2.,outward=False),0.,0.,1.)
    m=SimpleNamespace(vertices=np.asarray(vertices),faces=np.asarray(triangles))
    f=recognize_features(regs,fits,40.,mesh=m)
    holes=[x for x in f["features"] if x["type"]=="cylindrical_bore_candidate"]
    assert len(holes)==2 and [h["region_ids"] for h in holes]==[[0,1],[2,3]]


def test_partial_torus_fit_with_small_minor_radius():
    from mesh2step.geometry.fitting import _fit_torus
    from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast
    from mesh2step.core.types import PipelineConfig
    R,r=2.,.25
    u=np.linspace(.2,1.5,30);v=np.linspace(.1,1.55,20)
    uu,vv=np.meshgrid(u,v,indexing="ij")
    pts=np.c_[((R+r*np.cos(vv))*np.cos(uu)).ravel(),((R+r*np.cos(vv))*np.sin(uu)).ravel(),(r*np.sin(vv)).ravel()]
    tris=[]
    for i in range(len(u)-1):
        for j in range(len(v)-1):
            idx=i*len(v)+j
            tris.extend([(idx,idx+len(v),idx+len(v)+1),(idx,idx+len(v)+1,idx+1)])
    m=_build_meshdata_from_vf_fast(pts,np.array(tris),PipelineConfig())
    f=_fit_torus(m.vertices,m.face_centroids,m.face_normals,m.face_areas,m.bbox_diag)
    assert f is not None and f.max_error<.002
    assert abs(f.params["major_radius"]-R)<.01 and abs(f.params["minor_radius"]-r)<.005


def test_local_analytic_peeling_retains_all_connected_source_triangles():
    from mesh2step.geometry.complex_topology import _try_split_analytic_patches,_partition_covers_region
    from mesh2step.geometry.segmentation import extract_boundary_loops
    from mesh2step.core.types import PipelineConfig,FaceRegion
    from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast
    # A smooth half-cylinder continues into a tangent planar wall along
    # its topological boundary. Mixed initial region must be split, not
    # approximate the entire surface with one arbitrary curved primitive.
    a=np.linspace(-np.pi/2,0,35)
    arc=np.c_[10*np.cos(a),10*np.sin(a)]
    xy=np.vstack([arc,np.c_[np.full(34,10.),np.linspace(.3,10,34)]])
    nz=12
    v=np.array([[x,y,z] for x,y in xy for z in np.linspace(0,12,nz)])
    tri=[]
    for i in range(len(xy)-1):
        for j in range(nz-1):
            k=i*nz+j
            tri.extend([(k,k+nz,k+nz+1),(k,k+nz+1,k+1)])
    cfg=PipelineConfig()
    m=_build_meshdata_from_vf_fast(v,np.array(tri),cfg)
    ids=np.arange(len(tri));r=FaceRegion(0,ids,float(m.face_areas.sum()),np.mean(m.face_normals,axis=0),extract_boundary_loops(m,ids))
    groups=_try_split_analytic_patches(m,r,cfg)
    assert _partition_covers_region(ids,groups)
    assert len(groups)>=2


def test_partial_torus_face_keeps_minor_parameter_trim():
    from mesh2step.reconstructors.analytic_faces import _build_torus_face
    from mesh2step.geometry.segmentation import extract_boundary_loops
    from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast
    from mesh2step.core.types import FaceRegion,PrimitiveType,PrimitiveFit,PipelineConfig
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    R,r=5.,3.
    u=np.linspace(.2,1.1,35);v=np.linspace(.4,1.9,28)
    uu,vv=np.meshgrid(u,v,indexing="ij")
    pts=np.c_[((R+r*np.cos(vv))*np.cos(uu)).ravel(),((R+r*np.cos(vv))*np.sin(uu)).ravel(),(r*np.sin(vv)).ravel()]
    t=[]
    for i in range(len(u)-1):
        for j in range(len(v)-1):
            k=i*len(v)+j
            t.extend([(k,k+len(v),k+len(v)+1),(k,k+len(v)+1,k+1)])
    m=_build_meshdata_from_vf_fast(pts,np.asarray(t),PipelineConfig())
    ids=np.arange(len(t))
    reg=FaceRegion(0,ids,float(m.face_areas.sum()),np.array([1.,0.,0.]),extract_boundary_loops(m,ids))
    f=PrimitiveFit(0,PrimitiveType.TORUS,dict(center=np.zeros(3),axis=np.array([0.,0.,1.]),major_radius=R,minor_radius=r,outward=True),0.,0.,1.)
    face=_build_torus_face(reg,f,m,m.vertices)
    assert face is not None
    surf=BRepAdaptor_Surface(face)
    assert abs(surf.LastUParameter()-surf.FirstUParameter()-.9)<1e-4
    assert abs(surf.LastVParameter()-surf.FirstVParameter()-1.5)<1e-4


def test_periodic_seam_preserves_backtracking_notch():
    from mesh2step.reconstructors.analytic_faces import _periodic_loop_with_seam
    u=np.array([.2,1.,2.,2.3,2.1,2.5,3.5,4.5,5.5,6.1])
    v=np.array([0,0,0,-1,-1,0,0,0,0,0],dtype=float)
    result=_periodic_loop_with_seam(u,v,.05)
    assert result is not None
    us=np.array(result)[:,0]
    assert np.any(np.diff(us)<0) and min(q[1] for q in result)==-1.
    assert result[0][0]==0 and result[-1][0]==2*np.pi


def test_plane_edge_candidate_rejects_wrong_curve_sweep():
    from mesh2step.reconstructors.analytic_faces import _curve_follows_source_polyline
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.gp import gp_Pnt
    source=np.c_[np.linspace(0.,10.,20),np.zeros(20),np.zeros(20)]
    bad=GC_MakeArcOfCircle(gp_Pnt(0,0,0),gp_Pnt(5,2,0),gp_Pnt(10,0,0)).Value()
    assert not _curve_follows_source_polyline(bad,source)
    a=np.linspace(0.,np.pi/2,50)
    goodpts=np.c_[5*np.cos(a),5*np.sin(a),np.zeros_like(a)]
    good=GC_MakeArcOfCircle(gp_Pnt(*goodpts[0]),gp_Pnt(*goodpts[25]),gp_Pnt(*goodpts[-1])).Value()
    assert _curve_follows_source_polyline(good,goodpts)


def test_dense_d_shaped_rim_does_not_become_full_circle_or_ellipse():
    from mesh2step.reconstructors.analytic_faces import _fit_2d_circle_check
    from mesh2step.geometry.complex_topology import fit_2d_ellipse_check
    a=np.linspace(np.deg2rad(22),np.deg2rad(338),120)
    # Every point is exactly circular, but the closing chord is intentional.
    p=np.c_[9*np.cos(a),9*np.sin(a)]
    assert not _fit_2d_circle_check(p)[0]
    q=np.c_[12*np.cos(a),8*np.sin(a)]
    assert not fit_2d_ellipse_check(q)[0]


def test_near_tolerance_sagitta_uses_finer_sampling_without_relaxing_gate(tmp_path):
    from OCP.gp import gp_Ax2
    source=trimesh.creation.cylinder(radius=20.,height=10.,sections=48)
    step=tmp_path/"cylinder.step"
    shape=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0,0,-5),gp_Dir(0,0,1)),20.,10.).Shape()
    export_step(shape,step,use_xde=False)
    result=audit_delivery(step,source)
    assert result["quality_grade"]=="A",result
    d=result["deviation"]
    assert max(d["mesh_to_step"]["max_mm"],d["step_to_mesh"]["max_mm"])+d["brep_tessellation_deflection_mm"]<=.05
    # The comparison always keeps the true tolerance; finer sampling is
    # only triggered if the first tessellation leaves uncertainty.
    if "coarse_tessellation" in d:
        assert d["brep_tessellation_deflection_mm"]<d["coarse_tessellation"]["deflection_mm"]


def test_reference_facets_keep_source_shared_edges_and_boundary(tmp_path):
    """A patch is still a C reference; source adjacency must not be discarded."""
    import numpy as np
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    from mesh2step.export.step_audit import audit_shape
    from mesh2step.reconstructors.feature_surfaces import _build_indexed_triangle_faces

    points = np.array([[0.,0.,0.], [2.,0.,0.], [2.,2.,0.], [0.,2.,1.]])
    faces = _build_indexed_triangle_faces(points, np.array([[0,1,2], [0,2,3]]))
    b = BRep_Builder()
    comp = TopoDS_Compound()
    b.MakeCompound(comp)
    assert len(faces) == 2
    for face in faces:
        b.Add(comp,face)
    audit = audit_shape(comp)
    assert audit["brep_valid"]
    assert audit["num_edges"] == 5
    assert audit["free_edges"] == 4
    assert audit["nonmanifold_edges"] == 0
    assert not audit["is_solid"]
    from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
    from mesh2step.reconstructors.feature_surfaces import _pack_connected_reference_patches
    from mesh2step.export.step_audit import audit_step
    patches = _pack_connected_reference_patches(faces)
    assert len(patches) == 1
    exported = tmp_path / "source_patch.step"
    writer = STEPControl_Writer()
    writer.Transfer(patches[0], STEPControl_AsIs)
    writer.Write(str(exported))
    readback = audit_step(exported)
    assert readback["num_faces"] == 2
    assert readback["num_edges"] == 5
    assert readback["free_edges"] == 4
    assert not readback["is_solid"]


def test_explicit_scan_rim_repair_does_not_modify_clean_or_unrelated_geometry():
    import numpy as np
    import trimesh
    from mesh2step.io.denoising import (
        denoise_supported_cylinder_scan, recover_isolated_cylinder_rim_spikes,
    )
    meshes = [
        trimesh.creation.cylinder(radius=20.,height=35.,sections=96),
        trimesh.creation.icosphere(subdivisions=3,radius=20.),
    ]
    for mesh in meshes:
        old = mesh.vertices.copy()
        repaired, count = recover_isolated_cylinder_rim_spikes(mesh)
        assert count == 0
        assert np.array_equal(old,repaired.vertices)
        assert denoise_supported_cylinder_scan(repaired,.3) is None


def test_original_cad_benchmark_comparison_independent_of_input_stl(tmp_path):
    from scripts.run_real_mesh_benchmark import compare_original_cad
    source = tmp_path / "cad.step"
    other = tmp_path / "other.step"
    export_step(BRepPrimAPI_MakeBox(3, 4, 5).Shape(), source, use_xde=False)
    export_step(BRepPrimAPI_MakeBox(3, 4, 5.25).Shape(), other, use_xde=False)
    same = compare_original_cad(source, source)
    wrong = compare_original_cad(source, other)
    assert same["sampled_max_plus_two_deflections_mm"] < .005
    assert wrong["step_to_source_cad"]["max_mm"] > .24


def test_exact_full_sphere_deviation_does_not_apply_to_trimmed_sphere():
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    from OCP.gp import gp_Pnt
    from mesh2step.reconstructors.multi_body import _complete_sphere_distances, fast_brep_deviation_kdtree

    center = np.array([3., -4., 5.])
    pts = center + np.array([[10.2, 0., 0.], [0., -9.7, 0.], [0., 0., 10.]])
    sphere=BRepPrimAPI_MakeSphere(gp_Pnt(*center),10.).Shape()
    _,_,distances=fast_brep_deviation_kdtree(sphere,pts)
    np.testing.assert_allclose(distances,[.2,.3,0],atol=1e-9)
    hemisphere=BRepPrimAPI_MakeSphere(gp_Pnt(*center),10.,0.,np.pi/2).Shape()
    assert _complete_sphere_distances(hemisphere,pts) is None


def test_conversion_stage_timings_reconcile_with_elapsed(tmp_path):
    from mesh2step.pipeline import convert_mesh_to_step
    from mesh2step.core.types import PipelineConfig
    stl=tmp_path/"timed.stl"
    trimesh.creation.box(extents=[3,4,5]).export(stl)
    seen=[]
    rep=convert_mesh_to_step(stl,tmp_path/"timed.step",
                            PipelineConfig(input_unit="mm"),
                            stage_callback=lambda name,seconds:seen.append((name,seconds)))
    expected=["load_preprocess","segment","fit","region_refinement",
              "regularize_features","reconstruct","export","delivery_audit"]
    assert [n for n,_ in seen]==expected
    assert list(rep.stage_seconds)==expected
    assert all(t>=0 for _,t in seen)
    assert abs(sum(rep.stage_seconds.values())-rep.elapsed_sec)<.01
    assert rep.quality_grade=="A"


def test_exact_coplanar_reference_quads_keep_source_area_and_coverage():
    from mesh2step.reconstructors.feature_surfaces import _build_indexed_triangle_faces
    from mesh2step.export.step_audit import audit_shape
    pts=np.array([[0.,0.,0.],[3.,0.,0.],[3.,2.,0.],[0.,2.,0.]])
    tris=np.array([[0,1,2],[0,2,3]])
    out=_build_indexed_triangle_faces(pts,tris,merge_coplanar_pairs=True)
    assert out.represented_triangles==2 and out.merged_pairs==1 and len(out)==1
    a=audit_shape(out[0])
    assert a["brep_valid"] and a["num_edges"]==4 and a["free_edges"]==4
    assert abs(a["surface_area_mm2"]-6.)<1e-9
    pts[3,2]=.01
    out=_build_indexed_triangle_faces(pts,tris,merge_coplanar_pairs=True)
    assert out.represented_triangles==2 and out.merged_pairs==0 and len(out)==2


def test_regularization_preserves_distinct_precisely_measured_planes_and_axes():
    from mesh2step.core.types import PipelineConfig, FaceRegion, PrimitiveFit, PrimitiveType
    from mesh2step.geometry.regularization import regularize_primitives
    # Two exact parallel surfaces only .08 mm apart: close in space does
    # not mean coplanar. A real offset must survive regularization.
    vertices=np.array([[x,y,z] for z in [0.,.08] for x,y in [(0.,0.),(1.,0.),(1.,1.),(0.,1.)]])
    faces=np.array([[0,1,2],[0,2,3],[4,5,6],[4,6,7]])
    regions=[FaceRegion(i,np.arange(2*i,2*i+2),1.,np.array([0.,0.,1.])) for i in range(2)]
    fits={i:PrimitiveFit(i,PrimitiveType.PLANE,{"origin":np.array([0.,0.,z]),"normal":np.array([0.,0.,1.])},
                         0.,0.,1.) for i,z in enumerate([0.,.08])}
    mesh=SimpleNamespace(vertices=vertices,faces=faces)
    stats=regularize_primitives(mesh,regions,fits,PipelineConfig())
    assert stats.coplanar_snapped==0
    assert fits[0].params["origin"][2]==0.
    assert fits[1].params["origin"][2]==.08

    # Two disjoint axial ranges, precise but distinct cylinder axes.
    uv=np.linspace(0,2*np.pi,32,endpoint=False)
    points=[];tri=[];regions=[];fits={}
    for i,(x,z,r) in enumerate([(0.,0.,1.),(.08,4.,2.)]):
        base=len(points);face_start=len(tri)
        points.extend([[x+r*np.cos(t),r*np.sin(t),z+h] for h in [0.,2.] for t in uv])
        for k in range(len(uv)):
            a=base+k;b=base+(k+1)%len(uv);c=b+len(uv);d=a+len(uv)
            tri.extend([(a,b,c),(a,c,d)])
        ids=np.arange(face_start,len(tri))
        regions.append(FaceRegion(i,ids,4*np.pi*r,np.array([1.,0.,0.])))
        fits[i]=PrimitiveFit(i,PrimitiveType.CYLINDER,{"origin":np.array([x,0.,z]),
            "axis":np.array([0.,0.,1.]),"radius":r,"outward":True},0.,0.,1.)
    mesh=SimpleNamespace(vertices=np.array(points),faces=np.array(tri))
    stats=regularize_primitives(mesh,regions,fits,PipelineConfig())
    assert stats.coaxial_snapped==0
    assert abs(fits[0].params["origin"][0])<1e-12
    assert abs(fits[1].params["origin"][0]-.08)<1e-12


def test_unresolved_large_region_explicit_budget_preflight_does_not_build():
    from mesh2step.core.types import FaceRegion, PipelineConfig, PrimitiveFit, PrimitiveType
    from mesh2step.reconstructors.brep_builder import reconstruct_brep
    from mesh2step.reconstructors.feature_surfaces import ReferenceBudgetExceeded
    region=FaceRegion(0,np.arange(1001),1.,np.array([0.,0.,1.]))
    fit=PrimitiveFit(0,PrimitiveType.FREEFORM,{},.1,.2,0.)
    import pytest
    with pytest.raises(ReferenceBudgetExceeded,match="1001 unresolved source triangles"):
        reconstruct_brep(None,[region],{0:fit},PipelineConfig(max_speculative_region_faces=1000))


def test_reference_reduction_preserves_source_surface_not_only_topology():
    from mesh2step.reconstructors.feature_surfaces import _simplify_region_tris_vertex_cluster
    from mesh2step.export.step_audit import _sample_surface,_surface_distances
    import trimesh
    m=trimesh.creation.icosphere(subdivisions=3,radius=10.)
    v,t=_simplify_region_tris_vertex_cluster(m.vertices,m.faces,target_tris=80,
                                            max_sampled_deviation_mm=.02)
    # A reduction within the source tolerance or the entire original
    # reference are both allowed, but not a grossly flattened sphere.
    ids,inv=np.unique(t.ravel(),return_inverse=True);v=v[ids];t=inv.reshape(-1,3)
    d1=_surface_distances(_sample_surface(m.vertices,m.faces,count=192),v,t)
    d2=_surface_distances(_sample_surface(v,t,count=192),m.vertices,m.faces)
    assert max(d1.max(),d2.max())<=.02+1e-8


def test_export_sanitization_may_not_silently_drop_faces(tmp_path,monkeypatch):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    import mesh2step.export.step_exporter as ex
    original=BRepPrimAPI_MakeBox(2.,3.,4.).Shape()
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopAbs import TopAbs_FACE
    e=TopExp_Explorer(original,TopAbs_FACE)
    monkeypatch.setattr(ex,"_sanitize_shape_for_step",lambda _s:e.Current())
    import pytest
    dest=tmp_path/"forbidden_incomplete.step"
    with pytest.raises(RuntimeError,match="changed face count"):
        ex.export_step(original,dest,use_xde=False)
    assert not dest.exists()


def test_source_void_shells_preserved_and_never_deleted():
    from types import SimpleNamespace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.gp import gp_Pnt
    from mesh2step.geometry.brep_sampling import _extract_brep_triangulation
    from mesh2step.reconstructors.void_shells import (
        oriented_source_shells, assemble_source_voids, verify_source_void_shells,
    )
    from mesh2step.export.step_audit import audit_shape
    import trimesh

    outer=BRepPrimAPI_MakeBox(10.,10.,10.).Shape()
    hole=BRepPrimAPI_MakeBox(gp_Pnt(3,3,3),2.,2.,2.).Shape()
    intended=BRepAlgoAPI_Cut(outer,hole).Shape()
    # BRep mesh extraction duplicates face-local vertices; trimesh welding
    # preserves the source triangle orientations, including negative shell.
    v,f=_extract_brep_triangulation(intended,linear_deflection=.01)
    # BRep extraction may return local face winding. Build the explicit
    # source from independent material and inward inner boundaries.
    a=trimesh.creation.box(extents=[10,10,10]);a.apply_translation([5,5,5])
    b=trimesh.creation.box(extents=[2,2,2]);b.apply_translation([4,4,4]);b.invert()
    source=trimesh.util.concatenate([a,b])
    mesh=SimpleNamespace(vertices=np.asarray(source.vertices),faces=np.asarray(source.faces))
    shells=oriented_source_shells(mesh.vertices,mesh.faces)
    assert sorted(round(x["volume"]) for x in shells)==[-8,1000]
    merged=assemble_source_voids([outer,hole],mesh,.05)
    assert merged is not None
    qa=audit_shape(merged)
    assert qa["is_solid"] and qa["num_solids"]==1 and qa["num_shells"]==2
    assert qa["num_faces"]==12 and abs(qa["volume_mm3"]-992)<1e-6
    assert verify_source_void_shells(merged,mesh.vertices,mesh.faces,.05)["void_shells"]==1
    assert verify_source_void_shells(outer,mesh.vertices,mesh.faces,.05) is None
    # An independently positive contained component is not a void.
    b.invert();positive=trimesh.util.concatenate([a,b])
    assert assemble_source_voids([outer,hole],positive,.05) is None


def test_export_rejection_uses_verified_reference_not_stale_file(tmp_path, monkeypatch):
    import mesh2step.pipeline as pipeline
    from mesh2step.core.types import PipelineConfig
    stl = tmp_path / "box.stl"
    out = tmp_path / "reference.step"
    trimesh.creation.box(extents=[3, 4, 5]).export(stl)
    out.write_text("previous content")
    from mesh2step.export import step_exporter
    original = step_exporter.export_step

    def reject_analytic(shape, path, **kwargs):
        if Path(path) == out:
            raise ValueError("refusing to drop invalid faces")
        return original(shape, path, **kwargs)

    monkeypatch.setattr(step_exporter, "export_step", reject_analytic)
    report = pipeline.convert_mesh_to_step(stl, out, PipelineConfig(fill_holes=False))
    assert report.quality_grade == "C"
    assert report.brep_valid
    assert audit_step(out)["brep_valid"]
    assert any("FACETED_REFERENCE" in w for w in report.warnings)


def test_no_replacement_when_all_exports_rejected(tmp_path, monkeypatch):
    import mesh2step.pipeline as pipeline
    from mesh2step.core.types import PipelineConfig
    stl = tmp_path / "box.stl"
    out = tmp_path / "reference.step"
    trimesh.creation.box(extents=[3, 4, 5]).export(stl)
    out.write_text("previous content")

    def reject(*args, **kwargs):
        raise ValueError("refusing invalid export")

    from mesh2step.export import step_exporter
    monkeypatch.setattr(step_exporter, "export_step", reject)
    with pytest.raises(ValueError, match="refusing invalid export"):
        pipeline.convert_mesh_to_step(stl, out, PipelineConfig(fill_holes=False))
    assert out.read_text() == "previous content"


def test_source_height_spline_keeps_actual_projected_trim():
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    n = 10
    u, v = np.meshgrid(np.linspace(-2, 2, n), np.linspace(-2, 2, n), indexing="ij")
    vertices = np.c_[u.ravel(), v.ravel(), (.16*u*u+.08*v*v).ravel()]
    triangles = []
    for i in range(n-1):
        for j in range(n-1):
            a = i*n+j
            triangles.extend([[a,a+n,a+n+1],[a,a+n+1,a+1]])
    triangles = np.array(triangles)
    face = _fit_source_heightfield_patch(triangles, vertices, .03)
    assert face is not None
    info = audit_shape(face)
    assert info["surface_types"] == {"GeomAbs_BSplineSurface":1}
    assert info["brep_valid"] and info["free_edges"] == 4*(n-1)
    assert sampled_patch_matches_source([face],vertices,triangles,.03,128)
    # Multiple boundary loops must not be silently filled.
    hole = triangles[np.arange(len(triangles)) != 80]
    assert _fit_source_heightfield_patch(hole, vertices, .03) is None


def test_multiple_disconnected_bodies_require_individual_source_identity(tmp_path):
    a=trimesh.creation.box(extents=[2,3,4]);a.apply_translation([1,1.5,2])
    b=trimesh.creation.box(extents=[3,4,5]);b.apply_translation([11.5,2,2.5])
    m=trimesh.util.concatenate([a,b])
    bb=BRep_Builder();compound=TopoDS_Compound();bb.MakeCompound(compound)
    bb.Add(compound,BRepPrimAPI_MakeBox(2,3,4).Shape())
    bb.Add(compound,BRepPrimAPI_MakeBox(gp_Pnt(10,0,0),3,4,5).Shape())
    p=tmp_path/"assembly.step";export_step(compound,p,use_xde=False)
    qa=audit_delivery(p,m)
    assert qa["quality_grade"]=="A",qa
    assert qa["source_solid_identity"]["matched_components"]==2
    # Missing smaller source component cannot be hidden by aggregate samples.
    wrong=tmp_path/"wrong.step";export_step(BRepPrimAPI_MakeBox(2,3,4).Shape(),wrong,use_xde=False)
    qa=audit_delivery(wrong,m)
    assert qa["quality_grade"]=="C" and "source_solid_identity" not in qa


def test_noop_scan_repair_preserves_stl_canonical_segmentation_inputs(tmp_path):
    import trimesh
    from mesh2step.core.types import PipelineConfig
    from mesh2step.io.mesh_loader import load_and_preprocess
    import numpy as np
    path=tmp_path/"clean_box.stl"
    trimesh.creation.box(extents=[10.,12.,15.]).export(path)
    baseline=load_and_preprocess(path,PipelineConfig(input_unit="mm",fill_holes=False,
              enable_denoising=False,enable_spike_removal=False))
    repair=load_and_preprocess(path,PipelineConfig(input_unit="mm",fill_holes=True,
              enable_denoising=True,enable_spike_removal=False))
    assert not repair.preprocess_report["geometry_repair_applied"]
    for key in ("vertices","faces","face_normals","face_areas","face_centroids",
                "face_adjacency","face_adjacency_edges","face_adjacency_angles","sharp_edge_mask"):
        np.testing.assert_array_equal(getattr(baseline,key),getattr(repair,key))


def test_noop_denoise_does_not_change_clean_cad_conversion(tmp_path):
    import trimesh
    from mesh2step.core.types import PipelineConfig
    from mesh2step.pipeline import convert_mesh_to_step
    path=tmp_path/"clean.stl"
    trimesh.creation.box(extents=[10.,12.,15.]).export(path)
    common={"input_unit":"mm","fill_holes":False,"enable_spike_removal":False}
    a=convert_mesh_to_step(path,tmp_path/"raw.step",PipelineConfig(**common))
    b=convert_mesh_to_step(path,tmp_path/"repair.step",PipelineConfig(**common,enable_denoising=True))
    assert a.quality_grade==b.quality_grade=="A"
    for key in ("num_faces","num_solids","free_edges","invalid_faces","surface_types","bbox_mm"):
        assert a.delivery_audit[key]==b.delivery_audit[key]


def test_gross_geometry_mismatch_replaces_bad_solid_with_source_reference(tmp_path, monkeypatch):
    import trimesh
    import mesh2step.pipeline as pipeline
    from mesh2step.core.types import PipelineConfig
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    import mesh2step.reconstructors.brep_builder as builder
    path=tmp_path/"box.stl"
    trimesh.creation.box(extents=[10,10,10]).export(path)
    def wrong_shape(mesh,regions,fits,cfg,**kw):
        # Obviously wrong dimensions, yet a perfectly valid BRep.
        return BRepPrimAPI_MakeBox(20.,20.,20.).Shape(),{
            "brep_valid":True,"is_solid":True,"volume_mm3":8000.,
            "brep_rms_mm":0.,"brep_max_mm":0.,"fillets_rebuilt":0,"warnings":[]}
    monkeypatch.setattr(builder,"reconstruct_brep",wrong_shape)
    r=pipeline.convert_mesh_to_step(path,tmp_path/"safe.step",PipelineConfig())
    assert r.quality_grade=="C"
    assert r.delivery_audit["initial_invalid_readback"]["is_solid"]
    assert r.delivery_audit["deviation"]["bbox_max_difference_mm"]<1e-6
    assert r.delivery_audit["deviation"]["mesh_to_step"]["max_mm"]<1e-6


def test_worker_state_recovery_rejects_gross_source_mismatch(tmp_path):
    from mesh2step.safe_worker import _apply_delivery_audit
    from mesh2step.core.types import PipelineConfig
    from mesh2step.io.mesh_loader import load_and_preprocess
    import trimesh
    source=tmp_path/"source.stl"
    trimesh.creation.box(extents=[3,4,5]).export(source)
    cfg=PipelineConfig(input_unit="mm")
    mesh=load_and_preprocess(source,cfg)
    path=tmp_path/"wrong.step"
    export_step(BRepPrimAPI_MakeBox(10,10,10).Shape(),path,use_xde=False)
    rep=_apply_delivery_audit({"warnings":[],"fallback_tier":"normal"},path,mesh,cfg)
    assert rep["quality_grade"]=="C"
    assert rep["delivery_audit"]["source_reference_recovery"]
    assert rep["delivery_audit"]["deviation"]["bbox_max_difference_mm"]<1e-6
    export_step(BRepPrimAPI_MakeBox(10,10,10).Shape(),path,use_xde=False)
    final=_apply_delivery_audit({"warnings":[],"fallback_tier":"ultra_safe"},path,mesh,cfg)
    assert final["quality_grade"]=="F" and final["delivery_audit"]["source_reference_unsafe"]


def test_assembly_export_audits_actual_source_components(tmp_path):
    import trimesh
    from mesh2step.core.types import PipelineConfig
    from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly
    a=trimesh.creation.box(extents=[4.,5.,6.])
    b=trimesh.creation.box(extents=[2.,3.,4.])
    b.apply_translation([15.,0.,0.])
    path=tmp_path/"two.stl"
    trimesh.util.concatenate([a,b]).export(path)
    stages=[]
    r=split_and_reconstruct_assembly(path,tmp_path/"two.step",PipelineConfig(input_unit="mm"),
                                     stage_callback=lambda name, duration: stages.append((name,duration)))
    assert r["quality_grade"]=="A",r["delivery_audit"]
    assert list(r["stage_seconds"].items())==stages
    assert stages[0][0]=="assembly_split" and stages[-1][0]=="assembly_readback_audit"
    assert all(duration>=0 for _,duration in stages)
    assert len([name for name,_ in stages if name.endswith("_segment")])==2
    assert r["delivery_audit"]["source_solid_identity"]["matched_components"]==2


def test_source_spline_charts_share_exact_indexed_boundary_through_step(tmp_path):
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch,_try_share_source_chart_edges
    from mesh2step.reconstructors.feature_surfaces import _pack_connected_reference_patches
    from types import SimpleNamespace
    n=13
    x,y=np.meshgrid(np.linspace(-3,3,n),np.linspace(-3,3,n),indexing="ij")
    vertices=np.c_[x.ravel(),y.ravel(),(.02*x*x+.01*y*y).ravel()]
    triangles=[[],[]]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j
            triangles[int(i>=6)].extend([[a,a+n,a+n+1],[a,a+n+1,a+1]])
    specs=[]
    for part in triangles:
        result=_fit_source_heightfield_patch(np.asarray(part),vertices,.03,grid_n=36,with_source_trim=True)
        assert result is not None
        specs.append(result[1])
    for num_curves, residual in ((2,np.empty((0,3),int)),(1,np.asarray(triangles[1]))):
        shared=_try_share_source_chart_edges(specs[:num_curves],residual,vertices,.03)
        assert shared is not None
        faces,info=shared
        assert info["free_edges"]==4*(n-1)
        assert info["num_faces"]==num_curves+len(residual)
        assert info["invalid_faces"]==0 and info["num_shells"]==1
        bb=BRep_Builder();comp=TopoDS_Compound();bb.MakeCompound(comp)
        for part in _pack_connected_reference_patches(faces):
            bb.Add(comp,part)
        output=tmp_path/f"shared{num_curves}.step"
        export_step(comp,output,use_xde=False)
        audit=audit_delivery(output,SimpleNamespace(vertices=vertices,faces=np.asarray(triangles[0]+triangles[1])),.03)
        assert audit["brep_valid"] and audit["free_edges"]==4*(n-1)
        assert audit["quality_grade"]=="C"
        dev=audit["deviation"]
        assert max(dev["mesh_to_step"]["max_mm"],dev["step_to_mesh"]["max_mm"])+dev["brep_tessellation_deflection_mm"]<=.03


def test_source_spline_halo_is_trim_preserving_and_does_not_cross_sharp_edges():
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch,_smooth_chart_halo,_build_region_adjacency
    # Two source-connected halves of a curved heightfield; one sharp
    # continuation is deliberately excluded by the source-normal rule.
    n=13
    x,y=np.meshgrid(np.linspace(-3,3,n),np.linspace(-3,3,n),indexing="ij")
    v=np.c_[x.ravel(),y.ravel(),(.04*x*x+.015*y*y).ravel()]
    t=[];core=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j
            if i<6:core.extend([len(t),len(t)+1])
            t.extend([[a,a+n,a+n+1],[a,a+n+1,a+1]])
    t=np.asarray(t);xyz=v[t];nrm=np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0])
    nrm/=np.linalg.norm(nrm,axis=1)[:,None]
    adj=_build_region_adjacency(t)
    halo=_smooth_chart_halo(core,adj,nrm)
    assert len(halo)>0 and not set(core)&set(halo)
    f=_fit_source_heightfield_patch(t[core],v,.03,grid_n=36,with_source_trim=True,support_triangles=t[halo])
    assert f is not None
    plain=_fit_source_heightfield_patch(t[core],v,.03,grid_n=36,with_source_trim=True)
    assert plain is not None
    assert np.array_equal(f[1][1],plain[1][1])
    assert np.allclose(f[1][2],plain[1][2])
    sharp=nrm.copy();sharp[np.setdiff1d(np.arange(len(t)),core)]=np.array([1.,0.,0.])
    assert len(_smooth_chart_halo(core,adj,sharp))==0


def test_exact_closed_source_facet_reference_can_be_a_valid_C_solid(tmp_path):
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.core.types import PipelineConfig
    from mesh2step.reconstructors.brep_builder import build_ultra_safe_faceted_shape
    from mesh2step.safe_worker import _apply_delivery_audit
    import trimesh
    p=tmp_path/"box.stl"
    trimesh.creation.box(extents=[4,5,6]).export(p)
    cfg=PipelineConfig()
    mesh=load_and_preprocess(p,cfg)
    shape,info=build_ultra_safe_faceted_shape(mesh,max_tris=len(mesh.faces))
    assert info["exact_faceted_reference_solid"] and info["is_solid"]
    out=tmp_path/"faceted_solid.step"
    export_step(shape,out,use_xde=False)
    r=_apply_delivery_audit({"fallback_tier":"ultra_safe","warnings":[],
       "exact_faceted_reference_solid":True},out,mesh,cfg)
    assert r["quality_grade"]=="C" and r["is_solid"]
    assert r["delivery_audit"]["exact_faceted_reference_solid"]
    assert r["delivery_audit"]["free_edges"]==0
    assert r["delivery_audit"]["deviation"]["volume_relative_difference"]<1e-6


def test_missing_face_tessellation_cannot_pass_source_delivery_gate(tmp_path, monkeypatch):
    from mesh2step.geometry import brep_sampling
    m=trimesh.creation.box(extents=[3,4,5])
    m.apply_translation([1.5,2,2.5])
    p=tmp_path/"one_unmeshed_face.step"
    export_step(BRepPrimAPI_MakeBox(3,4,5).Shape(),p,use_xde=False)
    original=brep_sampling._get_triangulation
    calls=[0]
    def hide_one_face(face,loc):
        calls[0]+=1
        # A persistently missing face cannot become accepted through
        # finer retries. A transient coarse failure may be resolved only
        # when the entire native face set is independently tessellated.
        return None if calls[0]%2==0 else original(face,loc)
    monkeypatch.setattr(brep_sampling,"_get_triangulation",hide_one_face)
    result=audit_delivery(p,m)
    assert result["is_solid"] and result["brep_valid"]
    assert result["quality_grade"]=="C"
    assert "deviation" not in result
    assert any("missing a face" in reason for reason in result["quality_reasons"])
    from mesh2step.export.delivery_recovery import gross_source_mismatch
    assert gross_source_mismatch(result, .05)


def test_optional_exact_closed_reference_preserves_closed_source(tmp_path):
    from mesh2step.core.types import PipelineConfig
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.export.delivery_recovery import recover_source_reference
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    source=tmp_path/"source.stl"
    trimesh.creation.box(extents=[3,4,5]).export(source)
    cfg=PipelineConfig(input_unit="mm")
    mesh=load_and_preprocess(source,cfg)
    builder=BRep_Builder(); compound=TopoDS_Compound();builder.MakeCompound(compound)
    for tri in mesh.faces:
        poly=BRepBuilderAPI_MakePolygon()
        for v in mesh.vertices[tri]:
            poly.Add(gp_Pnt(*map(float,v)))
        poly.Close()
        builder.Add(compound,BRepBuilderAPI_MakeFace(poly.Wire()).Face())
    path=tmp_path/"unshared.step"
    export_step(compound,path,use_xde=False)
    initial=audit_delivery(path,mesh)
    assert initial["brep_valid"] and not initial["is_solid"] and initial["free_edges"]>0
    warnings=[]
    a=recover_source_reference(path,mesh,cfg,initial,warnings)
    assert a["source_reference_closed_alternative"]
    assert a["exact_faceted_reference_solid"] and a["quality_grade"]=="C"
    assert a["is_solid"] and a["free_edges"]==0
    assert a["num_faces"]==len(mesh.faces)
    assert a["deviation"]["volume_relative_difference"]<1e-6
    assert audit_step(path)["is_solid"]


def test_open_assembly_component_audit_detects_small_missing_face():
    from mesh2step.export.step_audit import verify_open_assembly_source_components,_shape_map,_map_items
    from mesh2step.export.delivery_recovery import gross_source_mismatch
    from OCP.TopAbs import TopAbs_FACE
    a=trimesh.creation.box(extents=[100,100,100]);a.apply_translation([50,50,50])
    b=trimesh.creation.box(extents=[2,2,2]);b.apply_translation([201,1,1])
    source=trimesh.util.concatenate([a,b])
    builder=BRep_Builder();compound=TopoDS_Compound();builder.MakeCompound(compound)
    builder.Add(compound,BRepPrimAPI_MakeBox(100,100,100).Shape())
    small=BRepPrimAPI_MakeBox(gp_Pnt(200,0,0),2,2,2).Shape()
    opened=TopoDS_Compound();builder.MakeCompound(opened)
    for i,face in enumerate(_map_items(_shape_map(small,TopAbs_FACE))):
        if i!=0:builder.Add(opened,face)
    builder.Add(compound,opened)
    result=verify_open_assembly_source_components(compound,source.vertices,source.faces,.05)
    assert result is not None and result["matched_components"]==2
    assert result["gross_geometry_mismatch"]
    assert sum(c["gross_geometry_mismatch"] for c in result["components"])==1
    assert gross_source_mismatch({"brep_valid":True,"source_reference_component_identity":result},.05)


def test_open_assembly_wrong_component_placement_is_unsafe():
    from mesh2step.export.step_audit import verify_open_assembly_source_components
    a=trimesh.creation.box(extents=[100,100,100]);a.apply_translation([50,50,50])
    b=trimesh.creation.box(extents=[2,2,2]);b.apply_translation([201,1,1])
    source=trimesh.util.concatenate([a,b])
    builder=BRep_Builder();compound=TopoDS_Compound();builder.MakeCompound(compound)
    builder.Add(compound,BRepPrimAPI_MakeBox(100,100,100).Shape())
    builder.Add(compound,BRepPrimAPI_MakeBox(gp_Pnt(201,0,0),2,2,2).Shape())
    result=verify_open_assembly_source_components(compound,source.vertices,source.faces,.05)
    assert result is not None and result["gross_geometry_mismatch"]
    assert result["unmatched_source_components"]


def test_source_heightfield_preserves_inner_trim_hole(tmp_path):
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from OCP.TopAbs import TopAbs_WIRE
    from OCP.TopExp import TopExp_Explorer
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.TopAbs import TopAbs_OUT
    n=13;x,y=np.meshgrid(np.linspace(-3,3,n),np.linspace(-3,3,n),indexing="ij")
    v=np.c_[x.ravel(),y.ravel(),(.01*x*x+.01*y*y).ravel()]
    t=[]
    for i in range(n-1):
        for j in range(n-1):
            if 4<=i<8 and 4<=j<8:continue
            a=i*n+j;t.extend([[a,a+n,a+n+1],[a,a+n+1,a+1]])
    f=_fit_source_heightfield_patch(np.asarray(t),v,.03,grid_n=36,with_source_trim=True)
    assert f is not None and f[1] is None
    wire=TopExp_Explorer(f[0],TopAbs_WIRE);count=0
    while wire.More():count+=1;wire.Next()
    assert count==2
    p=tmp_path/"hole.step";export_step(f[0],p,use_xde=False)
    # The source mesh has no vertices in the removed region: compact the
    # grid's unreferenced construction points before source QA.
    used,inv=np.unique(np.asarray(t).ravel(),return_inverse=True)
    audit=audit_delivery(p,SimpleNamespace(vertices=v[used],faces=inv.reshape(-1,3)),.03)
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from mesh2step.export.step_audit import read_step_shape
    gap=BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(0,0,0)).Vertex(),read_step_shape(p))
    gap.Perform()
    assert gap.IsDone() and gap.Value()>.9  # center of source hole remains absent
    assert audit["brep_valid"] and audit["num_faces"]==1
    assert audit["quality_grade"]=="C"
    d=audit["deviation"]
    assert max(d["mesh_to_step"]["max_mm"],d["step_to_mesh"]["max_mm"])+d["brep_tessellation_deflection_mm"]<=.03


def test_explicit_assembly_retains_inward_shell_without_positive_material(tmp_path):
    from mesh2step.core.types import PipelineConfig
    from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly
    from types import SimpleNamespace
    import trimesh
    outer=trimesh.creation.box(extents=[10,10,10])
    inner=trimesh.creation.box(extents=[2,2,2]);inner.invert()
    src=trimesh.util.concatenate([outer,inner])
    path=tmp_path/"mixed.stl";src.export(path)
    cfg=PipelineConfig(input_unit="mm")
    q=split_and_reconstruct_assembly(path,tmp_path/"mixed.step",cfg)
    assert q["quality_grade"]=="C",q["delivery_audit"]
    assert q["num_solids"]==1
    assert sum(bool(b["inward_source_reference"]) for b in q["bodies"])==1
    identity=q["delivery_audit"]["source_reference_component_identity"]
    assert identity["all_sampled_geometry_within_tolerance"]
    inward=next(c for c in identity["components"] if c["source_signed_volume_mm3"]<0)
    assert inward["inward_reference_signed_volume_mm3"]==pytest.approx(-8.)
    assert not inward["top_level_solid"]


def test_spatial_triangle_witnesses_retain_small_features_and_interiors():
    from mesh2step.export.step_audit import _spatial_triangle_witnesses
    # A tiny feature has negligible area-weighted probability. The spatial
    # cell includes many large triangles and one tiny triangle. Its interior
    # must nevertheless be selected.
    large=np.array([[0.,0.,0.],[2.,0.,0.],[0.,2.,0.]])
    tiny=np.array([[.64,.64,0.],[.641,.64,0.],[.64,.641,0.]])
    triangles=np.concatenate([np.repeat(large[None],2048,axis=0),tiny[None]],axis=0)
    verts=triangles.reshape(-1,3); faces=np.arange(len(verts)).reshape(-1,3)
    w=_spatial_triangle_witnesses(verts,faces)
    assert len(w)<=1024 and any(np.allclose(p,tiny.mean(axis=0)) for p in w)
    assert any(np.allclose(p,large.mean(axis=0)) for p in w)
    np.testing.assert_array_equal(w,_spatial_triangle_witnesses(verts,faces))
    np.testing.assert_array_equal(_spatial_triangle_witnesses(verts,faces[:2]),triangles[:2].mean(axis=1))


@pytest.mark.parametrize("reject_final",[False,True])
def test_closed_shell_mass_discrepancy_requires_strict_source_readback(tmp_path,monkeypatch,reject_final):
    from mesh2step.export import step_audit
    from mesh2step.core.occ_compat import as_shell
    from mesh2step.core.types import PipelineConfig
    from OCP.TopAbs import TopAbs_SHELL,TopAbs_SOLID
    # Use native STEP and an actual independent source. Simulate the
    # observed pre-write integration discrepancy only, not final QA.
    m=trimesh.creation.box(extents=[3,4,5]);m.apply_translation([1.5,2,2.5])
    shell=as_shell(next(step_audit._map_items(step_audit._shape_map(BRepPrimAPI_MakeBox(3,4,5).Shape(),TopAbs_SHELL))))
    p=tmp_path/"before.step";export_step(shell,p,use_xde=False)
    old_bytes=p.read_bytes()
    original=step_audit.audit_shape;final_audit=step_audit.audit_delivery
    calls=0
    def simulate_prewrite_mass(shape):
        nonlocal calls
        a=original(shape)
        if shape.ShapeType()==TopAbs_SOLID and a["is_solid"]:
            calls+=1
            if calls==1:a["volume_mm3"]*=1.00035
        return a
    monkeypatch.setattr(step_audit,"audit_shape",simulate_prewrite_mass)
    def final(*args,**kwargs):
        a=final_audit(*args,**kwargs)
        if reject_final:
            a["quality_grade"]="C"
        return a
    monkeypatch.setattr(step_audit,"audit_delivery",final)
    verified={}
    assert step_audit.try_promote_closed_shell(p,m,PipelineConfig(),verified_audit=verified)==(not reject_final)
    if reject_final:
        assert not verified and p.read_bytes()==old_bytes
    else:
        assert verified["quality_grade"]=="A" and verified["is_solid"]
        assert verified["closed_shell_source_roundtrip"]["roundtrip_sampled_max_mm"]<1e-6

def test_missing_coarse_tessellation_retries_finer_and_covers_every_face(tmp_path,monkeypatch):
    from mesh2step.geometry import brep_sampling
    source=trimesh.creation.box(extents=[3,4,5]);source.apply_translation([1.5,2,2.5])
    p=tmp_path/"box.step";export_step(BRepPrimAPI_MakeBox(3,4,5).Shape(),p,use_xde=False)
    original=brep_sampling._extract_brep_triangulation
    calls=[]
    def mock(shape,linear_deflection=.05,**kw):
        calls.append(linear_deflection)
        if len(calls)==1:raise ValueError("OCCT tessellation missing a face; source comparison is incomplete")
        return original(shape,linear_deflection=linear_deflection,**kw)
    monkeypatch.setattr(brep_sampling,"_extract_brep_triangulation",mock)
    a=audit_delivery(p,source,.05)
    assert a["quality_grade"]=="A" and a["deviation"]["native_face_witness_count"]==6
    assert calls[0]==.01 and calls[1]<calls[0]
    assert a["tessellation_retries"][0]["deflection_mm"]==.01
    assert a["deviation"]["brep_tessellation_deflection_mm"]==calls[1]

def test_persistent_missing_native_face_is_never_verified(tmp_path,monkeypatch):
    from mesh2step.geometry import brep_sampling
    source=trimesh.creation.box(extents=[3,4,5]);source.apply_translation([1.5,2,2.5])
    p=tmp_path/"box.step";export_step(BRepPrimAPI_MakeBox(3,4,5).Shape(),p,use_xde=False)
    calls=[]
    def missing(shape,linear_deflection=.05,**kw):
        calls.append(linear_deflection)
        raise ValueError("OCCT tessellation missing a face; source comparison is incomplete")
    monkeypatch.setattr(brep_sampling,"_extract_brep_triangulation",missing)
    a=audit_delivery(p,source,.05)
    assert a["quality_grade"] not in ("A","B")
    assert "deviation" not in a and len(calls)==3


def test_mostly_faceted_open_mixed_reference_prefers_verified_closed_source(tmp_path):
    """A few spline faces do not excuse a predominantly triangular open
    output that fails the strict source bound. An exact closed C reference
    is preferred; no native recovery or source repair is claimed."""
    from mesh2step.core.types import PipelineConfig
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.export.delivery_recovery import recover_source_reference,gross_source_mismatch
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon,BRepBuilderAPI_NurbsConvert
    source=tmp_path/"source.stl"
    trimesh.creation.box(extents=[3,4,5]).subdivide().subdivide().export(source)
    cfg=PipelineConfig(input_unit="mm")
    mesh=load_and_preprocess(source,cfg)
    builder=BRep_Builder();compound=TopoDS_Compound();builder.MakeCompound(compound)
    minx=float(mesh.vertices[:,0].min());changed=False
    for i,tri in enumerate(mesh.faces):
        poly=BRepBuilderAPI_MakePolygon()
        vertices=mesh.vertices[tri].copy()
        if not changed and np.allclose(vertices[:,0],minx):
            vertices[:,0]-=.06
            changed=True
        for v in vertices:poly.Add(gp_Pnt(*map(float,v)))
        poly.Close()
        face=BRepBuilderAPI_MakeFace(poly.Wire()).Face()
        if i==1:face=BRepBuilderAPI_NurbsConvert(face,True).Shape()
        builder.Add(compound,face)
    assert changed
    path=tmp_path/"mixed_open.step"
    export_step(compound,path,use_xde=False)
    initial=audit_delivery(path,mesh,cfg.rms_threshold_mm)
    assert initial["brep_valid"] and not initial["is_solid"]
    assert initial["surface_types"].get("GeomAbs_BSplineSurface",0)>0
    assert initial["triangular_planar_faces"]/initial["num_faces"]>.9
    assert initial["deviation"]["bbox_max_difference_mm"]>.05
    assert not gross_source_mismatch(initial,.05)
    out=recover_source_reference(path,mesh,cfg,initial,[])
    assert out["source_reference_closed_alternative"]
    assert out["exact_faceted_reference_solid"] and out["quality_grade"]=="C"
    assert out["is_solid"] and not out["free_edges"] and not out["invalid_faces"]
    assert out["num_faces"]==len(mesh.faces)
    assert out["deviation"]["volume_relative_difference"]<1e-6
    assert audit_step(path)["is_solid"]
