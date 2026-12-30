"""Source-indexed reference for large STL with independently open/closed components.

The groups are edge-connected source fragments, not recovered assembly
semantics. Closed positive source components may be native solids; open or
inward/zero-volume source components remain reference surfaces. The overall
result is always C, and every output occurrence must pass actual STEP readback.
"""
from __future__ import annotations
from pathlib import Path
import numpy as np
import time


def _canonical_source_triangles(vertices,faces):
    """Canonical measured triangle geometry, preserving multiplicity."""
    q=np.round(np.asarray(vertices,dtype=float)[np.asarray(faces,dtype=int)]*1.e7).astype(np.int64)
    order=np.lexsort((q[:,:,2],q[:,:,1],q[:,:,0]),axis=1)
    flat=np.take_along_axis(q,order[:,:,None],axis=1).reshape(-1,9)
    return flat[np.lexsort(tuple(flat[:,i] for i in range(8,-1,-1)))]


def _source_component_parts(input_path, mesh, cfg, min_triangles=12000):
    from ..io.mesh_loader import _weld_and_split_stl_components_fast
    from ..export.step_audit import mesh_source_metrics
    if (Path(input_path).suffix.lower()!=".stl" or mesh.is_watertight
        or getattr(mesh,"preprocess_report",{}).get("geometry_repair_applied")
        or cfg.enable_denoising or cfg.enable_spike_removal or cfg.fill_holes
        or not min_triangles<len(mesh.faces)<=60000):
        return None
    parts=_weld_and_split_stl_components_fast(Path(input_path),cfg.input_unit)
    if parts is None or not 2<=len(parts)<=100:return None
    if sum(len(f) for _,f in parts)!=len(mesh.faces):return None
    raw=np.concatenate([_canonical_source_triangles(v,f) for v,f in parts])
    raw=raw[np.lexsort(tuple(raw[:,i] for i in range(8,-1,-1)))]
    if not np.array_equal(raw,_canonical_source_triangles(mesh.vertices,mesh.faces)):
        return None
    source=[]
    for v,f in parts:
        m=mesh_source_metrics(v,f)
        q=np.asarray(v)-np.asarray(v).mean(axis=0)
        xyz=q[np.asarray(f,int)]
        signed=float(np.einsum("ij,ij->",xyz[:,0],np.cross(xyz[:,1],xyz[:,2]))/6)
        limit=max(1.e-9,float(np.linalg.norm(np.ptp(v,axis=0)))**3*1.e-15)
        # Closed zero-thickness pairs and numerical residuals are not
        # measured material volumes. Never promote them into solids.
        m["signed_source_volume_mm3"]=signed if m["watertight"] else None
        m["volume_zero_band_mm3"]=limit
        if m["watertight"] and abs(signed)<=limit:
            m["is_volume"]=False
            m["volume_mm3"]=None
        m["source_orientation_class"]=("positive_closed" if m["is_volume"] else
                "open" if not m["watertight"] else
                "zero_thickness" if abs(signed)<=limit else
                "inward_closed" if signed<0 else "unverified_closed")
        source.append(m)
    if not any(x["is_volume"] for x in source) or all(x["is_volume"] for x in source):return None
    # A mixed reference must not reinterpret enclosed negative cavities,
    # inconsistent closed winding, or zero-thickness folded duplicate
    # facets. This bounded route handles independently positive bodies
    # and genuinely open manifold fragments only. Leave other inputs
    # to the existing general reconstruction/failure path.
    if any(x["source_orientation_class"] not in ("positive_closed","open") for x in source):return None
    if any((not x["is_volume"]) and not _raw_boundary_count(f)[1] for (_,f),x in zip(parts,source)):return None
    return parts,source


def _raw_boundary_count(faces):
    f=np.asarray(faces,int);es=np.sort(np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1)
    _,n=np.unique(es,axis=0,return_counts=True)
    return int(np.sum(n==1)),bool(np.all(n<=2))


def _build_exact_component(vertices,triangles,source):
    from OCP.BRep import BRep_Builder,BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.BRepLib import BRepLib
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopoDS import TopoDS_Compound
    from ..core.occ_compat import as_shell
    from ..export.step_audit import audit_shape
    from .feature_surfaces import _build_indexed_triangle_faces,_pack_connected_reference_patches
    from .source_planar_reference import build_indexed_planar_patches
    grouped=build_indexed_planar_patches(vertices,triangles)
    if grouped is not None:
        faces,group_info=grouped
        if group_info["source_triangle_coverage"]!=len(triangles):return None
    else:
        faces=_build_indexed_triangle_faces(vertices,triangles,merge_coplanar_pairs=True)
        if faces.represented_triangles!=len(triangles):return None
        group_info={"merged_coplanar_pairs":int(faces.merged_pairs)}
    positive=source["is_volume"]
    patches=_pack_connected_reference_patches(faces,validate_native=not positive)
    if positive:
        if len(patches)!=1 or patches[0].ShapeType()!=TopAbs_SHELL or not BRep_Tool.IsClosed_s(patches[0]):return None
        shell=as_shell(patches[0]);shell.Closed(True)
        solid=BRepBuilderAPI_MakeSolid(shell).Solid()
        if not BRepLib.OrientClosedSolid_s(solid):return None
        shape=solid
    elif len(patches)==1:shape=patches[0]
    else:
        bb=BRep_Builder();shape=TopoDS_Compound();bb.MakeCompound(shape)
        for patch in patches:bb.Add(shape,patch)
    a=audit_shape(shape)
    if not a["brep_valid"] or a["invalid_faces"] or a["num_faces"]!=len(faces):return None
    if positive:
        if (not a["is_solid"] or a["num_solids"]!=1 or a["free_edges"] or
            abs(a["volume_mm3"]-source["volume_mm3"])>1e-6*source["volume_mm3"]):return None
    elif a["num_solids"]:return None
    return shape,{"mode":"exact_source_reference","source_triangle_coverage":len(triangles),
                  "native_faces":len(faces),"planar_grouping":group_info,"pre_export":a}


def build_mixed_stl_reference(input_path,mesh,cfg,output_path,*,native_attempts=False,debug=False,min_triangles=12000):
    """Experimental bounded exact grouped source reference, actual XDE audit.

    No original source objects are invented. Positive closed and other
    fragments receive separate source-index identity labels. A failed
    occurrence declines the whole transaction.
    """
    import tempfile,os
    from ..export.xde_step_writer import XdePartSpec,export_xde_step,read_xde_occurrences,audit_source_occurrence_shape
    from ..export.step_audit import audit_step,mesh_source_metrics
    t0=time.monotonic()
    def note(*a):
        if debug:print(*a,flush=True)
    raw=_source_component_parts(input_path,mesh,cfg,min_triangles)
    if raw is None:note("MIXED_DECLINE","source eligibility/geometry");return None
    parts,source=raw;specs=[];records={};tol=cfg.rms_threshold_mm
    # Bound speculative work to the most significant independent
    # positive source volumes. The other source fragments stay C.
    eligible=sorted((i for i,x in enumerate(source) if x["is_volume"] and
                     100<=len(parts[i][1])<=8000),
                    key=lambda i:len(parts[i][1]),reverse=True)[:8]
    for i,((v,f),src) in enumerate(zip(parts,source)):
        name=f"STL_Source_Component_{i+1:03d}"
        tick=time.monotonic()
        boundary,manifold=_raw_boundary_count(f)
        build_faces=f;flips=0
        if not src["watertight"] and manifold:
            # Open source surfaces have no signed enclosed material. A
            # consistent native shell may require reversing measured
            # triangle winding, not moving or filling any geometry. The
            # raw per-component identity and boundary stay unchanged.
            from ..io.mesh_loader import _build_meshdata_from_vf_fast
            normalized=_build_meshdata_from_vf_fast(v,f,cfg,weld=False)
            if (normalized is None or normalized.is_watertight or len(normalized.faces)!=len(f)
                or not np.array_equal(normalized.vertices,v)
                or not np.array_equal(_canonical_source_triangles(v,normalized.faces),_canonical_source_triangles(v,f))):
                note("MIXED_DECLINE",name,"open orientation normalization");return None
            build_faces=normalized.faces
            flips=int(np.count_nonzero(np.any(build_faces!=f,axis=1)))
        exact=_build_exact_component(v,build_faces,src)
        candidate=None
        if native_attempts and i in eligible and time.monotonic()-t0<140.:
            candidate=_try_native_component(v,f,cfg,debug=debug)
        if candidate is not None and exact is not None:
            # Prefer a measured curve/surface route only when its
            # independently screened geometry is complete and it improves
            # the source reference's native CAD face complexity.
            if candidate[1]["native_faces"]>=exact[1]["native_faces"]:
                candidate=None
        if candidate is None:candidate=exact
        if candidate is None:note("MIXED_DECLINE",name,"native shape");return None
        shape,info=candidate
        info["source_open_winding_reoriented_triangles"]=flips
        if (not src["is_volume"] and manifold and info.get("pre_export",{}).get("free_edges")!=boundary):
            note("MIXED_DECLINE",name,"preexport open boundary",info.get("pre_export",{}).get("free_edges"),boundary);return None
        records[(name,)]=(v,f,src,info,boundary,manifold)
        # This name only labels measured connectivity, not a fabricated
        # product identity or original assembly hierarchy.
        specs.append(XdePartSpec(shape,name,(.52,.63,.75) if src["is_volume"] else (.82,.71,.48)))
        note("MIXED_COMPONENT",name,len(f),src["is_volume"],info["mode"],info["native_faces"],"winding_flips",flips,round(time.monotonic()-tick,2))
        if time.monotonic()-t0>230:note("MIXED_DECLINE","build budget");return None
    path=Path(output_path);path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            alt=Path(tmp)/"source_connected_components.step"
            tick=time.monotonic();export_xde_step(specs,alt,assembly_name="STL_Source_Reference",step_schema=cfg.step_schema)
            note("MIXED_EXPORTED",alt.stat().st_size,round(time.monotonic()-tick,2))
            readback=read_xde_occurrences(alt);seen=set();matches=[]
            if len(readback)!=len(records):note("MIXED_DECLINE","readback group count",len(readback),len(records));return None
            for key,shape in readback:
                if key not in records or key in seen:note("MIXED_DECLINE","unexpected group",key);return None
                seen.add(key);v,f,src,info,boundary,manifold=records[key]
                tick=time.monotonic()
                row=audit_source_occurrence_shape(shape,v,f,tol,require_positive_volume=src["is_volume"])
                if (not row.get("verified") or row.get("num_faces")!=info["native_faces"]
                     or row.get("invalid_faces") or (src["is_volume"] and (row.get("num_solids")!=1 or row.get("free_edges")))
                     or (not src["is_volume"] and (row.get("num_solids") or (manifold and row.get("free_edges")!=boundary)))):
                    note("MIXED_DECLINE","group audit",key,row,boundary,manifold);return None
                row.update({"source_orientation_class":src["source_orientation_class"],
                            "source_signed_boundary_volume_mm3":src["signed_source_volume_mm3"],
                            "source_label":key[0],"source_triangles":len(f),"source_boundary_edges":boundary,
                            "source_manifold_edges":manifold,"source_mode":info["mode"],
                            "covered_triangles":info["source_triangle_coverage"],
                            "exact_source_reference_triangles":len(f) if info["mode"]=="exact_source_reference" else 0,
                            "native_candidate_evidence":info.get("native_chart_evidence"),
                            "source_open_winding_reoriented_triangles":info["source_open_winding_reoriented_triangles"]})
                matches.append(row)
                note("MIXED_READBACK",key[0],row["num_solids"],row["num_faces"],row["free_edges"],max(row["mesh_to_step_max_mm"],row["step_to_mesh_max_mm"]),round(time.monotonic()-tick,2))
            from OCP.BRep import BRep_Builder
            from OCP.TopoDS import TopoDS_Compound
            from ..export.step_audit import audit_shape
            bb=BRep_Builder();readback_compound=TopoDS_Compound();bb.MakeCompound(readback_compound)
            for _,shape in readback:bb.Add(readback_compound,shape)
            a=audit_shape(readback_compound)
            if not a["brep_valid"] or a["invalid_faces"] or a["num_faces"]!=sum(x["num_faces"] for x in matches):
                note("MIXED_DECLINE","whole file topology",a);return None
            a["quality_grade"]="C"
            a["quality_reasons"]=["source-indexed connected fragment reference; open/negative source pieces are not recovered solids; not native assembly success"]
            a["mixed_source_reference"]={"source_components":len(parts),"verified_components":len(matches),
                "source_triangle_coverage":sum(x["covered_triangles"] for x in matches),
                "exact_source_reference_triangles":sum(x["exact_source_reference_triangles"] for x in matches),
                "native_component_count":sum(x["source_mode"]!="exact_source_reference" for x in matches),
                "original_hierarchy_claimed":False,"source_model_repaired":False,"components":matches}
            a["deviation"]={"method":"independent actual XDE source-component bidirectional sampled gate; no continuous Hausdorff claim",
                "mesh_to_step":{"max_mm":max(x["mesh_to_step_max_mm"] for x in matches),
                    "rms_mm":float(np.sqrt(sum(x["mesh_to_step_rms_mm"]**2*x["mesh_to_step_samples"] for x in matches)/sum(x["mesh_to_step_samples"] for x in matches)))},
                "step_to_mesh":{"max_mm":max(x["step_to_mesh_max_mm"] for x in matches),
                    "rms_mm":float(np.sqrt(sum(x["step_to_mesh_rms_mm"]**2*x["step_to_mesh_samples"] for x in matches)/sum(x["step_to_mesh_samples"] for x in matches)))},
                "brep_tessellation_deflection_mm":max(x["tessellation_deflection_mm"] for x in matches),
                "bbox_max_difference_mm":max(x["bbox_max_error_mm"] for x in matches)}
            os.replace(alt,path)
            return a
    except Exception as exc:
        note("MIXED_DECLINE","export/readback",repr(exc));return None


def _try_native_component(v,f,cfg,debug=False):
    """Try measured shared native charts on an independently positive source."""
    from ..io.mesh_loader import _build_meshdata_from_vf_fast
    from ..geometry.segmentation import segment_mesh
    from ..geometry.fitting import fit_region_primitive
    from ..geometry.region_refinement import refine_automatic_regions
    from ..core.types import PrimitiveType
    from .source_analytic_charts import build_analytic_charts
    from ..export.xde_step_writer import audit_source_occurrence_shape
    try:
        m=_build_meshdata_from_vf_fast(v,f,cfg,weld=False)
        if m is None or not m.is_watertight:return None
        rs,*_=segment_mesh(m,cfg)
        if len(rs)>120:return None
        fits={r.region_id:fit_region_primitive(m,r,cfg) for r in rs}
        for fit in fits.values():
            if cfg.enable_freeform_fallback and fit.rms_error>cfg.rms_threshold_mm*1.5:fit.ptype=PrimitiveType.FREEFORM
        rs,fits,*_=refine_automatic_regions(m,rs,fits,cfg)
        # Preserve the per-source measured analytic priority; fallback to
        # exact source reference if an unsupported region would demand a
        # large or unbounded fit. Complete native fits only on this path.
        x=build_analytic_charts(m,rs,fits,tol=cfg.rms_threshold_mm*.7,return_evidence=True)
        mode="measured_native_candidate"
        if x is None and len(f)<=1500:
            # For small independently positive source fragments, attempt
            # the regular analytic/curve path before exact facets. There
            # is no inferred hierarchy and no source hole filling.
            from dataclasses import replace
            from .brep_builder import reconstruct_brep
            from ..geometry.regularization import regularize_primitives
            local=replace(cfg,input_unit="mm",enable_compound_split=False,
                          auto_split_positive_stl=False,step_export_style="single_solid")
            if local.enable_regularization:regularize_primitives(m,rs,fits,local)
            shape,brep=reconstruct_brep(m,rs,fits,local)
            warns=list(brep.get("warnings",[]))
            if any(str(w).startswith(("REGION_UNREPRESENTED","FACETED_INCOMPLETE","FACETED_REDUCED")) for w in warns):return None
            from ..export.step_audit import audit_shape
            a=audit_shape(shape)
            if not any(k!="GeomAbs_Plane" for k in a["surface_types"]):return None
            e={"native_faces":a["num_faces"],"surface_types":a["surface_types"],"warnings":warns,
               "source_regions":len(rs),"prioritized_regular_analytic_pass":True}
            x=(shape,e)
            mode="native_mixed_reference_candidate"
        if x is None:return None
        shape,e=x
        check=audit_source_occurrence_shape(shape,v,f,cfg.rms_threshold_mm)
        if not check.get("verified") or check.get("num_solids")!=1 or check.get("free_edges"):return None
        return shape,{"mode":mode,"source_triangle_coverage":len(f),
                      "native_faces":e["native_faces"],"native_chart_evidence":e}
    except Exception as exc:
        if debug:print("NATIVE_COMPONENT_DECLINE",repr(exc),flush=True)
        return None
