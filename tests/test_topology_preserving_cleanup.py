import numpy as np
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast,_topology_preserving_area_mask


def test_real_positive_sliver_keeps_closed_source():
    v=np.array([[0.,0.,0.],[1e-5,0.,0.],[0.,1e-5,0.],[0.,0.,10.]])
    f=np.array([[0,2,1],[0,1,3],[0,3,2],[1,2,3]])
    md=_build_meshdata_from_vf_fast(v,f,PipelineConfig(),weld=True)
    assert md is not None and md.is_watertight
    assert len(md.faces)==4 and 0<md.face_areas.min()<1e-10
    assert np.allclose(np.linalg.norm(md.face_normals,axis=1),1)
    # Actual zero-area repeated-vertex triangle is still excluded.
    extra=np.vstack([f,[0,0,1]])
    assert np.array_equal(_topology_preserving_area_mask(extra,np.r_[md.face_areas,0.]),[True,True,True,True,False])


def test_open_sliver_keeps_standard_cleanup():
    f=np.array([[0,1,2],[0,2,3]])
    assert np.array_equal(_topology_preserving_area_mask(f,[1.,5e-11]),[True,False])
