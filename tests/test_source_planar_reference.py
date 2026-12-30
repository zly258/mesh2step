import numpy as np
import pytest
from mesh2step.geometry.source_resolution import circle_loop_resolution,cylinder_source_resolution
from mesh2step.core.types import FaceRegion,PrimitiveFit,PrimitiveType,PipelineConfig
from mesh2step.reconstructors.source_planar_reference import _oriented_boundary_loops,_planar_source_groups,build_planar_source_reference
from mesh2step.export.step_audit import audit_shape,audit_delivery
from mesh2step.export.step_exporter import export_step
from mesh2step.io.mesh_loader import load_and_preprocess
from types import SimpleNamespace
import trimesh


def test_coarse_ring_reports_chord_not_nominal_design():
    angle=np.arange(12)*2*np.pi/12
    points=np.c_[25*np.cos(angle),25*np.sin(angle),np.zeros(len(angle))]
    r=circle_loop_resolution(points,.05)
    assert r and r["vertex_count"]==12
    assert r["fitted_radius_mm"]==pytest.approx(25)
    assert r["max_source_chord_deviation_mm"]==pytest.approx(25*(1-np.cos(np.pi/12)))
    assert r["same_center_minimax_lower_bound_mm"]>.42
    assert not r["design_intent_verified"]
    assert circle_loop_resolution(points,.9) is None
    assert circle_loop_resolution(points[:7],.05) is None
    points[2,:2]*=.95
    assert circle_loop_resolution(points,.05) is None


def test_cylinder_source_interior_witness_detects_perfect_vertex_fit():
    n=12;angle=np.arange(n)*2*np.pi/n
    xy=np.c_[25*np.cos(angle),25*np.sin(angle)]
    v=np.vstack([np.c_[xy,np.zeros(n)],np.c_[xy,np.ones(n)*100]])
    t=np.array([[i,(i+1)%n,n+(i+1)%n] for i in range(n)]+[[i,n+(i+1)%n,n+i] for i in range(n)])
    m=SimpleNamespace(vertices=v,faces=t)
    reg=FaceRegion(0,np.arange(len(t)),1.,np.array([0,0,1.]))
    fit=PrimitiveFit(0,PrimitiveType.CYLINDER,dict(origin=np.zeros(3),axis=np.array([0,0,1.]),radius=25.,outward=True),0.,0.,1.)
    x=cylinder_source_resolution(m,reg,fit,.05)
    assert x["vertex_residual_mm"]<1e-10
    assert x["max_source_interior_deviation_mm"]==pytest.approx(.8518543428)
    assert x["area_fraction_over_twice_tolerance"]==1
    assert cylinder_source_resolution(m,reg,fit,1.) is None


def test_planar_grouping_keeps_hole_orientation_and_branches():
    # Four quads surround a real square opening; directed internal edges
    # disappear and the hole remains as an independent boundary loop.
    t=np.array([[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]])
    loops=_oriented_boundary_loops(t)
    assert len(loops)==2
    assert {frozenset(x) for x in loops}=={frozenset(range(4)),frozenset(range(4,8))}
    assert _oriented_boundary_loops(np.array([[0,1,2],[0,3,4]])) is None


def test_source_planar_native_reference_keeps_closed_polygon_and_actual_mesh(tmp_path):
    raw=trimesh.creation.cylinder(radius=25.,height=100.,sections=12)
    p=tmp_path/"coarse.stl";raw.export(p)
    mesh=load_and_preprocess(p,PipelineConfig(input_unit="mm"))
    result=build_planar_source_reference(mesh,min_triangles=1)
    assert result
    shape,info=result
    assert info["reference_only"] and info["source_triangle_coverage"]==len(mesh.faces)
    assert info["native_faces"]==14
    out=tmp_path/"actual.step";export_step(shape,out,use_xde=False)
    q=audit_delivery(out,mesh,.05)
    assert q["is_solid"] and q["num_faces"]==14 and q["free_edges"]==0
    assert q["surface_types"]=={"GeomAbs_Plane":14}
    assert q["deviation"]["mesh_to_step"]["max_mm"]<1e-5
    assert q["deviation"]["volume_relative_difference"]<1e-6


def test_planar_reference_recovery_keeps_grade_c_and_never_publishes_failed_trial(tmp_path,monkeypatch):
    from mesh2step.export import delivery_recovery
    p=tmp_path/"coarse.stl"
    # Use enough original triangles to meet the bounded fallback admission.
    raw=trimesh.creation.cylinder(radius=25.,height=100.,sections=30)
    raw.export(p);mesh=load_and_preprocess(p,PipelineConfig(input_unit="mm"))
    cfg=PipelineConfig()
    delivery={"brep_valid":False,"quality_grade":"F","source_resolution_conflicts":[{"max_source_chord_deviation_mm":.13}]}
    output=tmp_path/"replacement.step"
    q=delivery_recovery.recover_source_reference(output,mesh,cfg,delivery,[])
    assert q["quality_grade"]=="C" and q["is_solid"]
    assert q["planar_source_reference"]["source_triangle_coverage"]==len(mesh.faces)
    assert q["num_faces"]==32 and q["free_edges"]==0
    # Corrupt only the grouped trial audit; the exact-triangle fallback
    # must remain available rather than publish the unverified trial.
    original=delivery_recovery.audit_delivery
    def audit_fail_group(path,*args,**kwargs):
        q=original(path,*args,**kwargs)
        if "planar_source_reference" in str(path):
            q["deviation"]["mesh_to_step"]["max_mm"]=1.
        return q
    monkeypatch.setattr(delivery_recovery,"audit_delivery",audit_fail_group)
    q=delivery_recovery.recover_source_reference(output,mesh,cfg,delivery,[])
    assert q["quality_grade"]=="C" and q["is_solid"]
    assert q["exact_faceted_reference_solid"] and q["num_faces"]==len(mesh.faces)
    assert "planar_source_reference" not in q


def test_small_planar_source_strip_cannot_collapse_into_zero_area():
    from mesh2step.reconstructors.brep_builder import _planar_area_matches_source
    source_area=5.643770611115302e-6
    assert not _planar_area_matches_source(4.01044832394397e-10,source_area)
    assert _planar_area_matches_source(source_area*.95,source_area)
    assert not _planar_area_matches_source(0.,source_area)
    assert not _planar_area_matches_source(float("nan"),source_area)


def test_unfinished_planar_outer_face_never_receives_holes(monkeypatch):
    from OCP import BRepBuilderAPI
    from mesh2step.reconstructors.source_planar_reference import build_indexed_planar_patches
    # A genuine multiply connected planar patch. Simulate OCC rejecting
    # its first outer wire, which must not reach native Add(inner_wire).
    v=np.array([[-5,-5,0],[5,-5,0],[5,5,0],[-5,5,0],
                [-2,-2,0],[2,-2,0],[2,2,0],[-2,2,0]],dtype=float)
    t=np.array([[0,1,5],[0,5,4],[1,2,6],[1,6,5],
                [2,3,7],[2,7,6],[3,0,4],[3,4,7]],dtype=int)
    original=BRepBuilderAPI.BRepBuilderAPI_MakeFace
    bad_add_calls=[]
    class FailedOuter:
        def IsDone(self):return False
        def Add(self,_):
            bad_add_calls.append(True)
            raise AssertionError("must not access unfinished native face")
    calls=[]
    def failed_first(*args,**kwargs):
        if not calls:
            calls.append(True)
            return FailedOuter()
        return original(*args,**kwargs)
    monkeypatch.setattr(BRepBuilderAPI,"BRepBuilderAPI_MakeFace",failed_first)
    # Explicit instrumentation, independent of OCC's exception type.
    # The source fallback must still represent every original facet.
    result=build_indexed_planar_patches(v,t)
    assert result is not None
    fs,e=result
    assert len(fs)==len(t) and e["source_triangle_coverage"]==len(t)
    assert e["rejected_patch_groups"]==1
    assert not bad_add_calls


def test_compact_existing_c_only_after_actual_step_readback(tmp_path):
    from mesh2step.export.delivery_recovery import compact_verified_planar_reference
    from mesh2step.reconstructors.brep_builder import build_ultra_safe_faceted_shape
    raw=trimesh.creation.cylinder(radius=25.,height=100.,sections=30)
    p=tmp_path/"source.stl";raw.export(p)
    cfg=PipelineConfig(input_unit="mm")
    mesh=load_and_preprocess(p,cfg)
    shape,e=build_ultra_safe_faceted_shape(mesh,max_tris=len(mesh.faces),
                max_source_tris=len(mesh.faces),max_exact_solid_tris=len(mesh.faces),
                preserve_small_source_triangles=True)
    assert e["exact_faceted_reference_solid"]
    out=tmp_path/"old.step";export_step(shape,out,use_xde=False)
    old=audit_delivery(out,mesh,.05)
    assert old["quality_grade"]=="C" and old["num_faces"]==len(mesh.faces)
    assert compact_verified_planar_reference(out,mesh,cfg,{**old,"quality_grade":"B"},[])["quality_grade"]=="B"
    q=compact_verified_planar_reference(out,mesh,cfg,old,[])
    assert q["quality_grade"]=="C" and q["num_faces"]==32
    assert q["source_reference_compacted_from_faces"]==len(mesh.faces)
    assert q["free_edges"]==q["invalid_faces"]==0
    check=audit_delivery(out,mesh,.05)
    assert check["num_faces"]==32 and check["is_solid"]


def test_compaction_declines_when_group_lower_bound_cannot_improve(tmp_path,monkeypatch):
    from mesh2step.reconstructors import source_planar_reference as mod
    raw=trimesh.creation.icosphere(subdivisions=2,radius=10.)
    p=tmp_path/"curved.stl";raw.export(p)
    mesh=load_and_preprocess(p,PipelineConfig(input_unit="mm"))
    calls=[]
    def fail(*a,**k):
        calls.append(True)
        raise AssertionError("must not allocate native patches")
    monkeypatch.setattr(mod,"build_indexed_planar_patches",fail)
    assert mod.build_planar_source_reference(mesh) is None
    assert not calls
