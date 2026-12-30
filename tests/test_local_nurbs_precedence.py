import numpy as np
from types import SimpleNamespace
from mesh2step.core.types import PipelineConfig
from mesh2step.reconstructors.organic_surface import try_build_local_nurbs_reference
from mesh2step.export.step_audit import audit_shape
from mesh2step.geometry.brep_sampling import sampled_patch_matches_source

def test_local_nurbs_uses_true_b_spline_and_preserves_measured_trim():
    n=13
    x,y=np.meshgrid(np.linspace(-3,3,n),np.linspace(-3,3,n),indexing="ij")
    v=np.c_[x.ravel()+1300,y.ravel()+800,(.02*x*x+.01*y*y).ravel()]
    tris=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j;tris.extend([[a,a+n,a+n+1],[a,a+n+1,a+1]])
    f=np.asarray(tris)
    mesh=SimpleNamespace(vertices=v,faces=f)
    reg=SimpleNamespace(face_indices=np.arange(len(f)))
    result=try_build_local_nurbs_reference(mesh,reg,PipelineConfig(rms_threshold_mm=.03))
    assert result is not None
    faces,info=result
    assert info["exact_faceted_triangles"]==0 and info["source_triangle_coverage"]==len(f)
    assert audit_shape(faces[0])["surface_types"]=={"GeomAbs_BSplineSurface":1}
    assert sampled_patch_matches_source(faces,v,f,.03)
