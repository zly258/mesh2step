"""Native source chart proof, including inward bore orientation."""
import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.geometry.segmentation import segment_mesh
from mesh2step.geometry.fitting import fit_region_primitive
from mesh2step.geometry.region_refinement import refine_automatic_regions
from mesh2step.reconstructors.source_analytic_charts import build_analytic_charts, _cylinder_source_bound
from mesh2step.export.step_exporter import export_step
from mesh2step.export.step_audit import audit_delivery

def test_source_cylinder_bound_interior_chord_not_just_vertices():
    uv=np.array([[[0.,0.],[1.,0.],[0.,1.]]])
    xyz=np.stack((np.cos(uv[...,0]),np.sin(uv[...,0]),uv[...,1]),axis=2)
    basis=np.eye(3)
    assert not _cylinder_source_bound(uv,xyz,np.zeros(3),basis[2],basis[0],basis[1],1.,.05)
    assert _cylinder_source_bound(uv,xyz,np.zeros(3),basis[2],basis[0],basis[1],1.,.2)

def test_closed_annulus_shared_native_surfaces(tmp_path):
    stl=tmp_path/'annulus.stl'
    trimesh.creation.annulus(r_min=1.,r_max=2.,height=3.,sections=128).export(stl)
    cfg=PipelineConfig(input_unit='mm',rms_threshold_mm=.05)
    m=load_and_preprocess(stl,cfg)
    rs,*_=segment_mesh(m,cfg)
    fits={r.region_id:fit_region_primitive(m,r,cfg) for r in rs}
    rs,fits,*_=refine_automatic_regions(m,rs,fits,cfg)
    result=build_analytic_charts(m,rs,fits,.035,compact=True,return_evidence=True)
    if result is None:
        result=build_analytic_charts(m,rs,fits,.035,compact=False,return_evidence=True)
    assert result is not None
    shape,proof=result
    assert proof['source_triangle_coverage']==len(m.faces)
    out=tmp_path/'annulus.step';export_step(shape,out)
    q=audit_delivery(out,m,.05)
    assert q['quality_grade'] in ('A','B')
    assert q['num_solids']==1 and q['free_edges']==0 and q['invalid_faces']==0
    assert abs(q['volume_mm3']-9*np.pi)/(9*np.pi)<.01
