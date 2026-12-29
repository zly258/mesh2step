import numpy as np
import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Trsf,gp_Vec,gp_Ax1,gp_Pnt,gp_Dir
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound
from mesh2step.export.step_audit import audit_shape,audit_independent_rigid_instances

def _comp(parts):
    b=BRep_Builder();c=TopoDS_Compound();b.MakeCompound(c)
    for p in parts:b.Add(c,p)
    return c

def _moved(p,x,ang=0):
    t=gp_Trsf();t.SetRotation(gp_Ax1(gp_Pnt(0,0,0),gp_Dir(0,0,1)),ang)
    t.SetTranslationPart(gp_Vec(x,0,0));return p.Moved(TopLoc_Location(t))

def test_native_rigid_instances_identical_to_full_audit():
    p=BRepPrimAPI_MakeBox(2,3,4).Shape()
    q=BRepPrimAPI_MakeBox(4,5,6).Shape()
    c=_comp([p,_moved(p,10,.3),_moved(p,20,.75),_moved(q,30)])
    ref=audit_shape(c);actual=audit_independent_rigid_instances(c)
    assert actual is not None and actual.pop("native_topology_instances")["unique_native_prototypes"]==2
    assert actual.keys()==ref.keys()
    for k,v in ref.items():
        if k=="bbox_mm":np.testing.assert_allclose(actual[k],v,atol=1e-9)
        elif isinstance(v,float):assert actual[k]==pytest.approx(v,abs=1e-9)
        else:assert actual[k]==v

def test_native_audit_does_not_double_count_same_location():
    p=BRepPrimAPI_MakeBox(1,2,3).Shape()
    assert audit_independent_rigid_instances(_comp([p,p,_moved(p,10)])) is None
    q=BRepPrimAPI_MakeBox(2,3,4).Shape()
    assert audit_independent_rigid_instances(_comp([p,q])) is None
