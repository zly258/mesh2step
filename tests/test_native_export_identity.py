import numpy as np
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Compound
from OCP.gp import gp_Circ,gp_Ax2,gp_Pnt,gp_Dir,gp_Trsf,gp_Vec
from OCP.TopLoc import TopLoc_Location
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeWire
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder,BRepPrimAPI_MakeBox
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE,TopAbs_FACE
from OCP.BRepAdaptor import BRepAdaptor_Curve,BRepAdaptor_Surface
from mesh2step.core.occ_compat import as_face,as_edge
from mesh2step.export.step_exporter import export_step,_native_identity_groups
from mesh2step.export.step_audit import read_step_shape

def compound(*shapes):
    b=BRep_Builder();c=TopoDS_Compound();b.MakeCompound(c)
    for s in shapes:b.Add(c,s)
    return c

def circle_face(x,r):
    edge=BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(x,0.,0.),gp_Dir(0.,0.,1.)),r)).Edge()
    return BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(edge).Wire()).Face()

def radii(path):
    s=read_step_shape(path);e=TopExp_Explorer(s,TopAbs_EDGE);out=[]
    while e.More():
        a=BRepAdaptor_Curve(as_edge(e.Current()))
        if str(a.GetType()).endswith("Circle"):out.append(a.Circle().Radius())
        e.Next()
    return sorted(out)

def test_open_compound_export_keeps_distinct_microscopic_caps(tmp_path):
    # At former 0.01-mm matching tolerance these different circles were
    # replaced by a single prototype, leaving cylindrical rims unsewable.
    comp=compound(circle_face(0.,.0625),circle_face(1.,.068))
    for style in ("single_solid","split_bodies"):
        p=tmp_path/(style+".step");export_step(comp,p,export_style=style)
        assert np.allclose(radii(p),[.0625,.068],rtol=0,atol=1e-8)

def test_only_true_tshape_identity_is_native_instance():
    a=BRepPrimAPI_MakeBox(1.,2.,3.).Shape()
    tr=gp_Trsf();tr.SetTranslation(gp_Vec(4.,5.,6.))
    b=a.Moved(TopLoc_Location(tr))
    c=BRepPrimAPI_MakeBox(1.,2.,3.005).Shape()
    groups=_native_identity_groups([a,b,c])
    assert [[i for i,_ in vals] for _,vals in groups]==[[0,1],[2]]
    t=groups[0][1][1][1]
    assert np.allclose(t.TranslationPart().Coord(),(4.,5.,6.))

def test_closed_compound_export_keeps_near_identical_but_distinct_bores(tmp_path):
    c=compound(BRepPrimAPI_MakeCylinder(.0625,.3).Shape(),BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(1.,0.,0.),gp_Dir(0.,0.,1.)),.068,.3).Shape())
    p=tmp_path/"closed.step";export_step(c,p)
    s=read_step_shape(p);e=TopExp_Explorer(s,TopAbs_FACE);out=[]
    while e.More():
        a=BRepAdaptor_Surface(as_face(e.Current()))
        if str(a.GetType()).endswith("Cylinder"):out.append(a.Cylinder().Radius())
        e.Next()
    assert np.allclose(sorted(out),[.0625,.068],rtol=0,atol=1e-8)
