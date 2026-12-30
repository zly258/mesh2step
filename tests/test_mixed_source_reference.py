"""Measured connected source fragments; no guessed material or assembly hierarchy."""
import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.reconstructors.mixed_source_reference import (
    build_mixed_stl_reference,_source_component_parts,
)


def _source(tmp_path, inward=False):
    cube=trimesh.creation.box(extents=(10.,12.,14.))
    sheet=trimesh.Trimesh(vertices=[[30,0,0],[40,0,0],[40,10,0],[30,10,0]],
                        faces=[[0,1,2],[0,3,2]],process=False)
    pieces=[cube,sheet]
    if inward:
        inner=trimesh.creation.box(extents=(2.,2.,2.))
        inner.invert()
        pieces.append(inner)
    path=tmp_path/"source.stl"
    trimesh.util.concatenate(pieces).export(path)
    cfg=PipelineConfig(input_unit="mm")
    return path,load_and_preprocess(path,cfg),cfg


def test_source_mixed_grouping_actual_step_readback(tmp_path):
    path,mesh,cfg=_source(tmp_path)
    out=tmp_path/"actual.step"
    a=build_mixed_stl_reference(path,mesh,cfg,out,min_triangles=1,debug=True)
    assert a is not None
    assert out.stat().st_size>0
    assert a["quality_grade"]=="C" and a["num_solids"]==1
    assert a["free_edges"]==4 and a["invalid_faces"]==0
    rows=a["mixed_source_reference"]
    assert rows["source_components"]==rows["verified_components"]==2
    assert rows["source_triangle_coverage"]==len(mesh.faces)==14
    assert not rows["original_hierarchy_claimed"] and not rows["source_model_repaired"]
    assert rows["exact_source_reference_triangles"]==14
    open_row=next(x for x in rows["components"] if x["source_orientation_class"]=="open")
    assert open_row["source_boundary_edges"]==4==open_row["free_edges"]
    assert open_row["num_solids"]==0
    assert open_row["source_open_winding_reoriented_triangles"]>0
    assert max(a["deviation"][s]["max_mm"] for s in ("mesh_to_step","step_to_mesh"))<1.e-5


def test_mixed_source_never_promotes_negative_cavity(tmp_path):
    path,mesh,cfg=_source(tmp_path,inward=True)
    out=tmp_path/"unchanged.step"
    out.write_text("original")
    assert _source_component_parts(path,mesh,cfg,min_triangles=1) is None
    assert build_mixed_stl_reference(path,mesh,cfg,out,min_triangles=1) is None
    assert out.read_text()=="original"


def test_mixed_source_never_accepts_incomplete_source(tmp_path):
    path,mesh,cfg=_source(tmp_path)
    from dataclasses import replace
    mesh.faces=mesh.faces[:-1]
    assert _source_component_parts(path,mesh,cfg,min_triangles=1) is None
    assert _source_component_parts(path,mesh,replace(cfg,fill_holes=True),min_triangles=1) is None


def test_mixed_source_declines_zero_thickness_duplicate_closed_facet(tmp_path):
    import pytest
    p,mesh,cfg=_source(tmp_path)
    raw=trimesh.load(p,force="mesh",process=False)
    duplicate=trimesh.Trimesh(vertices=[[60,0,0],[61,0,0],[60,1,0]],
                              faces=[[0,1,2],[2,1,0]],process=False)
    path=tmp_path/"zero_thickness.stl"
    trimesh.util.concatenate([raw,duplicate]).export(path)
    m=load_and_preprocess(path,cfg)
    # Duplicate zero-thickness source geometry must not enter native solid
    # construction, even if its raw signed residual is slightly positive.
    assert _source_component_parts(path,m,cfg,min_triangles=1) is None
