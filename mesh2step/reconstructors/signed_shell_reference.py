"""Last-resort exact source shell reference for ambiguous closed STL soups.

This route never infers material, fills holes, changes source coordinates,
or promotes a shell to A/B. The real STEP must retain every signed source
shell independently before replacing a failed diagnostic output.
"""
from __future__ import annotations
import numpy as np

def _prove_positive_source_winding(vertices,faces):
    """Repair only a small, strictly supported raw winding inconsistency.

    A closed positive shell may have a few reversed triangles. Preserve
    all original coordinates and unordered triangle identity; use the
    orientation supported by at least 99% of raw triangles AND 99.9% of
    raw area. A consistently inward shell is never inverted here.
    """
    from .void_shells import oriented_source_shells
    from ..io.mesh_loader import _fix_winding_manifold
    v=np.asarray(vertices,float);f=np.asarray(faces,np.int64)
    shells=oriented_source_shells(v,f)
    if len(shells)==1:
        return (f,None) if shells[0]["volume"]>0 else None
    if not len(f) or not np.isfinite(v).all():return None
    a=np.r_[f[:,0],f[:,1],f[:,2]];b=np.r_[f[:,1],f[:,2],f[:,0]]
    keys=np.minimum(a,b)*(len(v)+1)+np.maximum(a,b)
    order=np.argsort(keys,kind="stable")
    starts=np.r_[0,np.flatnonzero(np.diff(keys[order]))+1,len(order)]
    if not np.all(np.diff(starts)==2):return None
    one,two=order[starts[:-1]],order[starts[:-1]+1]
    fixed,mask,ok=_fix_winding_manifold(f,one%len(f),two%len(f),(a[one]<b[one])==(a[two]<b[two]))
    if not ok or mask is None:return None
    tri=v[f]-v.mean(0);area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)/2
    if not np.isfinite(area).all() or area.sum()<=0:return None
    # BFS root parity is arbitrary; choose the raw-area majority winding,
    # not the sign of a guessed cavity.
    if area[mask].sum()>area.sum()*.5:
        mask=~mask;fixed=fixed[:,[0,2,1]]
    ratio=float(area[mask].sum()/area.sum())
    if mask.mean()>.01 or ratio>.001:return None
    shells=oriented_source_shells(v,fixed)
    if len(shells)!=1 or shells[0]["volume"]<=0:return None
    volume=float(shells[0]["volume"])
    signed=float(np.einsum("ij,ij->",tri[:,0],np.cross(tri[:,1],tri[:,2]))/6)
    if signed<=0 or abs(signed-volume)/volume>.001:return None
    if not np.array_equal(np.sort(f,axis=1),np.sort(fixed,axis=1)):return None
    return fixed,{"source_triangles":len(f),"reoriented_source_triangles":int(mask.sum()),
        "reoriented_source_area_ratio":ratio,"raw_signed_volume_mm3":signed,
        "consistent_signed_volume_mm3":volume,"source_coordinates_unchanged":True}


def build_signed_source_shell_reference(input_path,mesh,cfg,output_path,prior,debug=False,*,_min_triangles=12000):
    from pathlib import Path
    import os,tempfile,time
    from types import SimpleNamespace
    from ..io.mesh_loader import _weld_and_split_stl_components_fast
    from .mixed_source_reference import _canonical_source_triangles
    from .void_shells import oriented_source_shells
    from .source_planar_reference import build_indexed_planar_patches,_planar_source_groups
    from .feature_surfaces import _build_indexed_triangle_faces,_pack_connected_reference_patches
    from ..export.step_audit import audit_shape,audit_delivery,read_step_shape,_shape_map,_map_items,_component_surface_witnesses,_surface_distances
    from ..export.step_exporter import export_step
    from ..geometry.brep_sampling import _extract_brep_triangulation
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.GProp import GProp_GProps
    from OCP.BRepGProp import BRepGProp
    if (prior.get("quality_grade")!="F" or Path(input_path).suffix.lower()!=".stl"
        or not _min_triangles<=len(mesh.faces)<=30000 or not mesh.is_watertight
        or not cfg.auto_split_positive_stl or cfg.step_export_style!="single_solid"
        or cfg.safe_mode or cfg.enable_denoising or cfg.fill_holes or cfg.enable_spike_removal
        or (mesh.preprocess_report or {}).get("geometry_repair_applied")):
        return None
    t0=time.monotonic();tol=float(cfg.rms_threshold_mm)
    if not np.isfinite(tol) or tol<=0:return None
    try:
        raw=_weld_and_split_stl_components_fast(Path(input_path),cfg.input_unit)
        if raw is None or not 2<=len(raw)<=40 or sum(len(f) for _,f in raw)!=len(mesh.faces):return None
        coords=np.concatenate([_canonical_source_triangles(v,f) for v,f in raw])
        coords=coords[np.lexsort(tuple(coords[:,i] for i in range(8,-1,-1)))]
        if not np.array_equal(coords,_canonical_source_triangles(mesh.vertices,mesh.faces)):return None
        parts=[];has_ambiguity=False;vv=[];ff=[];off=0
        for i,(v,f) in enumerate(raw):
            ss=oriented_source_shells(v,f);orientation=None
            if len(ss)!=1:
                repair=_prove_positive_source_winding(v,f)
                if repair is None:return None
                f,orientation=repair;ss=oriented_source_shells(v,f)
            if len(ss)!=1:return None
            signed=float(ss[0]["volume"]);has_ambiguity|=signed<0 or orientation is not None
            vv.append(v);ff.append(f+off);off+=len(v)
            parts.append((v,f,signed,orientation))
        if not has_ambiguity:return None # ordinary positive assemblies use the normal route
        reference=TopoDS_Compound();builder=BRep_Builder();builder.MakeCompound(reference)
        source_proofs=[]
        for i,(v,f,signed,orientation) in enumerate(parts):
            groups=_planar_source_groups(v,f,1.e-5)
            result=build_indexed_planar_patches(v,f,_groups=groups) if len(groups)<len(f)*.95 else None
            if result is not None:
                fs,e=result
                if e["source_triangle_coverage"]!=len(f):return None
            else:
                fs=_build_indexed_triangle_faces(v,f)
                if fs.represented_triangles!=len(f):return None
                e={"source_triangle_coverage":len(f),"native_faces":len(fs),"reference_only":True}
            shapes=_pack_connected_reference_patches(fs,validate_native=True)
            if len(shapes)!=1 or shapes[0].ShapeType()!=TopAbs_SHELL:return None
            sh=shapes[0];a=audit_shape(sh)
            if not a["brep_valid"] or a["num_shells"]!=1 or a["num_solids"] or a["free_edges"] or a["invalid_faces"] or a["num_faces"]!=len(fs):return None
            gp=GProp_GProps();BRepGProp.VolumeProperties_s(sh,gp,True);actual=float(gp.Mass())
            if abs(actual-signed)>max(1.e-7,abs(signed)*1.e-6):return None
            builder.Add(reference,sh)
            source_proofs.append({"source_index":i,"signed_source_volume_mm3":signed,"preexport_signed_volume_mm3":actual,
                "source_winding_proof":orientation,"source_faces":len(f),"exact_source_geometry":e,"preexport":a})
        out=Path(output_path);out.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as folder:
            alt=Path(folder)/"signed_source_shells.step"
            export_step(reference,alt,use_xde=False,step_schema=cfg.step_schema)
            shape=read_step_shape(alt);a=audit_shape(shape)
            if not a["brep_valid"] or a["num_solids"] or a["num_shells"]!=len(parts) or a["free_edges"] or a["invalid_faces"] or a["nonmanifold_edges"]:return None
            targets=list(_map_items(_shape_map(shape,TopAbs_SHELL)))
            records=[]
            for sh in targets:
                q=audit_shape(sh);gp=GProp_GProps();BRepGProp.VolumeProperties_s(sh,gp,True)
                records.append((sh,q,float(gp.Mass())))
            unused=set(range(len(records)));matches=[]
            for i,(v,f,signed,_) in enumerate(parts):
                box=np.r_[v.min(0),v.max(0)]
                opts=[j for j in unused if np.max(np.abs(np.asarray(records[j][1]["bbox_mm"])-box))<=tol
                    and abs(records[j][2]-signed)<=max(1.e-7,abs(signed)*.001)]
                if len(opts)!=1:return None
                j=opts[0];sh,q,sg=records[j];unused.remove(j)
                if not q["brep_valid"] or q["num_solids"] or q["num_faces"]!=source_proofs[i]["preexport"]["num_faces"] or q["free_edges"] or q["invalid_faces"]:return None
                d=min(.005,tol/10)
                w,g=_extract_brep_triangulation(sh,linear_deflection=d,angular_deflection=.12)
                if not len(g):return None
                fwd=_surface_distances(_component_surface_witnesses(v,f,count=256),w,g)
                rev=_surface_distances(_component_surface_witnesses(w,g,count=256),v,f)
                err=max(float(fwd.max()),float(rev.max()))
                if not np.isfinite(err) or err+d>tol:return None
                matches.append({"source_index":i,"readback_shell_index":j,"readback_signed_volume_mm3":sg,
                    "same_face_count":True,"max_bidirectional_sample_mm":err,"deflection_mm":d,
                    "mesh_to_step_samples":len(fwd),"step_to_mesh_samples":len(rev),"actual":q})
            if unused or len(matches)!=len(parts) or sum(x["source_faces"] for x in source_proofs)!=len(mesh.faces):return None
            audit=audit_delivery(alt,SimpleNamespace(vertices=np.concatenate(vv),faces=np.concatenate(ff)),tol)
            d=audit.get("deviation",{})
            combined=max(d.get(z,{}).get("max_mm",np.inf) for z in ("mesh_to_step","step_to_mesh"))+d.get("brep_tessellation_deflection_mm",np.inf)+d.get("source_topology_conformance_allowance_mm",0)
            if (not np.isfinite(combined) or combined>tol or d.get("bbox_max_difference_mm",np.inf)>tol
                or audit.get("num_solids")!=0 or audit.get("num_shells")!=len(parts)
                or audit.get("num_faces")!=a["num_faces"] or not audit.get("brep_valid") or audit.get("free_edges") or audit.get("invalid_faces")):return None
            audit["quality_grade"]="C"
            audit["source_signed_shell_reference"]={"source_triangle_coverage":len(mesh.faces),"source_shells":len(parts),
                "actual_shells":len(targets),"reference_only":True,"source_coordinates_unchanged":True,
                "source_proofs":source_proofs,"independent_step_shell_identity":matches,
                "combined_error_mm":combined,"elapsed_sec":time.monotonic()-t0}
            audit["initial_failed_conversion"]={k:prior.get(k) for k in ("quality_grade","num_faces","num_solids","free_edges","invalid_faces","quality_reasons")}
            audit.setdefault("quality_reasons",[]).append("exact ambiguous signed source shell reference; no material solid or analytic recovery inferred")
            os.replace(alt,out)
            return audit
    except Exception as exc:
        if debug:print("SIGNED_SOURCE_REFERENCE_DECLINED",type(exc).__name__,str(exc),flush=True)
        return None
