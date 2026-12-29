from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from mesh2step.core.types import FaceRegion,PrimitiveFit,PrimitiveType,PipelineConfig
from mesh2step.geometry.source_resolution import (cylinder_candidate_witness,
    cylinder_source_resolution,source_cylinder_candidate_rejections)
from mesh2step.reconstructors.analytic_faces import _build_cylinder_source_charts

def _coarse(noise=0.,sections=12):
    a=np.arange(sections)*2*np.pi/sections
    r=25.+noise*np.sin(a*3)
    xy=np.c_[r*np.cos(a),r*np.sin(a)]
    v=np.vstack([np.c_[xy,np.zeros(sections)],np.c_[xy,np.ones(sections)*100.]])
    t=np.array([[i,(i+1)%sections,sections+(i+1)%sections] for i in range(sections)]+[[i,sections+(i+1)%sections,sections+i] for i in range(sections)])
    m=SimpleNamespace(vertices=v,faces=t)
    reg=FaceRegion(0,np.arange(len(t)),1.,np.array([0,0,1.]))
    fit=PrimitiveFit(0,PrimitiveType.CYLINDER,dict(origin=np.zeros(3),axis=np.array([0,0,1.]),radius=25.,outward=True),noise,noise,1.)
    return m,reg,fit

def test_near_circle_candidate_rejected_but_not_design_claim():
    m,r,f=_coarse(.03)
    ev=cylinder_candidate_witness(m,r,f,.05)
    assert ev["vertex_residual_mm"]>.02
    assert ev["same_axis_minimax_lower_bound_mm"]>.4
    assert ev["type"]=="cylindrical_candidate_incompatible"
    assert not ev["design_intent_verified"]
    assert cylinder_source_resolution(m,r,f,.05) is None
    assert source_cylinder_candidate_rejections(m,[r],{0:f},.05)==[ev]

def test_dense_round_witness_not_rejected():
    m,r,f=_coarse(sections=144)
    assert cylinder_candidate_witness(m,r,f,.05) is None
    assert source_cylinder_candidate_rejections(m,[r],{0:f},.05)==[]

def test_chart_preflight_stops_before_topology_for_impossible_support():
    m,r,f=_coarse()
    with patch("scipy.sparse.coo_matrix",side_effect=AssertionError("should not build impossible UV chart")):
        assert _build_cylinder_source_charts(r,f,m,PipelineConfig()) is None
