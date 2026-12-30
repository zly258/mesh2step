"""Closed source profile with dense fragmented sides and perimeter-only end disks."""
from dataclasses import replace
import numpy as np
import trimesh
from mesh2step.core.types import MeshData, PipelineConfig, PrimitiveFit, PrimitiveType
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.global_measured_profile import recover_global_measured_profile
from mesh2step.geometry.fitting import fit_region_primitive


def _fixture():
    n=1024
    theta=np.arange(n)*2*np.pi/n
    # Six distinct measured axial rings, with two constant-radius
    # stretches and three different tapers.
    hr=[(0.,25.),(20.,28.),(50.,28.),(65.,34.),(95.,34.),(130.,25.)]
    vertices=np.vstack([np.c_[r*np.cos(theta),r*np.sin(theta),np.full(n,h)] for h,r in hr])
    rot=trimesh.transformations.rotation_matrix(.37,[1.,3.,2.])[:3,:3]
    vertices=vertices@rot.T+[13.,-12.,-7.]
    faces=[];groups=[]
    for k in range(len(hr)-1):
        for part in np.array_split(np.arange(n),32):
            ids=[]
            for j in part:
                a=k*n+j;b=k*n+(j+1)%n;c=b+n;d=a+n
                ids.extend((len(faces),len(faces)+1));faces.extend(((a,b,c),(a,c,d)))
            groups.append(np.array(ids))
    # End caps without centre points: every source triangle has all
    # three vertices on one outer circular ring. It must stay a plane.
    for k in (0,len(hr)-1):
        ids=[]
        for j in range(1,n-1):
            ids.append(len(faces))
            tri=(k*n,k*n+j,k*n+j+1)
            faces.append(tri[::-1] if k==0 else tri)
        groups.append(np.array(ids))
    t=trimesh.Trimesh(vertices,np.array(faces),process=False)
    mesh=MeshData(np.asarray(t.vertices),np.asarray(t.faces),np.asarray(t.face_normals),
        np.asarray(t.area_faces),np.asarray(t.triangles_center),
        np.asarray(t.face_adjacency),np.asarray(t.face_adjacency_angles),
        np.asarray(t.face_adjacency_edges),np.zeros(len(t.face_adjacency),bool),
        float(np.linalg.norm(t.extents)),bool(t.is_watertight))
    assert mesh.is_watertight
    cfg=PipelineConfig()
    regions=[_region(mesh,idx) for idx in groups]
    fits={}
    for i,r in enumerate(regions):
        r.region_id=i
        fits[i]=fit_region_primitive(mesh,r,cfg) if i>=len(regions)-2 else PrimitiveFit(i,PrimitiveType.FREEFORM,{},.2,.5,.3)
    return mesh,regions,fits,cfg,groups[-2:]


def test_global_profile_retains_end_disks_and_all_source_triangles():
    mesh,regions,fits,cfg,caps=_fixture()
    out,of=recover_global_measured_profile(mesh,regions,fits,cfg)
    assert len(out)==7
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r in out])),np.arange(len(mesh.faces)))
    assert all(of[r.region_id].params.get("source_global_measured_profile") for r in out)
    for cap in caps:
        r=next(r for r in out if np.array_equal(np.sort(r.face_indices),np.sort(cap)))
        assert of[r.region_id].ptype==PrimitiveType.PLANE
    assert sum(of[r.region_id].ptype==PrimitiveType.CONE for r in out)==3
    assert sum(of[r.region_id].ptype==PrimitiveType.CYLINDER for r in out)==2


def test_global_profile_respects_disabling_and_independent_rings():
    mesh,regions,fits,cfg,caps=_fixture()
    out,_=recover_global_measured_profile(mesh,regions,fits,replace(cfg,enable_compound_split=False))
    assert out is regions
    # A single independent end circle cannot certify the global axis.
    altered=dict(fits)
    altered[regions[-1].region_id]=replace(fits[regions[-1].region_id],ptype=PrimitiveType.FREEFORM)
    out,_=recover_global_measured_profile(mesh,regions,altered,cfg)
    assert out is regions
    mesh.preprocess_report["geometry_repair_applied"]=True
    out,_=recover_global_measured_profile(mesh,regions,fits,cfg)
    assert out is regions


def test_global_profile_rejects_interior_chord_unsupported_source():
    mesh,regions,fits,cfg,caps=_fixture()
    # The fixed source mesh fits exact ring vertices, but a requested
    # tolerance finer than its angular chords must not pass the partition.
    out,_=recover_global_measured_profile(mesh,regions,fits,replace(cfg,rms_threshold_mm=1e-5))
    assert out is regions
