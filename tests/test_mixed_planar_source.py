import numpy as np
from dataclasses import replace
from mesh2step.core.types import PipelineConfig,PrimitiveType,PrimitiveFit
from mesh2step.geometry.mixed_planar_source import split_dominant_planar_blends
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.fitting import fit_region_primitive
from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast


def test_large_exact_flat_strip_not_absorbed_into_dense_curve():
    # Extruded obround side, intentionally uneven tessellation. The two
    # large flat triangles and many adjacent small arc triangles share a
    # single mistaken cylindrical region (real failure mode).
    top=np.c_[np.cos(np.linspace(0,np.pi,21))*.15,np.sin(np.linspace(0,np.pi,21))*.15+1.2]
    bottom=np.c_[np.cos(np.linspace(np.pi,2*np.pi,21))*.15,np.sin(np.linspace(np.pi,2*np.pi,21))*.15-1.2]
    xy=np.vstack([top,bottom]);n=len(xy)
    v=np.vstack([np.c_[xy,np.zeros(n)],np.c_[xy,np.ones(n)], [0,0,0],[0,0,1]])
    f=[]
    for i in range(n):
        j=(i+1)%n
        f.extend([[i,j,n+j],[i,n+j,n+i],[2*n,j,i],[2*n+1,n+i,n+j]])
    f=np.array(f,int);cfg=PipelineConfig(input_unit="mm")
    m=_build_meshdata_from_vf_fast(v,f,cfg)
    assert m.is_watertight
    # Leave one long flat side outside the suspect mixed patch; both arcs
    # and the other long strip remain one contiguous source region.
    skip=n-1
    ids=np.array([4*i+k for i in range(n) if i!=skip for k in (0,1)])
    plane_ids=np.array([4*20,4*20+1])
    rest=np.setdiff1d(np.arange(len(f)),ids)
    ra=replace(_region(m,ids),region_id=0)
    rb=replace(_region(m,rest),region_id=1)
    wrong=PrimitiveFit(0,PrimitiveType.CYLINDER,
           {"origin":np.zeros(3),"axis":np.array([0.,0.,1.]),"radius":1.2,"outward":True},.02,.03,1.)
    fb=replace(fit_region_primitive(m,rb,cfg),region_id=1)
    out,fit=split_dominant_planar_blends(m,[ra,rb],{0:wrong,1:fb},cfg)
    restored=[r for r in out if np.array_equal(np.sort(r.face_indices),np.sort(plane_ids))]
    assert len(restored)==1 and fit[restored[0].region_id].ptype==PrimitiveType.PLANE
    assert fit[restored[0].region_id].params["source_dominant_planar_split"]
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r in out])),np.arange(len(f)))
