import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig,PrimitiveFit,PrimitiveType
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.region_refinement import _split_source_plane_outliers
from mesh2step.reconstructors.planar_patch import build_source_planar_patches
from mesh2step.export.step_audit import audit_shape
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps


def _grid(path, hole=False, flap=False):
    n=5;v=np.array([[x,y,0.] for x in range(n) for y in range(n)])
    f=[]
    for x in range(n-1):
        for y in range(n-1):
            if hole and x==1 and y==1:continue
            a=x*n+y
            f.extend([(a,a+n,a+n+1),(a,a+n+1,a+1)])
    if flap:
        # One attached triangle crosses the fitted plane by a large amount.
        v=np.vstack([v,[4.,-1.,1.]])
        f.append((4*n,3*n,len(v)-1))
    trimesh.Trimesh(vertices=v,faces=np.asarray(f),process=False).export(path)
    return load_and_preprocess(path,PipelineConfig(input_unit="mm"))


def test_native_planar_domain_preserves_real_hole(tmp_path):
    mesh=_grid(tmp_path/"ring.stl",hole=True)
    r=_region(mesh,np.arange(len(mesh.faces)))
    f=PrimitiveFit(r.region_id,PrimitiveType.PLANE,{"origin":np.zeros(3),"normal":np.array([0.,0.,1.])},0.,0.,1.)
    patches=build_source_planar_patches(mesh,r,f,PipelineConfig())
    assert patches is not None and len(patches)==1
    a=audit_shape(patches[0])
    assert a["brep_valid"] and a["surface_types"]=={"GeomAbs_Plane":1}
    g=GProp_GProps();BRepGProp.SurfaceProperties_s(patches[0],g)
    assert abs(g.Mass()-15.)<1e-6


def test_plane_outlier_split_keeps_every_source_triangle(tmp_path):
    mesh=_grid(tmp_path/"flap.stl",flap=True)
    r=_region(mesh,np.arange(len(mesh.faces)))
    f=PrimitiveFit(r.region_id,PrimitiveType.PLANE,{"origin":np.zeros(3),"normal":np.array([0.,0.,1.])},0.,1.,.95)
    regs,fits=_split_source_plane_outliers(mesh,[r],{r.region_id:f},PipelineConfig())
    assert len(regs)>=2
    ids=np.concatenate([r.face_indices for r in regs]);assert np.array_equal(np.sort(ids),np.arange(len(mesh.faces)))
    winner=max(regs,key=lambda x:x.area)
    assert fits[winner.region_id].ptype==PrimitiveType.PLANE
    assert fits[winner.region_id].max_error<1e-6


def test_planar_union_does_not_erase_overlapping_source_sheet(tmp_path):
    # A thin overlapping triangular source flap has very small area
    # relative to the main face; it must never disappear in a union.
    # The two patches may stay separate, or native rebuilding may refuse,
    # but total projected source material multiplicity stays intact.
    v=np.array([[0.,0.,0.],[10.,0.,0.],[10.,10.,0.],[0.,10.,0.],
                [1.,1.,.001],[1.1,1.,.001],[1.,1.1,.001]])
    f=np.array([[0,1,2],[0,2,3],[4,5,6]])
    p=tmp_path/"overlap.stl"
    trimesh.Trimesh(vertices=v,faces=f,process=False).export(p)
    m=load_and_preprocess(p,PipelineConfig(input_unit="mm"))
    r=_region(m,np.arange(len(m.faces)))
    fit=PrimitiveFit(r.region_id,PrimitiveType.PLANE,{"origin":np.zeros(3),"normal":np.array([0.,0.,1.])},0.,.001,1.)
    patches=build_source_planar_patches(m,r,fit,PipelineConfig())
    if patches is not None:
        area=0.
        for face in patches:
            g=GProp_GProps();BRepGProp.SurfaceProperties_s(face,g)
            area+=abs(g.Mass())
        assert abs(area-100.005)<1e-5
