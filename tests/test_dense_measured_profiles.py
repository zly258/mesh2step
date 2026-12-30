"""Measured dense source rings, tangential interfaces and open sweep patches."""
import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig,PrimitiveType
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.geometry.revolution_profile import _region,split_revolution_profile
from mesh2step.geometry.measured_bend import split_measured_bend
from mesh2step.geometry.fitting import fit_region_primitive


def _mesh_from_rings(tmp_path,rings,name,wrap=True):
    n=len(rings[0]);vertices=np.asarray(rings).reshape(-1,3)
    # Non-world-aligned to rule out guessed global axes.
    rot=trimesh.transformations.rotation_matrix(.71,[1,3,2])[:3,:3]
    vertices=vertices@rot.T+[4.3,-7.2,10.5]
    faces=[]
    for i in range(len(rings)-1):
        for j in range(n if wrap else n-1):
            k=(j+1)%n;a=i*n+j;b=i*n+k;c=b+n;d=a+n
            faces.extend([(a,b,c),(a,c,d)])
    target=tmp_path/name
    trimesh.Trimesh(vertices=vertices,faces=np.asarray(faces),process=False).export(target)
    cfg=PipelineConfig(input_unit="mm",fill_holes=False)
    return load_and_preprocess(target,cfg),cfg


def test_dense_tangent_cylinder_and_fillet_boundary_ring_axis(tmp_path):
    phi=np.linspace(0,2*np.pi,256,endpoint=False)
    hr=[(-30.,5.)]+[(np.sin(t),6-np.cos(t)) for t in np.linspace(0,np.pi/2,25)]
    rings=[np.c_[r*np.cos(phi),r*np.sin(phi),np.full(len(phi),h)] for h,r in hr]
    mesh,cfg=_mesh_from_rings(tmp_path,rings,"dense_ring.stl")
    reg=_region(mesh,np.arange(len(mesh.faces)));reg.region_id=0
    fit=fit_region_primitive(mesh,reg,cfg)
    result=split_revolution_profile(mesh,reg,{0:fit},cfg)
    assert result is not None
    assert {f.ptype for _,f in result}=={PrimitiveType.CYLINDER,PrimitiveType.TORUS}
    assert all(f.max_error<.0001 for _,f in result)
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in result])),reg.face_indices)


def test_measured_bend_tangent_sections(tmp_path):
    phi=np.linspace(0,2*np.pi,120,endpoint=False);major=17.;minor=4.
    def ring(theta,d=0.):
        er=np.array([np.cos(theta),np.sin(theta),0.]);et=np.array([-np.sin(theta),np.cos(theta),0.])
        c=major*er+d*et
        return c+minor*np.cos(phi)[:,None]*er+minor*np.sin(phi)[:,None]*np.array([0.,0.,1.])
    rings=[ring(0.,-5.)]+[ring(t) for t in np.linspace(0,np.pi/2,32)]+[ring(np.pi/2,7.)]
    mesh,cfg=_mesh_from_rings(tmp_path,rings,"bend.stl")
    reg=_region(mesh,np.arange(len(mesh.faces)));reg.region_id=0
    result=split_measured_bend(mesh,reg,cfg)
    assert result is not None
    assert [f.ptype for _,f in result].count(PrimitiveType.CYLINDER)==2
    fit=next(f for _,f in result if f.ptype==PrimitiveType.TORUS)
    assert abs(fit.params["major_radius"]-major)<.0001
    assert abs(fit.params["minor_radius"]-minor)<.0001
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in result])),reg.face_indices)
    # A noncircular boundary or missing source triangles cannot invent a bend.
    bad=_region(mesh,np.arange(20,len(mesh.faces)));bad.region_id=0
    assert split_measured_bend(mesh,bad,cfg) is None


def test_partial_coaxial_cylinder_cone_exact_linear_partition(tmp_path):
    from mesh2step.geometry.revolution_profile import split_exact_linear_profile
    # A partial surface with tangent-free coaxial interface; an independent
    # cylinder supplies the observed axis, not a world coordinate guess.
    phi=np.linspace(-1.35,1.37,100,endpoint=False)
    hr=[(-5.,5.),(-3.,5.),(-2.,5.),(-1.,5.),(0.,5.),(.5,4.875),(1.,4.75),(2.,4.5)]
    rings=[np.c_[r*np.cos(phi),r*np.sin(phi),np.full(len(phi),h)] for h,r in hr]
    mesh,cfg=_mesh_from_rings(tmp_path,rings,"partial_turn.stl",wrap=False)
    anchor=_region(mesh,np.arange(2*(len(phi)-1)));anchor.region_id=0
    # The other surface spans a long cylinder and cone; values are not
    # taken from a nominal axial model when running the fitter.
    compound=_region(mesh,np.arange(2*(len(phi)-1),len(mesh.faces)));compound.region_id=1
    fits={r.region_id:fit_region_primitive(mesh,r,cfg) for r in (anchor,compound)}
    assert fits[0].ptype==PrimitiveType.CYLINDER
    assert fits[1].max_error>cfg.rms_threshold_mm
    result=split_exact_linear_profile(mesh,compound,fits,cfg)
    assert result is not None
    assert {f.ptype for _,f in result}=={PrimitiveType.CYLINDER,PrimitiveType.CONE}
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in result])),compound.face_indices)
    assert all(f.max_error<.0002 for _,f in result)
