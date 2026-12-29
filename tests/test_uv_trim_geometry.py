import numpy as np
from mesh2step.reconstructors.analytic_faces import _source_uv_trim_vertices

def _pt_seg_dist(p,a,b):
    v=b-a;den=np.sum(v*v,axis=1)
    t=np.clip(np.sum((p-a)*v,axis=1)/np.maximum(den,1e-30),0,1)
    return np.min(np.linalg.norm(p-a-t[:,None]*v,axis=1))

def test_shallow_turns_do_not_turn_curved_intersection_into_chord():
    # The sampled parabolic rim has small individual turns but a
    # physically meaningful 0.06 mm sag. At a 2.75mm cylinder radius
    # it must not be replaced by a straight UV chord.
    u=np.linspace(-.25,.25,500)
    lower=np.c_[u,.06*(1-(u/.25)**2)]
    uv=np.vstack([lower, [u[-1],.5],[u[0],.5]])
    radius=2.75
    closed=_source_uv_trim_vertices(uv,radius)
    assert len(closed)>10
    assert np.array_equal(closed[0],closed[-1])
    scale=np.array([radius,1.]);q=closed*scale
    assert max(_pt_seg_dist(p,q[:-1],q[1:]) for p in uv*scale)<=1.000001e-5
    # A genuinely rectangular contour still collapses to four exact
    # edges (including closure), without inventing geometry.
    rectangle=np.vstack([np.c_[u,np.zeros_like(u)],[[u[-1],.5],[u[0],.5]]])
    assert len(_source_uv_trim_vertices(rectangle,radius))==5

def test_intersecting_pump_cylinders_keep_native_closed_body(tmp_path):
    """Regression from the pump-skid engineering benchmark's actual body."""
    import importlib.util
    from pathlib import Path
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StlAPI import StlAPI_Writer
    from mesh2step.pipeline import convert_mesh_to_step
    from mesh2step.core.types import PipelineConfig
    from mesh2step.export.step_audit import audit_step
    script=Path(__file__).resolve().parents[1]/'docs/showcase/complex/make_complex.py'
    spec=importlib.util.spec_from_file_location('benchmark_pump_geometry',script)
    part=importlib.util.module_from_spec(spec);spec.loader.exec_module(part)
    z=68
    shape=part.fuse(part.cyl(50,69,5.5,0,z,(1,0,0)),
                    part.box(5.5,-50,z-25,30,100,50),part.cyl(26,42,45,0,z))
    shape=part.cut(shape,part.cyl(12,71,4.5,0,z,(1,0,0)),part.cyl(15,43,45,0,z))
    BRepMesh_IncrementalMesh(shape,.12,False,.16,True).Perform()
    p=tmp_path/'pump_body.stl';w=StlAPI_Writer()
    if hasattr(w,'SetASCIIMode'):w.SetASCIIMode(False)
    else:w.ASCIIMode=False
    assert w.Write(shape,str(p))
    out=tmp_path/'pump_body.step';rep=convert_mesh_to_step(p,out,PipelineConfig(input_unit='mm',fill_holes=False))
    a=audit_step(out)
    assert a['brep_valid'] and a['is_solid'] and a['num_solids']==1
    assert a['free_edges']==0 and a['invalid_faces']==0
    # A closed, truly analytic result is desirable even if the coarse
    # original STL chord deviation keeps the strict delivery grade C.
    assert a['surface_types'].get('GeomAbs_Cylinder',0)>=4
    assert a['num_faces']<30
