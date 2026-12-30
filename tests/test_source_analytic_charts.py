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


def test_native_conical_frustum_source_charts_close_after_readback(tmp_path):
    import numpy as np,trimesh
    from mesh2step.core.types import PipelineConfig,PrimitiveType
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.geometry.segmentation import segment_mesh
    from mesh2step.geometry.fitting import fit_region_primitive
    from mesh2step.geometry.region_refinement import refine_automatic_regions
    from mesh2step.reconstructors.source_analytic_charts import build_analytic_charts
    from mesh2step.export.step_exporter import export_step
    from mesh2step.export.step_audit import audit_delivery
    n=160;u=np.linspace(0,2*np.pi,n,endpoint=False)
    v=np.vstack([np.c_[np.cos(u),np.sin(u),np.zeros(n)],
                 np.c_[2*np.cos(u),2*np.sin(u),np.full(n,4.)],
                 [[0,0,0],[0,0,4]]])
    f=[]
    for i in range(n):
        j=(i+1)%n
        f.extend([(i,j,j+n),(i,j+n,i+n),(2*n,j,i),(2*n+1,i+n,j+n)])
    m=trimesh.Trimesh(vertices=v,faces=f,process=False);assert m.is_volume
    src=tmp_path/'frustum.stl';m.export(src)
    cfg=PipelineConfig(input_unit='mm',rms_threshold_mm=.05)
    md=load_and_preprocess(src,cfg);rs,*_=segment_mesh(md,cfg)
    fs={r.region_id:fit_region_primitive(md,r,cfg) for r in rs}
    rs,fs,*_=refine_automatic_regions(md,rs,fs,cfg)
    assert any(x.ptype==PrimitiveType.CONE for x in fs.values())
    result=build_analytic_charts(md,rs,fs,tol=.035,compact=False,return_evidence=True)
    assert result is not None
    shape,ev=result;out=tmp_path/'frustum.step';export_step(shape,out)
    q=audit_delivery(out,md,.05)
    assert q['quality_grade']=='A' and q['num_solids']==1 and not q['free_edges']
    assert q['surface_types'].get('GeomAbs_Cone',0)>0
    assert ev['source_analytic_only'] and ev['faceted_source_triangles']==0


def test_cone_normal_support_proof_rejects_real_coarse_chord():
    from mesh2step.reconstructors.source_analytic_charts import _cone_support_bound
    import numpy as np
    o=np.zeros(3);axis=np.array([0.,0.,1.])
    alpha=np.pi/4
    # Cone radius is one at z=0. A narrow chord is source-supported;
    # a half-circle chord crosses far inside the actual cone.
    def tri(theta):
        return np.array([[[1.,0.,0.],[np.cos(theta),np.sin(theta),0.],[2.*np.cos(theta),2.*np.sin(theta),1.]]])
    assert _cone_support_bound(tri(.05),o,axis,1.,alpha,.028)
    assert not _cone_support_bound(tri(1.9),o,axis,1.,alpha,.028)


def test_unique_source_cone_apex_rebuilds_native_without_residual(tmp_path):
    import numpy as np,trimesh
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.core.types import PipelineConfig,PrimitiveType
    from mesh2step.geometry.segmentation import segment_mesh
    from mesh2step.geometry.fitting import fit_region_primitive
    from mesh2step.geometry.region_refinement import refine_automatic_regions
    from mesh2step.reconstructors.source_analytic_charts import build_analytic_charts
    from mesh2step.export.step_exporter import export_step
    from mesh2step.export.step_audit import audit_delivery
    n=160;u=np.linspace(0,2*np.pi,n,endpoint=False)
    v=np.vstack([np.c_[np.cos(u),np.sin(u),np.ones(n)],np.c_[2*np.cos(u),2*np.sin(u),np.full(n,2.)],[[0,0,0],[0,0,2.]]])
    f=[]
    for i in range(n):
        j=(i+1)%n
        f.extend([(2*n,j,i),(i,j,j+n),(i,j+n,i+n),(2*n+1,i+n,j+n)])
    m=trimesh.Trimesh(vertices=v,faces=f,process=False);assert m.is_volume
    src=tmp_path/'actual_tip.stl';m.export(src)
    cfg=PipelineConfig(input_unit='mm')
    md=load_and_preprocess(src,cfg);rs,*_=segment_mesh(md,cfg)
    fs={r.region_id:fit_region_primitive(md,r,cfg) for r in rs}
    rs,fs,*_=refine_automatic_regions(md,rs,fs,cfg)
    assert any(f.ptype==PrimitiveType.CONE for f in fs.values())
    # The actual singular source vertex is retained by a valid degenerate
    # pcurve. All source triangles must be covered without residual facets.
    result=build_analytic_charts(md,rs,fs,.035,compact=False,return_evidence=True,allow_reference_residual=True)
    assert result is not None
    shape,ev=result;out=tmp_path/'actual_tip.step';export_step(shape,out)
    a=audit_delivery(out,md,.05)
    assert a['is_solid'] and a['num_solids']==1 and a['free_edges']==0
    assert ev['reference_grade'] is None and ev['source_native_only']
    assert ev['source_triangle_coverage']==len(md.faces)
    assert ev['faceted_source_triangles']==0
    assert a['quality_grade'] in ('A','B') and a['invalid_faces']==0
    assert a['degenerate_edges']>0


def test_folded_source_apex_sliver_is_not_silently_promoted():
    """A measured backwards fan segment must remain a C source residual."""
    import numpy as np,trimesh
    from types import SimpleNamespace
    from mesh2step.reconstructors.source_analytic_charts import _native_source_cone_tip,_native_source_cone_tip_partial
    theta=np.arange(64)*2*np.pi/64
    theta=np.insert(theta,17,theta[16]-1.e-4)
    verts=np.vstack([[0.,0.,0.],np.c_[2*np.cos(theta),2*np.sin(theta),np.full(len(theta),2.)]])
    tris=np.array([[0,1+i,1+(i+1)%len(theta)] for i in range(len(theta))])
    mesh=trimesh.Trimesh(vertices=verts,faces=tris,process=False)
    m=SimpleNamespace(vertices=verts,faces=tris,face_normals=mesh.face_normals,
                      face_areas=mesh.area_faces,face_adjacency=mesh.face_adjacency)
    fit={"axis":[0,0,1.],"origin":[0,0,1.],"ref_radius":1.,"half_angle":np.pi/4}
    ix=np.arange(len(tris))
    assert _native_source_cone_tip(m,ix,fit,.035) is None
    recovered=_native_source_cone_tip_partial(m,ix,fit,.035)
    assert recovered is not None
    covered=np.concatenate([sub for sub,_ in recovered])
    assert len(set(covered))==len(covered)
    assert np.array_equal(np.setdiff1d(ix,covered),np.array([16]))


def test_dominant_facing_partition_preserves_connected_measured_triangles(tmp_path):
    import numpy as np,trimesh
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.core.types import PipelineConfig
    from mesh2step.reconstructors.source_analytic_charts import _dominant_source_normal_parts,_connected_indices
    mesh=trimesh.creation.box(extents=[10.,20.,30.]).subdivide().subdivide()
    p=tmp_path/'connected_box.stl';mesh.export(p)
    m=load_and_preprocess(p,PipelineConfig(input_unit='mm'))
    ix=np.arange(len(m.faces))
    groups=_dominant_source_normal_parts(m,ix)
    assert groups is not None and len(groups)==6
    assert np.array_equal(np.sort(np.concatenate(groups)),ix)
    assert all(len(_connected_indices(m,g))==1 for g in groups)
