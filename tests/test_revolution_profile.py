"""Regression for source-supported profile curves, independent of CAD ground truth."""
import numpy as np
import trimesh

from mesh2step.core.types import FaceRegion, PipelineConfig, PrimitiveType
from mesh2step.geometry.fitting import fit_region_primitive
from mesh2step.geometry.revolution_profile import split_revolution_profile, _region
from mesh2step.io.mesh_loader import load_and_preprocess


def test_coaxial_profile_recovers_cylinder_torus_cone(tmp_path):
    # Off-axis and non-world-aligned so the fit cannot rely on global XYZ.
    phi=np.linspace(0,2*np.pi,96,endpoint=False)
    arc=np.linspace(-np.pi/2,-np.pi/4,12)
    hr=[(-2,2.),(0.,2.),(1.,2.)]
    hr += [(1+.5*np.cos(t),2.5+.5*np.sin(t)) for t in arc[1:]]
    h,r=hr[-1];hr.append((h+1.,r+1.))
    v=np.asarray([(r*np.cos(p),r*np.sin(p),h) for h,r in hr for p in phi])
    rot=trimesh.transformations.rotation_matrix(.8,[1,2,3])[:3,:3]
    v=v@rot.T+[7.,-12.,3.]
    faces=[]
    for i in range(len(hr)-1):
        for j in range(len(phi)):
            a=i*len(phi)+j;b=i*len(phi)+(j+1)%len(phi)
            c=b+len(phi);d=a+len(phi)
            faces.extend([(a,b,c),(a,c,d)])
    path=tmp_path/"profile.stl"
    trimesh.Trimesh(v,np.array(faces),process=False).export(path)
    cfg=PipelineConfig(input_unit="mm",fill_holes=False)
    mesh=load_and_preprocess(path,cfg)
    # Region identifiers are known from triangle order after STL cleanup.
    anchor=_region(mesh,np.arange(2*len(phi)));anchor.region_id=0
    compound=_region(mesh,np.arange(2*len(phi),len(mesh.faces)));compound.region_id=1
    fits={r.region_id:fit_region_primitive(mesh,r,cfg) for r in (anchor,compound)}
    assert fits[0].ptype==PrimitiveType.CYLINDER
    # A nearby slightly tilted axis can satisfy essentially the same
    # tangential-normal support while destroying radial ring compactness.
    # Give it an apparently better anchor residual; it must not eclipse
    # the precise axis in candidate deduplication.
    from mesh2step.core.types import PrimitiveFit
    from mesh2step.geometry.revolution_profile import _axis_candidates,_profile
    pa={k:(v.copy() if isinstance(v,np.ndarray) else v) for k,v in fits[0].params.items()}
    a=pa["axis"]
    tangent=np.cross(a,[1.,0.,0.]);tangent/=np.linalg.norm(tangent)
    pa["axis"]=a+.0004*tangent;pa["axis"]/=np.linalg.norm(pa["axis"])
    competing=PrimitiveFit(9,PrimitiveType.CYLINDER,pa,0.,0.,1.)
    mixed={9:competing,**fits}
    chosen=_axis_candidates(mesh,compound,mixed,cfg)
    assert chosen and abs(float(chosen[0][0]@a))>1-1e-10
    result=split_revolution_profile(mesh,compound,mixed,cfg)
    assert result is not None
    assert {f.ptype for _,f in result}=={PrimitiveType.CYLINDER,PrimitiveType.TORUS,PrimitiveType.CONE}
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in result])),compound.face_indices)
    assert max(f.max_error for _,f in result)<.0004
    # Do not split without an independently fitted precise axis.
    assert split_revolution_profile(mesh,compound,{1:fits[1]},cfg) is None


def test_wavy_periodic_spindle_torus_band_preserves_source_trim(tmp_path):
    from mesh2step.core.types import PrimitiveFit
    from mesh2step.reconstructors.analytic_faces import _build_torus_face
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    major,minor=.73,.75
    u=np.linspace(0,2*np.pi,96,endpoint=False)
    rows=12
    vv=[.35+(1.50+.08*np.sin(3*a)-.35)*np.linspace(0,1,rows) for a in u]
    vertices=np.asarray([((major+minor*np.cos(b))*np.cos(a),
                          (major+minor*np.cos(b))*np.sin(a),
                          minor*np.sin(b)) for a,bs in zip(u,vv) for b in bs])
    faces=[]
    for i in range(len(u)):
        j=(i+1)%len(u)
        for k in range(rows-1):
            a=i*rows+k;b=j*rows+k;c=b+1;d=a+1
            faces.extend([(a,b,c),(a,c,d)])
    path=tmp_path/"wavy_torus.stl"
    trimesh.Trimesh(vertices,np.array(faces),process=False).export(path)
    mesh=load_and_preprocess(path,PipelineConfig(input_unit="mm",fill_holes=False))
    r=_region(mesh,np.arange(len(mesh.faces)))
    f=PrimitiveFit(-1,PrimitiveType.TORUS,{"center":np.zeros(3),"axis":np.array([0.,0.,1.]),
                  "major_radius":major,"minor_radius":minor,"outward":True},0.,0.,1.)
    face=_build_torus_face(r,f,mesh,mesh.vertices)
    assert face is not None
    props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props)
    assert abs(props.Mass()-r.area)/r.area<.01
    # The exact rational alternative must retain the same measured trim
    # and survive native STEP serialization independently.
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    from mesh2step.export.step_exporter import export_step
    from mesh2step.export.step_audit import read_step_shape,audit_shape
    nu=BRepBuilderAPI_NurbsConvert(face,True).Shape()
    assert audit_shape(nu)["brep_valid"]
    assert sampled_patch_matches_source([nu],mesh.vertices,mesh.faces,.03)
    step=tmp_path/"spindle_nurbs.step";export_step(nu,step,use_xde=False)
    audited=audit_shape(read_step_shape(step))
    assert audited["brep_valid"] and audited["surface_types"]=={"GeomAbs_BSplineSurface":1}


def test_regular_helix_preservation_requires_all_source_vertices(tmp_path):
    from types import SimpleNamespace
    from scripts.run_extended_benchmark import _make_helical_pipe, _make_elbow_90deg
    from mesh2step.geometry.segmentation import segment_mesh
    from mesh2step.reconstructors.helical_pipe import is_source_supported_full_helix

    cfg=PipelineConfig(input_unit="mm",fill_holes=False)
    path=tmp_path/"helix.stl"
    _make_helical_pipe(path)
    mesh=load_and_preprocess(path,cfg)
    regions,_,_=segment_mesh(mesh,cfg)
    region=next(r for r in regions if len(r.boundary_loops)==2)
    assert is_source_supported_full_helix(region,mesh,cfg.rms_threshold_mm)
    # A real local protrusion/perturbation must not be ignored by the
    # global sweep certificate, even though the endpoints are unchanged.
    source=np.unique(mesh.faces[region.face_indices])
    boundary=np.unique(np.concatenate(region.boundary_loops))
    interior=np.setdiff1d(source,boundary)
    v=mesh.vertices.copy()
    v[interior[len(interior)//2]] += [.3,.2,.1]
    modified=SimpleNamespace(vertices=v,faces=mesh.faces)
    assert not is_source_supported_full_helix(region,modified,cfg.rms_threshold_mm)

    elbow=tmp_path/"elbow.stl"
    _make_elbow_90deg(elbow)
    m=load_and_preprocess(elbow,cfg)
    r,_,_=segment_mesh(m,cfg)
    assert all(not is_source_supported_full_helix(a,m,cfg.rms_threshold_mm) for a in r)


def test_periodic_torus_trimmed_holes_and_touching_chart_partition(tmp_path):
    from mesh2step.core.types import PrimitiveFit
    from mesh2step.geometry.complex_topology import _split_touching_torus_charts
    from mesh2step.reconstructors.analytic_faces import _build_torus_face
    from mesh2step.export.step_audit import audit_shape

    nu,nv=128,33
    R,r=10.,2.
    u=np.linspace(0,2*np.pi,nu,endpoint=False)
    v=np.linspace(.15,2.35,nv)
    verts=np.array([[(R+r*np.cos(b))*np.cos(a),(R+r*np.cos(b))*np.sin(a),r*np.sin(b)]
                    for a in u for b in v])
    cfg=PipelineConfig(input_unit="mm",fill_holes=False)
    f=PrimitiveFit(-1,PrimitiveType.TORUS,{"center":np.zeros(3),"axis":np.array([0,0,1.]),
                             "major_radius":R,"minor_radius":r,"outward":True},0.,0.,1.)
    for touching in (False,True):
        faces=[]
        for i in range(nu):
            k=(i+1)%nu
            for j in range(nv-1):
                if not touching and ((20<=i<27 and 8<=j<15) or (70<=i<78 and 16<=j<23)):
                    continue
                a=i*nv+j;b=k*nv+j;c=b+1;d=a+1
                for t,xy in (((a,b,c),(i+2/3,j+1/3)),((a,c,d),(i+1/3,j+2/3))):
                    if touching and any(abs(xy[0]-cu)+abs(xy[1]-16)<4 for cu in (30,38,46)):
                        continue
                    faces.append(t)
        path=tmp_path/f"torus_{touching}.stl"
        trimesh.Trimesh(verts,np.asarray(faces),process=False).export(path)
        mesh=load_and_preprocess(path,cfg)
        region=_region(mesh,np.arange(len(mesh.faces)))
        assert len(region.boundary_loops) >= 4
        if touching:
            parts=_split_touching_torus_charts(mesh,region,f,cfg)
            assert parts is not None and len(parts)==2
            assert np.array_equal(np.sort(np.concatenate([q.face_indices for q,_ in parts])),region.face_indices)
            assert all(len(q.boundary_loops)==2 for q,_ in parts)
        else:
            assert _split_touching_torus_charts(mesh,region,f,cfg) is None
            parts=[(region,f)]
        area=0.
        for q,sf in parts:
            face=_build_torus_face(q,sf,mesh,mesh.vertices)
            assert face is not None
            audit=audit_shape(face)
            assert audit["brep_valid"]
            assert audit["surface_types"]=={"GeomAbs_Torus":1}
            area+=audit["surface_area_mm2"]
        assert abs(area-region.area)/region.area<.01


def test_dense_torus_and_long_cylinder_profile_partition(tmp_path):
    # A dense fillet can dominate triangle counts while the straight
    # cylinder dominates area. Both must survive an exact source partition.
    phi=np.linspace(0,2*np.pi,160,endpoint=False)
    arc=np.linspace(np.pi,1.5*np.pi,80)
    hr=[(-8.,1.25),(-3.,1.25),(0.,1.25)]
    hr += [(.5*np.sin(t-np.pi),1.75+.5*np.cos(t)) for t in arc[1:]]
    v=np.array([(r*np.cos(p),r*np.sin(p),h) for h,r in hr for p in phi])
    faces=[]
    for i in range(len(hr)-1):
        for j in range(len(phi)):
            a=i*len(phi)+j;b=i*len(phi)+(j+1)%len(phi)
            c=b+len(phi);d=a+len(phi)
            faces.extend([(a,b,c),(a,c,d)])
    path=tmp_path/"dense_profile.stl"
    trimesh.Trimesh(v,np.array(faces),process=False).export(path)
    cfg=PipelineConfig(input_unit="mm",fill_holes=False)
    mesh=load_and_preprocess(path,cfg)
    a=_region(mesh,np.arange(2*len(phi)));a.region_id=0
    b=_region(mesh,np.arange(2*len(phi),len(mesh.faces)));b.region_id=1
    fits={r.region_id:fit_region_primitive(mesh,r,cfg) for r in (a,b)}
    result=split_revolution_profile(mesh,b,fits,cfg)
    assert result is not None
    assert {f.ptype for _,f in result}=={PrimitiveType.CYLINDER,PrimitiveType.TORUS}
    assert np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in result])),b.face_indices)
    assert max(f.max_error for _,f in result)<.001
    # A moderate measured global RMS can still destroy exact native
    # edge connectivity between two positions on the turned profile.
    from dataclasses import replace
    from mesh2step.geometry.region_refinement import _recover_precision_coaxial_profiles
    approximate=replace(fits[1],ptype=PrimitiveType.CONE,rms_error=.005,max_error=.02)
    late,late_fits=_recover_precision_coaxial_profiles(mesh,[a,b],{0:fits[0],1:approximate},cfg)
    assert {f.ptype for f in late_fits.values()}=={PrimitiveType.CYLINDER,PrimitiveType.TORUS}
    assert np.array_equal(np.sort(np.concatenate([g.face_indices for g in late])),np.arange(len(mesh.faces)))
    assert max(f.max_error for f in late_fits.values())<.001
    assert any(f.params.get("source_precision_profile_recovered") for f in late_fits.values())


def test_trimmed_large_major_torus_uses_actual_bound():
    from OCP.Geom import Geom_ToroidalSurface
    from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from mesh2step.reconstructors.analytic_faces import _face_within_region_bbox

    R,r=29.33,27.87
    surf=Geom_ToroidalSurface(gp_Ax3(gp_Pnt(0.,0.,0.),gp_Dir(0.,0.,1.)),R,r)
    # The inner quarter-radian band is much smaller than the full torus.
    uv=np.array([(u,v) for u in np.linspace(0,2*np.pi,256) for v in np.linspace(3.04,3.14,48)])
    pts=np.array([surf.Value(float(u),float(v)).Coord() for u,v in uv])
    trim=BRepBuilderAPI_MakeFace(surf,0.,2*np.pi,3.04,3.14,1e-6).Face()
    full=BRepBuilderAPI_MakeFace(surf,0.,2*np.pi,0.,2*np.pi,1e-6).Face()
    assert _face_within_region_bbox(trim,pts,margin=.02)
    assert not _face_within_region_bbox(full,pts,margin=.02)


def test_small_open_annulus_source_polyline_preserves_trim(tmp_path):
    from mesh2step.core.types import PrimitiveFit
    from mesh2step.reconstructors.analytic_faces import _build_plane_face
    from mesh2step.export.step_audit import audit_shape
    ang=np.linspace(.035,2*np.pi-.035,180)
    ring=lambda r:np.c_[r*np.cos(ang),r*np.sin(ang),np.zeros(len(ang))]
    verts=np.vstack((ring(.755),ring(.745)))
    n=len(ang)
    faces=np.array([t for i in range(n-1) for t in ((i,i+1,i+n+1),(i,i+n+1,i+n))])
    stl=tmp_path/"thin_annulus.stl";trimesh.Trimesh(verts,faces,process=False).export(stl)
    mesh=load_and_preprocess(stl,PipelineConfig(input_unit="mm",fill_holes=False))
    reg=_region(mesh,np.arange(len(mesh.faces)));reg.region_id=0
    fit=PrimitiveFit(0,PrimitiveType.PLANE,{"origin":np.zeros(3),"normal":np.array([0.,0.,1.])},0.,0.,1.)
    face=_build_plane_face(reg,fit,mesh.vertices,{}, {0:fit},force_polyline=True)
    audit=audit_shape(face)
    assert audit["brep_valid"]
    assert abs(audit["surface_area_mm2"]-reg.area)<1e-6
    assert audit["surface_area_mm2"]<.05


def test_patch_sampling_rejects_filled_source_hole():
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeWire
    from OCP.gp import gp_Circ,gp_Ax2,gp_Pnt,gp_Dir
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    u=np.linspace(0,2*np.pi,96,endpoint=False);n=len(u)
    v=np.vstack((np.c_[np.cos(u),np.sin(u),np.zeros(n)],np.c_[.6*np.cos(u),.6*np.sin(u),np.zeros(n)]))
    t=np.array([tri for i in range(n) for j in [(i+1)%n]
                for tri in ((i,j,n+j),(i,n+j,n+i))])
    def wire(r):
        return BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(0,0,0),gp_Dir(0,0,1)),r)).Edge()).Wire()
    disk=BRepBuilderAPI_MakeFace(wire(1.)).Face()
    maker=BRepBuilderAPI_MakeFace(wire(1.))
    hole=wire(.6);hole.Reverse();maker.Add(hole);annulus=maker.Face()
    assert sampled_patch_matches_source([annulus],v,t,.02)
    assert not sampled_patch_matches_source([disk],v,t,.02)


def test_dense_coaxial_strip_recovery_preserves_real_radial_notch(tmp_path):
    from mesh2step.geometry.region_refinement import _recover_dense_cylindrical_strips
    n=144;theta=np.linspace(0,2*np.pi,n,endpoint=False)
    for notch in (False,True):
        radii=np.full(n,5.)
        if notch:radii[93]=5.06
        vertices=np.vstack([np.c_[radii*np.cos(theta),radii*np.sin(theta),np.full(n,h)] for h in (0.,8.)])
        faces=np.array([t for i in range(n) for j in [(i+1)%n] for t in ((i,j,j+n),(i,j+n,i+n))])
        path=tmp_path/f"dense_strip_{notch}.stl"
        trimesh.Trimesh(vertices,faces,process=False).export(path)
        mesh=load_and_preprocess(path,PipelineConfig(input_unit="mm",fill_holes=False))
        regions=[_region(mesh,np.arange(60))]
        regions.extend(_region(mesh,np.arange(i,i+2)) for i in range(60,len(faces),2))
        ids=np.full(len(mesh.faces),-1,dtype=int);fits={}
        cfg=PipelineConfig(input_unit="mm",fill_holes=False)
        for i,r in enumerate(regions):
            r.region_id=i;ids[r.face_indices]=i
            fits[i]=fit_region_primitive(mesh,r,cfg)
        for a,b in mesh.face_adjacency:
            i,j=ids[a],ids[b]
            if i!=j:regions[i].neighbor_ids.add(int(j));regions[j].neighbor_ids.add(int(i))
        assert fits[0].ptype==PrimitiveType.CYLINDER
        rr,ff=_recover_dense_cylindrical_strips(mesh,regions,fits,cfg)
        assert np.array_equal(np.sort(np.concatenate([r.face_indices for r in rr])),np.arange(len(faces)))
        recovered=[r for r in rr if ff[r.region_id].params.get("source_dense_strips")]
        assert recovered and all(ff[r.region_id].max_error<.0003 for r in recovered)
        if notch:
            assert not set(np.arange(184,188))&set(np.concatenate([r.face_indices for r in recovered]))
            assert len(rr)>1
        else:
            assert len(rr)==1


def test_cylinder_charts_keep_all_periodic_side_openings(tmp_path):
    """A global seam can cross holes at different heights; chart trims must not cap them."""
    import numpy as np
    import trimesh
    from types import SimpleNamespace
    from mesh2step.core.types import PipelineConfig,PrimitiveFit,PrimitiveType
    from mesh2step.io.mesh_loader import load_and_preprocess
    from mesh2step.geometry.revolution_profile import _region
    from mesh2step.reconstructors.analytic_faces import _build_cylinder_source_charts
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    from mesh2step.core.occ_compat import BRepCheck_Analyzer
    n=128;m=24;radius=10.
    theta=np.arange(n)*2*np.pi/n
    verts=np.vstack([np.c_[radius*np.cos(theta),radius*np.sin(theta),np.full(n,j*1.0)] for j in range(m+1)])
    faces=[]
    for j in range(m):
        for i in range(n):
            center=(i+.5)*2*np.pi/n
            # Four side openings at distinct axial levels, collectively
            # crossing every possible global seam in the circumference.
            hole=any(4*k+2<=j<4*k+5 and abs(np.arctan2(np.sin(center-k*np.pi/2),
                     np.cos(center-k*np.pi/2)))<.95 for k in range(4))
            if hole:continue
            ii=(i+1)%n
            a,b,c,d=j*n+i,j*n+ii,(j+1)*n+ii,(j+1)*n+i
            faces.extend([(a,b,c),(a,c,d)])
    p=tmp_path/"perforated_cylinder.stl"
    trimesh.Trimesh(verts,np.asarray(faces),process=False).export(p)
    cfg=PipelineConfig(input_unit="mm")
    mesh=load_and_preprocess(p,cfg)
    region=_region(mesh,np.arange(len(mesh.faces)))
    fit=PrimitiveFit(0,PrimitiveType.CYLINDER,{"origin":np.zeros(3),"axis":np.array([0.,0.,1.]),
                    "radius":radius,"outward":True},1e-6,2e-6,1.)
    assert len(region.boundary_loops)>=6
    charts=_build_cylinder_source_charts(region,fit,mesh,cfg)
    assert charts and len(charts)>1
    assert all(BRepCheck_Analyzer(f).IsValid() for f in charts)
    assert sampled_patch_matches_source(charts,mesh.vertices,mesh.faces,.05)


def test_shallow_wavy_torus_trim_is_not_replaced_by_rectangle(tmp_path):
    from mesh2step.core.types import PrimitiveFit
    from mesh2step.reconstructors.analytic_faces import _build_torus_face
    from mesh2step.export.step_audit import audit_shape
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    major,minor=2.,.25
    u=np.linspace(0,2*np.pi,158,endpoint=False);rows=12
    vv=[np.linspace(-np.pi/2,-.8+.039*np.sin(3*a),rows) for a in u]
    vertices=np.asarray([((major+minor*np.cos(b))*np.cos(a),
                          (major+minor*np.cos(b))*np.sin(a),
                          minor*np.sin(b)) for a,bs in zip(u,vv) for b in bs])
    faces=[]
    for i in range(len(u)):
        j=(i+1)%len(u)
        for k in range(rows-1):
            a=i*rows+k;b=j*rows+k;c=b+1;d=a+1
            faces.extend([(a,b,c),(a,c,d)])
    path=tmp_path/"shallow_wavy.stl"
    trimesh.Trimesh(vertices,np.asarray(faces),process=False).export(path)
    mesh=load_and_preprocess(path,PipelineConfig(input_unit="mm",fill_holes=False))
    region=_region(mesh,np.arange(len(mesh.faces)))
    fit=PrimitiveFit(-1,PrimitiveType.TORUS,{"center":np.zeros(3),"axis":np.array([0.,0.,1.]),
                     "major_radius":major,"minor_radius":minor,"outward":True},0.,0.,1.)
    face=_build_torus_face(region,fit,mesh,mesh.vertices)
    assert face is not None
    a=audit_shape(face)
    assert a["brep_valid"] and a["num_edges"]>4
    assert sampled_patch_matches_source([face],mesh.vertices,mesh.faces,.02)


def test_underdetermined_shallow_arc_rejects_bowed_cylinder_interior():
    from mesh2step.geometry.revolution_profile import _shallow_arc_source_mask
    import numpy as np
    # Two axial rings have identical measured cylindrical radii.
    # A large circle can interpolate both rings while introducing
    # an unsupported inward wall bow at midspan.
    q=np.array([[-1.375,1.5],[1.375,1.5]])
    half=1.375;minor=27.8672
    major=1.5+np.sqrt(minor**2-half**2)
    h=np.array([0.,major,minor])
    assert np.max(abs(np.linalg.norm(q-h[:2],axis=1)-minor))<1e-10
    centroids=np.array([[-half/3,1.5],[half/3,1.5]])
    assert not _shallow_arc_source_mask(centroids,h,2.75,.0002).any()
    # An actual compact measured fillet is unaffected by this extra
    # shallow-arc ambiguity check and retains its existing gates.
    assert _shallow_arc_source_mask(centroids,np.array([0.,1.5,.25]),2.75,.0002).all()


def test_periodic_cone_preserves_real_side_hole(tmp_path):
    from mesh2step.core.types import PrimitiveFit
    from mesh2step.reconstructors.analytic_faces import _build_cone_face
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    from mesh2step.export.step_audit import audit_shape
    n,m=96,15;theta=np.arange(n)*2*np.pi/n
    h=np.linspace(0,6,m);alpha=.23;rr=2.+np.tan(alpha)*h
    verts=np.array([(r*np.cos(u),r*np.sin(u),z) for r,z in zip(rr,h) for u in theta])
    tris=[]
    for k in range(m-1):
        for i in range(n):
            if 4<=k<9 and 17<=i<24:continue
            a=k*n+i;b=k*n+(i+1)%n
            tris.extend([(a,b,b+n),(a,b+n,a+n)])
    stl=tmp_path/"cone_side_hole.stl"
    trimesh.Trimesh(verts,np.asarray(tris),process=False).export(stl)
    mesh=load_and_preprocess(stl,PipelineConfig(input_unit="mm",fill_holes=False))
    region=_region(mesh,np.arange(len(mesh.faces)))
    assert len(region.boundary_loops)==3
    fit=PrimitiveFit(-1,PrimitiveType.CONE,{"origin":np.zeros(3),"axis":np.array([0.,0.,1.]),
         "half_angle":alpha,"ref_radius":2.,"outward":True},0.,0.,1.)
    shape=_build_cone_face(region,fit,mesh,mesh.vertices)
    assert shape is not None
    qa=audit_shape(shape)
    assert qa["brep_valid"] and qa["surface_types"]=={"GeomAbs_Cone":1}
    assert sampled_patch_matches_source([shape],mesh.vertices,mesh.faces,.05,256)
