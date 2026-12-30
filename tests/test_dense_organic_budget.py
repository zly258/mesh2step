from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from mesh2step.core.types import PipelineConfig
from mesh2step.reconstructors import organic_surface as organic

def test_actual_disconnected_patch_count_uses_bounded_source_route():
    n=6000
    base=np.c_[np.arange(n,dtype=float),np.zeros(n),np.zeros(n)]
    v=np.vstack([base,base+[.2,0,0],base+[0,.2,0]])
    t=np.c_[np.arange(n),np.arange(n)+n,np.arange(n)+2*n]
    mesh=SimpleNamespace(vertices=v,faces=t,bbox_diag=6000.)
    region=SimpleNamespace(face_indices=np.arange(n))
    labels=np.arange(n,dtype=np.int32)%120
    sentinel=object()
    with patch.object(organic,"_partition_organic_region",return_value=(labels,[])),          patch.object(organic,"build_dense_source_region_reference",return_value=([sentinel],{"exact_faceted_triangles":15})) as bounded,          patch.object(organic,"_trace_patch_boundary_loops",side_effect=AssertionError("unbounded chart construction")):
        r=organic.try_build_organic_bspline_faces(region,mesh,v,PipelineConfig())
        assert r==[sentinel] and r.faceted_triangles==15
        bounded.assert_called_once()
    # A declined bounded route must not fall through to hundreds of guesses.
    with patch.object(organic,"_partition_organic_region",return_value=(labels,[])),          patch.object(organic,"build_dense_source_region_reference",return_value=None),          patch.object(organic,"_trace_patch_boundary_loops",side_effect=AssertionError("unbounded fallback")):
        assert organic.try_build_organic_bspline_faces(region,mesh,v,PipelineConfig()) is None

def test_small_model_does_not_repeat_source_chart_fallback_after_decline():
    n=5100
    base=np.c_[np.arange(n,dtype=float)*.001,np.zeros(n),np.zeros(n)]
    v=np.vstack([base,base+[.0002,0,0],base+[0,.0002,0]])
    t=np.c_[np.arange(n),np.arange(n)+n,np.arange(n)+2*n]
    mesh=SimpleNamespace(vertices=v,faces=t,bbox_diag=6.)
    region=SimpleNamespace(face_indices=np.arange(n))
    labels=np.arange(n,dtype=np.int32)%120
    with patch.object(organic,"_partition_organic_region",return_value=(labels,[])),          patch.object(organic,"build_dense_source_region_reference",side_effect=AssertionError("repeat bounded route")):
        assert organic.try_build_organic_bspline_faces(region,mesh,v,PipelineConfig()) is None

def test_failed_dense_source_chart_not_retried_in_same_reconstruction():
    n=5100
    mesh=SimpleNamespace(vertices=np.zeros((3,3)),faces=np.zeros((n,3),dtype=int))
    region=SimpleNamespace(face_indices=np.arange(n))
    cache=set()
    cfg=PipelineConfig()
    with patch.object(organic,"_build_source_chart_patches",return_value=None) as solve:
        assert organic.build_dense_source_region_reference(mesh,region,cfg,failure_cache=cache) is None
        # Different ordering still denotes the same exact source triangle set.
        other=SimpleNamespace(face_indices=np.arange(n)[::-1])
        assert organic.build_dense_source_region_reference(mesh,other,cfg,failure_cache=cache) is None
        solve.assert_called_once()
        assert organic.build_dense_source_region_reference(mesh,other,cfg,failure_cache=set()) is None
        assert solve.call_count==2
