"""Optional source-verified reduction never mutates the analytic defaults."""
import numpy as np
import pytest
import trimesh
from types import SimpleNamespace
from mesh2step.core.types import PipelineConfig
from mesh2step.reconstructors.reduced_reference import verified_reduced_mesh

def test_reduction_requires_closed_source_and_preserves_actual_geometry():
    pytest.importorskip("vtkmodules.vtkFiltersCore")
    sphere=trimesh.creation.icosphere(subdivisions=3,radius=2.)
    v=np.asarray(sphere.vertices,dtype=float);f=np.asarray(sphere.faces,dtype=np.int64)
    m=SimpleNamespace(vertices=v,faces=f,preprocess_report={})
    # With strict tolerance and a sufficiently fine reduced budget,
    # accept only source-verified evidence; do not claim original facets.
    out=verified_reduced_mesh(m,.05,target_faces=1000)
    assert out is not None
    red,evidence=out
    assert red.is_watertight and evidence["reduced_triangles"]<=1000
    assert evidence["source_triangles"]==len(f) and evidence["reference_only"]
    assert evidence["mesh_to_reduced"]["witness_count"]>len(f)
    assert evidence["mesh_to_reduced"]["max_mm"]<=.04
    assert evidence["reduced_to_mesh"]["max_mm"]<=.04
    inward=SimpleNamespace(vertices=v,faces=f[:,::-1],preprocess_report={})
    assert verified_reduced_mesh(inward,.05,target_faces=1000) is None
    opened=SimpleNamespace(vertices=v,faces=f[:-1],preprocess_report={})
    assert verified_reduced_mesh(opened,.05,target_faces=1000) is None
    assert PipelineConfig().enable_verified_reduced_reference is False


def test_optional_native_locator_matches_core_exact_triangle_distances(monkeypatch):
    pytest.importorskip("vtkmodules.vtkCommonDataModel")
    from mesh2step.export import step_audit
    m=trimesh.creation.icosphere(subdivisions=5,radius=5.)
    p=step_audit._sample_surface(m.vertices,m.faces,count=96)+[.02,.01,-.03]
    native=step_audit._optional_native_surface_distances(p,m.vertices,m.faces)
    assert native is not None
    monkeypatch.setattr(step_audit,"_optional_native_surface_distances",lambda *_:None)
    core=step_audit._surface_distances(p,m.vertices,m.faces)
    np.testing.assert_allclose(native,core,rtol=1e-8,atol=1e-9)


def test_failed_deferred_solid_validation_repackages_native_shell(tmp_path, monkeypatch):
    """A failed final native audit must never return the unchecked trial."""
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.reconstructors import brep_builder
    from mesh2step.export import step_audit
    p=tmp_path/"closed.stl"
    trimesh.creation.box(extents=[4,5,6]).export(p)
    mesh=load_and_preprocess(p,PipelineConfig())
    original_pack=brep_builder._pack_connected_reference_patches
    original_audit=step_audit.audit_shape
    calls=[]
    def traced_pack(faces, *, validate_native=True):
        calls.append(validate_native)
        return original_pack(faces,validate_native=validate_native)
    def reject_trial(shape):
        audit=original_audit(shape)
        assert audit["is_solid"] and audit["free_edges"]==0
        return {**audit,"is_solid":False}
    monkeypatch.setattr(brep_builder,"_pack_connected_reference_patches",traced_pack)
    monkeypatch.setattr(step_audit,"audit_shape",reject_trial)
    shape,info=brep_builder.build_ultra_safe_faceted_shape(mesh,max_tris=len(mesh.faces))
    assert calls==[False,True]
    assert not info["exact_faceted_reference_solid"]
    final=original_audit(shape)
    assert final["brep_valid"] and final["num_faces"]==len(mesh.faces)
    assert not final["is_solid"] and final["num_shells"]==1 and final["free_edges"]==0
