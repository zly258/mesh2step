import numpy as np
from types import SimpleNamespace
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakePolygon,BRepBuilderAPI_Sewing
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.gp import gp_Pnt
from mesh2step.core.occ_compat import as_face
from mesh2step.core.types import PipelineConfig
from mesh2step.export.step_audit import audit_shape
from mesh2step.reconstructors.radial_shared_boundary import replace_matched_plane_wires,_planar_source_no_overlap,matched_end_planes


def test_reuse_complete_radial_source_loop_and_keep_unrelated_wires():
    n=64;a=np.arange(n)*2*np.pi/n
    vertices=np.vstack([np.c_[2*np.cos(a),2*np.sin(a),np.zeros(n)], [0,0,0]])
    tri=np.array([[n,i,(i+1)%n] for i in range(n)])
    area=np.linalg.norm(np.cross(vertices[tri[:,1]]-vertices[tri[:,0]],
                                 vertices[tri[:,2]]-vertices[tri[:,0]]),axis=1).sum()/2
    mesh=SimpleNamespace(vertices=vertices,faces=tri)
    reg=SimpleNamespace(region_id=1,boundary_loops=[np.arange(n)],face_indices=np.arange(n),area=area)
    other=SimpleNamespace(region_id=2,boundary_loops=[np.arange(n)])
    axis=np.array([0.,0.,1.]);origin=np.zeros(3);key=frozenset(range(n))
    match=matched_end_planes(mesh,other,{key:[(1,origin,axis)]},.05)
    assert len(match)==1
    assert not matched_end_planes(mesh,other,{key:[(1,origin,axis),(3,origin,axis)]},.05)
    poly=BRepBuilderAPI_MakePolygon()
    for p in vertices[:n]:poly.Add(gp_Pnt(*map(float,p)))
    poly.Close();cap=BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    exp=TopExp_Explorer(BRepPrimAPI_MakeCylinder(2,3).Shape(),TopAbs_FACE)
    while exp.More():
        side=as_face(exp.Current())
        if BRepAdaptor_Surface(side).GetType()==GeomAbs_Cylinder:break
        exp.Next()
    new=replace_matched_plane_wires(mesh,{1:reg},{1:[cap],2:[side]},{2:match},set(),PipelineConfig())
    assert 1 in new
    sew=BRepBuilderAPI_Sewing(.001);sew.Add(side);sew.Add(new[1][0]);sew.Perform()
    r=audit_shape(sew.SewedShape());assert r["num_faces"]==2 and r["free_edges"]==1,r
    overlap=SimpleNamespace(vertices=vertices,faces=np.vstack([tri,tri[:1]]))
    rr=SimpleNamespace(face_indices=np.arange(len(overlap.faces)))
    assert not _planar_source_no_overlap(overlap,rr,origin,axis)
