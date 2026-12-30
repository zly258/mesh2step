import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.geometry.revolution_profile import _region
from mesh2step.reconstructors.radial_nurbs import build_source_radial_nurbs
from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
from mesh2step.export.step_audit import audit_shape


def test_source_nurbs_band_keeps_measured_coarse_profile(tmp_path):
    # Full ruled polygon band, no cap. Circle would exceed .05 mm
    # sagitta; source-following C1/C2 NURBS is a separate fallback.
    n=28;theta=np.arange(n)*2*np.pi/n
    radial=12.+.04*np.sin(3*theta)
    ring=np.c_[radial*np.cos(theta),radial*np.sin(theta)]
    v=np.vstack([np.c_[ring,np.zeros(n)],np.c_[ring+.02,np.full(n,8.)]])
    f=[]
    for i in range(n):
        j=(i+1)%n;f.extend([(i,j,j+n),(i,j+n,i+n)])
    p=tmp_path/"band.stl";trimesh.Trimesh(vertices=v,faces=np.asarray(f),process=False).export(p)
    m=load_and_preprocess(p,PipelineConfig());r=_region(m,np.arange(len(m.faces)))
    result=build_source_radial_nurbs(m,r,PipelineConfig(),max_seconds=20)
    assert result is not None
    face,info=result
    a=audit_shape(face);assert a["brep_valid"] and a["surface_types"]=={"GeomAbs_BSplineSurface":1}
    assert info["source_triangle_coverage"]==len(m.faces)
    assert sampled_patch_matches_source([face],m.vertices,m.faces,.05,256)
