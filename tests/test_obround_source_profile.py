import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE
from OCP.GeomAbs import GeomAbs_Circle,GeomAbs_Line
from mesh2step.core.occ_compat import as_edge
from mesh2step.reconstructors.analytic_faces import _source_obround_wire

def test_source_obround_keeps_two_lines_and_two_arcs():
    r=.07;h=.125
    a=np.linspace(-np.pi/2,np.pi/2,81)
    q=np.vstack([np.c_[h+r*np.cos(a),r*np.sin(a)],np.c_[-h-r*np.cos(a),-r*np.sin(a)]])
    w=_source_obround_wire(q,np.zeros(3),np.array([1.,0.,0.]),np.array([0.,1.,0.]))
    assert w is not None
    ex=TopExp_Explorer(w,TopAbs_EDGE);kinds=[]
    while ex.More():kinds.append(BRepAdaptor_Curve(as_edge(ex.Current())).GetType());ex.Next()
    assert kinds.count(GeomAbs_Circle)==2 and kinds.count(GeomAbs_Line)==2
    q[20,1]+=.005
    assert _source_obround_wire(q,np.zeros(3),np.array([1.,0.,0.]),np.array([0.,1.,0.])) is None
