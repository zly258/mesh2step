import numpy as np
from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
from OCP.Geom import Geom_CylindricalSurface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomAbs import GeomAbs_Ellipse
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE
from mesh2step.core.occ_compat import as_edge
from mesh2step.reconstructors.analytic_faces import _cylinder_source_ellipse_wire

def test_source_oblique_cylinder_cut_has_native_ellipse():
    r=2.;axis=np.array([0.,0.,1.]);origin=np.zeros(3)
    geom=Geom_CylindricalSurface(gp_Ax3(gp_Pnt(0,0,0),gp_Dir(*axis),gp_Dir(1,0,0)),r)
    u=np.linspace(.3,2.5,100);top=5.+.8*np.cos(u)
    uv=np.vstack([[u[0],0.],[u[-1],0.],np.c_[u[::-1],top[::-1]]])
    wire,n=_cylinder_source_ellipse_wire(geom,uv,origin,axis,r)
    assert wire is not None and n>0
    face=BRepBuilderAPI_MakeFace(geom,wire,True).Face()
    assert BRepCheck_Analyzer(face).IsValid()
    ex=TopExp_Explorer(face,TopAbs_EDGE);count=0
    while ex.More():
        c=BRepAdaptor_Curve(as_edge(ex.Current()))
        if c.GetType()==GeomAbs_Ellipse:
            count+=1
            for t in np.linspace(c.FirstParameter(),c.LastParameter(),23):
                p=c.Value(float(t));assert abs(p.Z()-(5.+.4*p.X()))<1e-5
        ex.Next()
    assert count>=1
