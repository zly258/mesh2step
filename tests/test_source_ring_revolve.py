from types import SimpleNamespace
import numpy as np
import trimesh
from mesh2step.reconstructors.source_ring_revolve import recover_measured_ring_profile


def _mesh(angular_span=2*np.pi):
    # Closed annular saw-tooth meridian with repeated true source rings.
    profile=np.array([
        [0, 2], [.2, 2.4], [.4, 2], [.6, 2.4], [.8, 2],
        [1.0, 2.4], [1.2, 2], [1.4, 2.4], [1.6, 2],
        [1.6, 1.4], [1.2, 1.4], [.8, 1.4], [.4, 1.4], [0, 1.4],
    ])
    n=64
    theta=np.arange(n)*angular_span/n
    vertices=np.vstack([np.c_[r*np.cos(theta),r*np.sin(theta),np.full(n,z)] for z,r in profile])
    triangles=[]
    for i in range(len(profile)):
        a=i*n; b=((i+1)%len(profile))*n
        for j in range(n):
            k=(j+1)%n
            triangles.extend([(a+j,a+k,b+k),(a+j,b+k,b+j)])
    m=trimesh.Trimesh(vertices=vertices,faces=triangles,process=False)
    trimesh.repair.fix_normals(m)
    return SimpleNamespace(vertices=np.asarray(m.vertices),faces=np.asarray(m.faces),face_normals=np.asarray(m.face_normals))


def test_closed_repeated_source_rings_recover_measured_corners():
    mesh=_mesh()
    p=recover_measured_ring_profile(mesh,[0,0,1],[0,0,0],1e-6)
    assert p is not None
    assert p.ring_count==14 and len(p.profile)==11
    assert p.source_triangle_count==len(mesh.faces)
    assert p.ring_residual_mm<1e-10
    assert np.isclose(np.max(p.profile[:,1]),2.4,atol=1e-12)
    assert np.isclose(np.min(p.profile[:,1]),1.4,atol=1e-12)


def test_incomplete_azimuth_and_wrong_axis_are_not_revolved():
    assert recover_measured_ring_profile(_mesh(np.pi),[0,0,1],[0,0,0],1e-6) is None
    assert recover_measured_ring_profile(_mesh(),[1,0,0],[0,0,0],1e-6) is None


def test_non_meridian_triangle_rejects_whole_profile():
    m=_mesh()
    m.faces=m.faces.copy()
    # Change a triangle to cross a genuine corner in the observed profile.
    m.faces[0]=[0,64,128]
    assert recover_measured_ring_profile(m,[0,0,1],[0,0,0],1e-6) is None
