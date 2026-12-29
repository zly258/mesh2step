"""Regression tests for measured spherical trim arcs and fragment recovery."""
import numpy as np
from OCP.gp import gp_Ax3,gp_Ax2,gp_Pnt,gp_Dir
from OCP.Geom import Geom_SphericalSurface
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE,TopAbs_FACE,TopAbs_WIRE
from OCP.BRepAdaptor import BRepAdaptor_Curve,BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Circle,GeomAbs_Sphere
from OCP.BRepCheck import BRepCheck_Analyzer
from mesh2step.core.occ_compat import as_edge,as_face
from mesh2step.reconstructors.analytic_faces import _spherical_source_arc_wire,_build_spherical_latitude_band
from mesh2step.geometry.brep_sampling import _extract_brep_triangulation,sampled_patch_matches_source
from mesh2step.geometry.region_refinement import _recover_spherical_fragments
from mesh2step.geometry.revolution_profile import _region
from mesh2step.core.types import PipelineConfig,PrimitiveType,PrimitiveFit
from mesh2step.io.mesh_loader import load_and_preprocess
import trimesh


def test_oblique_chart_preserves_true_planar_circle():
    radius=10.; theta=np.arange(144)*2*np.pi/144
    pts=np.c_[np.sqrt(84)*np.cos(theta),np.sqrt(84)*np.sin(theta),np.full(len(theta),4.)]
    x=np.array([0.,0.,-1.]);z=np.array([0.,1.,0.]);y=np.cross(z,x)
    uv=np.c_[np.mod(np.arctan2(pts@y,pts@x),2*np.pi),np.arcsin(pts@z/radius)]
    geom=Geom_SphericalSurface(gp_Ax3(gp_Pnt(0,0,0),gp_Dir(*z),gp_Dir(*x)),radius)
    wire=_spherical_source_arc_wire(geom,uv,np.zeros(3),radius)
    assert wire is not None
    ex=TopExp_Explorer(wire,TopAbs_EDGE);n=0
    while ex.More():
        edge=as_edge(ex.Current());c=BRepAdaptor_Curve(edge)
        assert c.GetType()==GeomAbs_Circle
        for t in np.linspace(c.FirstParameter(),c.LastParameter(),31):
            assert abs(c.Value(float(t)).Z()-4)<1e-5
        n+=1;ex.Next()
    assert 1<n<12


def _band_mesh(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere,BRepPrimAPI_MakeCylinder
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    radius=20.
    shape=BRepPrimAPI_MakeSphere(gp_Pnt(0,0,0),radius,-.42,.42).Shape()
    for axis in [(1,0,0),(0,1,0)]:
        p=np.array(axis,dtype=float)*15.
        tool=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*p),gp_Dir(*axis)),3.,20.).Shape()
        shape=BRepAlgoAPI_Cut(shape,tool).Shape()
    ex=TopExp_Explorer(shape,TopAbs_FACE);face=None
    while ex.More():
        f=as_face(ex.Current())
        if BRepAdaptor_Surface(f).GetType()==GeomAbs_Sphere:face=f;break
        ex.Next()
    assert face is not None
    v,t=_extract_brep_triangulation(face,.004,.07)
    p=tmp_path/"band.stl";trimesh.Trimesh(v,t).export(p)
    cfg=PipelineConfig(input_unit="mm")
    mesh=load_and_preprocess(p,cfg)
    reg=_region(mesh,np.arange(len(mesh.faces)));reg.region_id=0
    fit=PrimitiveFit(0,PrimitiveType.SPHERE,dict(center=np.zeros(3),radius=radius,outward=True),0.,0.,1.)
    return mesh,reg,fit,cfg


def test_spherical_band_holes_survive_native_step(tmp_path):
    from mesh2step.export.step_exporter import export_step
    from mesh2step.export.step_audit import read_step_shape
    mesh,reg,fit,cfg=_band_mesh(tmp_path)
    assert len(reg.boundary_loops)==4
    face=_build_spherical_latitude_band(reg,fit,mesh)
    assert face is not None
    path=tmp_path/"band.step";export_step(face,path)
    shape=read_step_shape(path)
    assert BRepCheck_Analyzer(shape).IsValid()
    assert sampled_patch_matches_source([shape],mesh.vertices,mesh.faces,.025,sample_count=384)
    ex=TopExp_Explorer(shape,TopAbs_FACE);f=as_face(ex.Current());ex.Next();assert not ex.More()
    assert BRepAdaptor_Surface(f).GetType()==GeomAbs_Sphere
    ex=TopExp_Explorer(f,TopAbs_WIRE);n=0
    while ex.More():n+=1;ex.Next()
    assert n==3


def test_reattach_spherical_fragment_preserves_every_source_face(tmp_path):
    mesh,reg,fit,cfg=_band_mesh(tmp_path)
    j=int(np.argmax(mesh.face_areas))
    ids=np.array([j],dtype=np.int64)
    major=_region(mesh,np.delete(np.arange(len(mesh.faces)),j));major.region_id=0;major.neighbor_ids={1}
    tiny=_region(mesh,ids);tiny.region_id=1;tiny.neighbor_ids={0}
    plane=PrimitiveFit(1,PrimitiveType.PLANE,{"origin":mesh.face_centroids[j],"normal":mesh.face_normals[j]},0.,0.,1.)
    # A single misclassified spherical fragment can be recovered with the
    # precise sphere supported by thousands of independently observed vertices.
    fit.params["outward"]=bool(np.dot(mesh.face_normals[j],mesh.face_centroids[j])>0)
    new,fits=_recover_spherical_fragments(mesh,[major,tiny],{0:fit,1:plane},cfg)
    assert len(new)==1 and fits[0].ptype==PrimitiveType.SPHERE
    assert np.array_equal(np.sort(new[0].face_indices),np.arange(len(mesh.faces)))
    # A different true orientation or an off-sphere source point must not be merged.
    bad=PrimitiveFit(0,PrimitiveType.SPHERE,dict(fit.params,outward=not fit.params["outward"]),0.,0.,1.)
    new,_=_recover_spherical_fragments(mesh,[major,tiny],{0:bad,1:plane},cfg)
    assert len(new)==2
