"""Shared, bounded recovery of unsafe delivered STEP geometry."""
from __future__ import annotations
from pathlib import Path
import numpy as np
from .step_audit import audit_delivery


def gross_source_mismatch(delivery, tolerance_mm, warnings=()):
    """Identify unsafe visual/reference geometry, not an A/B grade rule.

    Strict A/B already requires the configured tolerance. This stronger
    rejection triggers source-preserving recovery for larger observable
    shape errors, missing regions, or large closed-body volume errors.
    """
    if not delivery.get("brep_valid"):
        return True
    if delivery.get("source_reference_component_identity",{}).get("gross_geometry_mismatch"):
        return True
    if any(str(w).startswith(("REGION_UNREPRESENTED","FACETED_INCOMPLETE")) for w in warnings):
        return True
    d=delivery.get("deviation",{})
    # Distinguish a limited local source approximation (still C, never
    # strict A/B) from gross shape errors that require reference rescue.
    # Use a tighter cutoff on broad errors/extrema than on a single
    # sampled witness. No threshold here changes the A/B quality gate.
    measures=[(d.get("bbox_max_difference_mm"),2.)]
    for direction in ("mesh_to_step","step_to_mesh"):
        m=d.get(direction,{})
        measures.extend([(m.get("max_mm"),4.),(m.get("p95_mm"),2.)])
    # Conversion recovery always has a source mesh. A missing measurement
    # (including an unmeshed STEP face) is unsafe, not evidence of zero error.
    if any(x is None or not np.isfinite(x) or x>factor*tolerance_mm
           for x,factor in measures):
        return True
    vol=d.get("volume_relative_difference")
    return bool(delivery.get("is_solid") and vol is not None and vol>.05)



def try_precision_partial_sew(output_step, mesh, cfg, delivery):
    """Reversible, bounded topology-only alternate for a verified open dense part.

    Keep the original file unless every native face survives, the resulting
    STEP is independently valid and source geometry still meets tolerance.
    At most three invalid sewn faces may be restored from their uniquely
    matching original faces; no missing geometry is invented.
    """
    from OCP.BRep import BRep_Builder
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy,BRepBuilderAPI_Sewing
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepLib import BRepLib
    from OCP.ShapeFix import ShapeFix_Shape
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound
    from ..core.occ_compat import as_face
    from ..reconstructors.feature_surfaces import _pack_connected_reference_patches
    from .step_audit import audit_shape,read_step_shape
    from .step_exporter import export_step
    import os,tempfile
    d=delivery.get("deviation",{})
    count=delivery.get("num_faces",0)
    tol=float(cfg.rms_threshold_mm)
    def fidelity(a):
        e=a.get("deviation",{})
        worst=max(e.get("mesh_to_step",{}).get("max_mm",float("inf")),
                  e.get("step_to_mesh",{}).get("max_mm",float("inf")))
        return (np.isfinite(worst) and worst+e.get("brep_tessellation_deflection_mm",float("inf"))<=tol
                and e.get("bbox_max_difference_mm",float("inf"))<=tol)
    if (cfg.safe_mode or cfg.step_export_style!="single_solid" or delivery.get("quality_grade")!="C"
            or not delivery.get("brep_valid") or delivery.get("is_solid")
            or not 10000<=len(mesh.faces)<=150000 or getattr(mesh,"bbox_diag",float("inf"))>100.
            or not 12<=count<=150 or delivery.get("num_edges",0)>10000 or delivery.get("free_edges",0)<200
            or d.get("source_connected_components")!=1 or not d.get("source_watertight")
            or (getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied")
            or delivery.get("triangular_planar_faces",0)>.10*count
            or delivery.get("surface_types",{}).get("GeomAbs_BSplineSurface")
            or not fidelity(delivery)):
        return None
    # A larger sewing allowance may collapse legitimate tiny trim faces
    # which were present and valid before sewing. A tighter, bounded
    # alternative is allowed only after the normal pass fails independent
    # native readback. Never enlarge the source geometry tolerance.
    def try_at_precision(precision):
        def faces(s):
            e=TopExp_Explorer(s,TopAbs_FACE);r=[]
            while e.More():r.append(as_face(e.Current()));e.Next()
            return r
        try:
            original=faces(read_step_shape(output_step))
            if len(original)!=count:return None
            sw=BRepBuilderAPI_Sewing(precision)
            sw.SetMinTolerance(min(precision/20,1e-4));sw.SetMaxTolerance(precision)
            for f in original:sw.Add(BRepBuilderAPI_Copy(f,True,False).Shape())
            sw.Perform();sew=sw.SewedShape()
            if not BRepCheck_Analyzer(sew).IsValid():
                fixer=ShapeFix_Shape(sew);fixer.SetPrecision(precision)
                fixer.SetMinTolerance(min(precision/20,1e-4));fixer.SetMaxTolerance(precision)
                fixer.Perform();sew=fixer.Shape();BRepLib.SameParameter_s(sew,precision,True)
            new=faces(sew)
            if len(new)!=count:return None
            native=BRepCheck_Analyzer(sew)
            invalid=[i for i,f in enumerate(new) if not native.IsValid(f)]
            if len(invalid)>3:return None
            if invalid:
                used=set()
                from OCP.Bnd import Bnd_Box
                from OCP.BRepBndLib import BRepBndLib
                from OCP.BRepGProp import BRepGProp
                from OCP.GProp import GProp_GProps
                from ..core.occ_compat import bbox_bounds
                # Only measure original faces of the matching native surface
                # type; no redundant BRepCheck on every face of a known-valid
                # original STEP. The complete candidate is still audited.
                cache={}
                types=[BRepAdaptor_Surface(g).GetType() for g in original]
                def metrics(f):
                    box=Bnd_Box();BRepBndLib.AddOptimal_s(f,box,False,False)
                    p=GProp_GProps();BRepGProp.SurfaceProperties_s(f,p)
                    return np.asarray(bbox_bounds(box)),float(p.Mass())
                for i in invalid:
                    f=new[i];bounds,area=metrics(f);kind=BRepAdaptor_Surface(f).GetType();opts=[]
                    for j,g in enumerate(original):
                        if j in used or types[j]!=kind:continue
                        if j not in cache:cache[j]=metrics(g)
                        other_bounds,other_area=cache[j]
                        box=float(np.max(np.abs(other_bounds-bounds)))
                        if box<10*precision and abs(other_area-area)<.01*other_area:
                            opts.append(j)
                    if len(opts)!=1:return None
                    j=opts[0];used.add(j);new[i]=original[j]
                bb=BRep_Builder();comp=TopoDS_Compound();bb.MakeCompound(comp)
                for patch in _pack_connected_reference_patches(new):bb.Add(comp,patch)
                sew=comp
            a=audit_shape(sew)
            if (not a["brep_valid"] or a["num_faces"]!=count or a["nonmanifold_edges"]
                    or a["free_edges"]>=delivery["free_edges"] or a["surface_types"]!=delivery["surface_types"]):
                return None
            with tempfile.TemporaryDirectory(dir=Path(output_step).parent) as tmp:
                path=Path(tmp)/"precision_reference.step"
                export_step(sew,path,use_xde=False,step_schema=cfg.step_schema)
                q=audit_delivery(path,mesh,tol)
                restored_evidence={}
                if (q.get("brep_valid") and q.get("num_faces")==count
                        and not q.get("nonmanifold_edges") and q.get("free_edges",float("inf"))<delivery["free_edges"]
                        and q.get("surface_types")==delivery["surface_types"]
                        and any("tessellation missing a face" in reason for reason in q.get("quality_reasons",[]))):
                    from .reference_face_repair import recover_missing_native_faces
                    repaired=recover_missing_native_faces(path,original,precision)
                    if repaired is not None:
                        restored,evidence=repaired
                        path=Path(tmp)/"precision_restored_reference.step"
                        export_step(restored,path,use_xde=False,step_schema=cfg.step_schema)
                        q=audit_delivery(path,mesh,tol)
                        restored_evidence=evidence
                if (q.get("brep_valid") and q.get("num_faces")==count and not q.get("nonmanifold_edges")
                        and q.get("surface_types")==delivery["surface_types"]
                        and q.get("free_edges",float("inf"))<delivery["free_edges"]
                        and fidelity(q)):
                    os.replace(path,output_step)
                    q["precision_partial_sew"]={"precision_mm":precision,"restored_original_faces":len(invalid),
                        "initial_free_edges":delivery["free_edges"],"final_free_edges":q["free_edges"],
                        "initial_quality_grade":delivery["quality_grade"],**restored_evidence}
                    return q
        except Exception:
            return None
        return None

    for precision in dict.fromkeys((min(.001,tol*.02),min(.0001,tol*.002))):
        if precision<=1e-6:continue
        result=try_at_precision(precision)
        if result is not None:return result
    return None


def try_precision_plane_cylinder_closure(output_step, mesh, cfg, delivery):
    """Only replace a verified open source with a re-read valid native solid."""
    from ..reconstructors.shared_edge import try_source_plane_cylinder_residual_repair
    from .step_audit import read_step_shape
    from .step_exporter import export_step
    import os,tempfile
    d=delivery.get("deviation",{})
    tol=float(cfg.rms_threshold_mm)
    def fidelity(a):
        e=a.get("deviation",{})
        worst=max(e.get("mesh_to_step",{}).get("max_mm",float("inf")),
                  e.get("step_to_mesh",{}).get("max_mm",float("inf")))
        return (np.isfinite(worst) and worst+e.get("brep_tessellation_deflection_mm",float("inf"))<=tol
                and e.get("bbox_max_difference_mm",float("inf"))<=tol)
    if (cfg.safe_mode or cfg.step_export_style!="single_solid" or delivery.get("quality_grade")!="C"
            or not delivery.get("brep_valid") or delivery.get("is_solid")
            or not 0<delivery.get("free_edges",0)<=24
            or not 10000<=len(mesh.faces)<=350000 or delivery.get("num_faces",0)>150
            or delivery.get("analytic_area_ratio",0)<.9
            or delivery.get("invalid_faces") or delivery.get("nonmanifold_edges")
            or not d.get("source_watertight") or d.get("source_connected_components")!=1
            or (getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied")
            or not fidelity(delivery)):
        return None
    try:
        repaired=try_source_plane_cylinder_residual_repair(read_step_shape(output_step),mesh,cfg)
        if repaired is None:return None
        shape,evidence=repaired
        with tempfile.TemporaryDirectory(dir=output_step.parent) as folder:
            temp=Path(folder)/"plane_cylinder_intersection.step"
            export_step(shape,temp,export_style="single_solid",step_schema=cfg.step_schema)
            final=audit_delivery(temp,mesh,tol)
            if (not final.get("is_solid") or final.get("num_solids")!=1
                    or final.get("free_edges") or final.get("invalid_faces")
                    or final.get("num_faces")!=delivery.get("num_faces")
                    or final.get("surface_types")!=delivery.get("surface_types")
                    or final.get("quality_grade") not in ("A","B") or not fidelity(final)
                    or final["deviation"].get("volume_relative_difference",float("inf"))>.01):
                return None
            os.replace(temp,output_step)
            final["precision_plane_cylinder_closure"]=evidence
            return final
    except Exception:
        return None


def try_verified_meridian_solid(output_step,mesh,cfg,delivery,warnings):
    """One bounded native sew of source-derived rotational profiles.

    Only a fully re-read material solid may replace the already verified
    open reference. No filled boundary, ShapeFix or progressive sewing
    tolerance is used. All represented native faces and surface types
    must survive the transaction.
    """
    import os,tempfile
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy,BRepBuilderAPI_Sewing,BRepBuilderAPI_MakeSolid
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepLib import BRepLib
    from OCP.TopAbs import TopAbs_FACE,TopAbs_SHELL
    from ..core.occ_compat import as_face,as_shell
    from .step_audit import audit_shape,read_step_shape,_shape_map,_map_items
    from .step_exporter import export_step
    tol=float(cfg.rms_threshold_mm);d=delivery.get("deviation",{})
    precision=min(.001,tol*.02,float(cfg.sewing_tolerance_mm))
    def fidelity(a):
        e=a.get("deviation",{})
        worst=max(e.get("mesh_to_step",{}).get("max_mm",float("inf")),
                  e.get("step_to_mesh",{}).get("max_mm",float("inf")))
        return (np.isfinite(worst) and worst+e.get("brep_tessellation_deflection_mm",float("inf"))<=tol
                and e.get("bbox_max_difference_mm",float("inf"))<=tol)
    raw_precision=any(str(w).startswith("SOURCE_PRECISION_NATIVE_RAW:") for w in warnings)
    free_limit=4000 if raw_precision else 500
    component_count=d.get("source_connected_components",0)
    if (cfg.safe_mode or cfg.step_export_style!="single_solid" or precision<=1e-6
            or not any(str(w).startswith("SOURCE_MEASURED_MERIDIAN:") for w in warnings)
            or any(str(w).startswith(("FACETED_REFERENCE","FACETED_REDUCED","FACETED_INCOMPLETE","REGION_UNREPRESENTED")) for w in warnings)
            or delivery.get("quality_grade")!="C" or not delivery.get("brep_valid") or delivery.get("is_solid")
            or not 0<delivery.get("free_edges",0)<=free_limit or delivery.get("num_faces",0)>150
            or delivery.get("num_edges",0)>8000 or delivery.get("invalid_faces") or delivery.get("nonmanifold_edges")
            or not d.get("source_watertight") or not 1<=component_count<=8
            or (getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied")
            or not fidelity(delivery)):
        return None
    try:
        # Multiple closed source components are admissible only for the
        # explicit one-positive, inward-oriented-cavity case. Never
        # interpret separate positive source objects as voids.
        if component_count>1:
            from ..reconstructors.void_shells import oriented_source_shells,assemble_source_voids
            source=oriented_source_shells(mesh.vertices,mesh.faces)
            if len(source)!=component_count or sum(x["volume"]>0 for x in source)!=1:
                return None
        shape=BRepBuilderAPI_Copy(read_step_shape(output_step),True,False).Shape()
        faces=[as_face(f) for f in _map_items(_shape_map(shape,TopAbs_FACE))]
        if len(faces)!=delivery["num_faces"]:return None
        sw=BRepBuilderAPI_Sewing(precision);sw.SetMinTolerance(1e-7);sw.SetMaxTolerance(precision)
        for f in faces:sw.Add(f)
        sw.Perform();sewn=sw.SewedShape()
        a=audit_shape(sewn)
        if (not a["brep_valid"] or a["free_edges"] or a["invalid_faces"] or a["nonmanifold_edges"]
                or a["num_faces"]!=delivery["num_faces"] or a["surface_types"]!=delivery["surface_types"]):return None
        shells=list(_map_items(_shape_map(sewn,TopAbs_SHELL)))
        if len(shells)!=component_count:return None
        solids=[]
        for shell in shells:
            mk=BRepBuilderAPI_MakeSolid(as_shell(shell))
            if not mk.IsDone():return None
            solid=mk.Solid()
            if not BRepLib.OrientClosedSolid_s(solid) or not BRepCheck_Analyzer(solid).IsValid():return None
            solids.append(solid)
        solid=solids[0] if component_count==1 else assemble_source_voids(solids,mesh,tol)
        if solid is None:return None
        with tempfile.TemporaryDirectory(dir=Path(output_step).parent) as folder:
            tmp=Path(folder)/"measured_meridian_closed.step"
            export_step(solid,tmp,export_style="single_solid",step_schema=cfg.step_schema)
            final=audit_delivery(tmp,mesh,tol)
            if (final.get("quality_grade") not in ("A","B") or not final.get("is_solid")
                    or final.get("num_solids")!=1 or final.get("free_edges") or final.get("invalid_faces")
                    or final.get("nonmanifold_edges") or final.get("num_faces")!=a["num_faces"]
                    or final.get("surface_types")!=a["surface_types"] or not fidelity(final)
                    or (component_count>1 and not final.get("source_shell_identity"))
                    or final.get("deviation",{}).get("volume_relative_difference",float("inf"))>.01):
                return None
            os.replace(tmp,output_step)
            final["verified_meridian_sew"]={"precision_mm":precision,"initial_free_edges":delivery["free_edges"],
                                            "final_free_edges":0,"preserved_native_faces":a["num_faces"],
                                            "source_void_shells":component_count-1}
            return final
    except Exception:
        return None


def recover_source_reference(output_step,mesh,cfg,delivery,warnings,freeform_fraction=0.,*,allow_recovery=True):
    """Return the independently audited best safe reference or mark diagnostic F.

    This final readback gate is shared by the CLI and the interactive worker;
    it never upgrades a mixed/faceted reference to a solid delivery grade.
    """
    from .step_exporter import export_step
    output_step=Path(output_step)
    # On small predominantly difficult/freeform meshes, try source-chart
    # B-splines before the exact triangle-only last resort. The alternate
    # file is committed only after a complete independent readback; mixed
    # curves and facets are explicitly reference grade C.
    reference_needed = gross_source_mismatch(delivery,cfg.rms_threshold_mm,warnings)
    repaired=bool((getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied"))
    verification_mesh=mesh
    if repaired:
        # Explicit scan repair intentionally changes defects/noise. Retain
        # the original raw deviation report and manually-review grade C,
        # but judge a rescue against the *post-repair* source as well.
        # Large difference to a removed documented spike is not a reason
        # to overwrite an otherwise accurate repaired analytic solid.
        from types import SimpleNamespace
        verification_mesh=SimpleNamespace(vertices=mesh.vertices,faces=mesh.faces)
        if reference_needed and delivery.get("brep_valid"):
            post=audit_delivery(output_step,verification_mesh,cfg.rms_threshold_mm)
            delivery["post_repair_deviation"]=post.get("deviation",{})
            delivery["post_repair_quality_grade"]=post["quality_grade"]
            reference_needed=gross_source_mismatch(post,cfg.rms_threshold_mm,warnings)
    def audit_candidate(path):
        raw=audit_delivery(path,mesh,cfg.rms_threshold_mm)
        measured=raw.get("deviation",{})
        if repaired:
            post=audit_delivery(path,verification_mesh,cfg.rms_threshold_mm)
            measured=post.get("deviation",{})
            raw["post_repair_deviation"]=measured
            raw["post_repair_quality_grade"]=post["quality_grade"]
        return raw,measured
    reference_accepted = False
    if (allow_recovery and reference_needed and not cfg.safe_mode and 500<=len(mesh.faces)<=5000
            and freeform_fraction>=.20 and cfg.step_export_style=="single_solid"):
        import os,tempfile
        from ..reconstructors.organic_surface import build_bounded_source_surface_reference
        try:
            hybrid=build_bounded_source_surface_reference(mesh,cfg)
            if hybrid is not None:
                ref_shape,info=hybrid
                with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                    reference=Path(root)/"source_spline_reference.step"
                    export_step(ref_shape,reference,use_xde=False,step_schema=cfg.step_schema)
                    candidate,err=audit_candidate(reference)
                    worst=max(err.get("mesh_to_step",{}).get("max_mm",float("inf")),
                              err.get("step_to_mesh",{}).get("max_mm",float("inf")))
                    if (candidate.get("brep_valid") and
                            candidate.get("surface_types",{}).get("GeomAbs_BSplineSurface",0)==info["spline_faces"]
                            and candidate.get("num_faces")==info["spline_faces"]+info["exact_faceted_triangles"]
                            and worst+err.get("brep_tessellation_deflection_mm",float("inf"))<=cfg.rms_threshold_mm
                            and err.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm):
                        initial=delivery
                        os.replace(reference,output_step)
                        delivery=candidate
                        delivery["initial_invalid_readback"]=initial
                        delivery["source_surface_reference"]=info
                        reference_accepted=True
                        delivery["source_reference_recovery"]=True
                        delivery["quality_grade"]="C"
                        warnings.append(
                            "FACETED_REFERENCE: source-supported B-spline charts with remaining exact source triangles; reference only.")
        except Exception as exc:
            warnings.append("Source spline reference rescue declined: "+str(exc))
    # The direct CLI also needs a bounded final-readback rescue, not
    # just the GUI's isolated three-tier worker. An exact source reference
    # is preferable to returning a corrupt file as a successful model.
    # A mostly triangular OPEN reference adds little usable CAD surface.
    # In single-solid mode, if the unmodified source is demonstrably
    # one closed volume, prefer its exact *closed faceted* alternative.
    # Do not replace meaningful analytic/spline or already closed results.
    # If this optional topology-only recovery fails, the original safe
    # reference remains C; grossly incorrect shapes still fail below.
    d=delivery.get("deviation",{})
    optional_closed_reference=(
        not reference_needed and not repaired and not cfg.safe_mode
        and cfg.step_export_style=="single_solid"
        and delivery.get("brep_valid") and not delivery.get("is_solid")
        and delivery.get("free_edges",0)>0
        and delivery.get("num_faces",0)>8
        and delivery.get("triangular_planar_faces",0)/delivery["num_faces"]>.8
        and (not delivery.get("surface_types",{}).get("GeomAbs_BSplineSurface")
             and not delivery.get("surface_types",{}).get("GeomAbs_BezierSurface")
             # A very heavily faceted open result can contain a few
             # fitted splines yet fail even the original strict geometry
             # gate. Prefer a verified exact closed C reference in that
             # case, not a geometrically wrong open collection of facets.
             or (delivery.get("triangular_planar_faces",0)/delivery["num_faces"]>.9
                 and (d.get("bbox_max_difference_mm",float("inf"))>cfg.rms_threshold_mm
                      or max(d.get(k,{}).get("max_mm",float("inf")) for k in ("mesh_to_step","step_to_mesh"))
                          +d.get("brep_tessellation_deflection_mm",float("inf"))+
                          d.get("source_topology_conformance_allowance_mm",0.)>cfg.rms_threshold_mm)))
        and d.get("source_watertight") is True
        and d.get("source_connected_components")==1 and d.get("source_volume_mm3") is not None
        and len(mesh.faces)<=5000
    )
    # An explicitly unsafe gross mismatch on an original closed source
    # warrants the bounded exact native-triangle rescue. Use the same
    # existing 12k emergency cap, never a reduced triangle substitute.
    # The optional C-to-closed-C preference remains limited to 5k.
    closed_original=bool(getattr(mesh,"is_watertight",False) and not repaired)
    reference_limit = 12000 if (not delivery.get("brep_valid") or
                                (reference_needed and closed_original)) else 5000
    # Moderate-sized closed industrial bodies may exceed the historical
    # 12k rescue limit. Only a clean, source-proven single volume is eligible
    # for this larger budget, and a *closed* independently read-back exact
    # source reference is mandatory. This never upgrades the grade to A/B.
    large_exact_closed=False
    if (allow_recovery and reference_needed and closed_original
            and not reference_accepted and cfg.step_export_style=="single_solid"
            and 12000<len(mesh.faces)<=min(25000,int(cfg.max_speculative_region_faces))):
        try:
            from .step_audit import mesh_source_metrics
            source=mesh_source_metrics(mesh.vertices,mesh.faces)
            large_exact_closed=bool(source["is_volume"] and source["components"]==1)
            if large_exact_closed:reference_limit=25000
        except Exception:
            pass
    # Coarse but circular-looking source rings can be incompatible with
    # the requested engineering fidelity: do not pretend a smooth
    # cylinder was recovered. Before the one-triangle-per-face rescue,
    # try exact source-indexed planar patches, retaining holes/mating
    # boundaries. This remains an explicitly labeled C reference.
    conflicts=delivery.get("source_resolution_conflicts",[])
    coarse_conflict=any(max(c.get("max_source_chord_deviation_mm",0.),
                            c.get("max_source_interior_deviation_mm",0.))>2*cfg.rms_threshold_mm
                        for c in conflicts)
    # A highly fragmented measured source can still support genuinely
    # curved extrusions across arbitrary segmentation-region boundaries.
    # This bounded closed-volume alternative is considered only after
    # the ordinary analytic/NURBS delivery has failed and before the
    # exact planar reference. It remains explicitly C.
    if (allow_recovery and not reference_accepted and large_exact_closed
            and reference_needed and not repaired and not cfg.safe_mode
            and cfg.enable_freeform_fallback and cfg.step_export_style=="single_solid"):
        import os,tempfile
        from ..reconstructors.source_projected_reference import build_projected_source_reference
        try:
            result=build_projected_source_reference(mesh,cfg.rms_threshold_mm*.7)
            if result is not None:
                shape,info=result
                with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                    reference=Path(root)/"projected_source_reference.step"
                    export_step(shape,reference,export_style="single_solid",step_schema=cfg.step_schema)
                    qa,errs=audit_candidate(reference)
                    worst=max(errs.get("mesh_to_step",{}).get("max_mm",float("inf")),
                              errs.get("step_to_mesh",{}).get("max_mm",float("inf")))
                    if (qa.get("is_solid") and qa.get("brep_valid") and qa.get("num_solids")==1
                            and qa.get("free_edges")==0 and qa.get("invalid_faces")==0
                            and errs.get("source_watertight") and errs.get("source_connected_components")==1
                            and qa.get("num_faces")==info["native_faces"]
                            and info["source_triangle_coverage"]==len(mesh.faces)
                            and info["projected_source_triangles"]>=500
                            and info["projected_source_area_ratio"]>=.035
                            and qa.get("surface_types",{}).get("GeomAbs_BSplineSurface",0)==info["projected_charts"]
                            and qa["num_faces"]<.99*info["exact_planar_group_lower_bound"]
                            and worst+errs.get("brep_tessellation_deflection_mm",float("inf"))
                            +errs.get("source_topology_conformance_allowance_mm",0.)<=cfg.rms_threshold_mm
                            and errs.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm
                            and errs.get("volume_relative_difference",float("inf"))<=.01):
                        initial=delivery;os.replace(reference,output_step)
                        delivery=qa;delivery["initial_invalid_readback"]=initial
                        delivery["source_resolution_conflicts"]=conflicts
                        delivery["projected_source_reference"]=info
                        delivery["source_reference_recovery"]=True
                        delivery["quality_grade"]="C"
                        delivery.setdefault("quality_reasons",[]).append("measured projected extrusion with exact source reference residual; not native success")
                        warnings.append("FACETED_REFERENCE: independently verified measured projected curves with complete source reference residual; reference only.")
                        reference_accepted=True
        except Exception as exc:
            warnings.append("Projected source reference declined: "+str(exc))
    if (allow_recovery and not reference_accepted and not repaired and not cfg.safe_mode
            and (reference_needed or optional_closed_reference) and (coarse_conflict or large_exact_closed)
            and cfg.step_export_style=="single_solid" and closed_original
            and (100<=len(mesh.faces)<=5000 or large_exact_closed)) :
        import os,tempfile
        from ..reconstructors.source_planar_reference import build_planar_source_reference
        try:
            result=build_planar_source_reference(mesh,max_triangles=25000 if large_exact_closed else 5000)
            if result is not None:
                shape,info=result
                with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                    reference=Path(root)/"planar_source_reference.step"
                    export_step(shape,reference,export_style="single_solid",step_schema=cfg.step_schema)
                    qa,errs=audit_candidate(reference)
                    worst=max(errs.get("mesh_to_step",{}).get("max_mm",float("inf")),
                              errs.get("step_to_mesh",{}).get("max_mm",float("inf")))
                    # Because the alternative represents source triangles,
                    # use a much tighter source-deviation check than the
                    # engineering threshold. A failed trial retains the
                    # existing exact source fallback.
                    if (qa.get("is_solid") and qa.get("brep_valid") and qa.get("num_solids")==1
                            and qa.get("free_edges")==0 and qa.get("invalid_faces")==0
                            and qa.get("num_faces")==info["native_faces"]
                            and info["source_triangle_coverage"]==len(mesh.faces)
                            and qa["num_faces"]<.9*len(mesh.faces)
                            and worst<=min(1e-5,cfg.rms_threshold_mm*.05)
                            and worst+errs.get("brep_tessellation_deflection_mm",float("inf"))<=cfg.rms_threshold_mm
                            and errs.get("bbox_max_difference_mm",float("inf"))<=min(1e-5,cfg.rms_threshold_mm*.05)
                            and errs.get("volume_relative_difference",float("inf"))<=1e-6):
                        initial=delivery;os.replace(reference,output_step)
                        delivery=qa;delivery["initial_invalid_readback"]=initial
                        delivery["source_resolution_conflicts"]=conflicts
                        delivery["planar_source_reference"]=info
                        delivery["source_reference_recovery"]=True
                        delivery["quality_grade"]="C"
                        delivery.setdefault("quality_reasons",[]).append("source planar patch reference, not recovered analytic design")
                        warnings.append("FACETED_REFERENCE: complete source-indexed planar patches; strict source fidelity retained, not analytic design recovery.")
                        reference_accepted=True
        except Exception as exc:
            warnings.append("Source planar patch reference declined: "+str(exc))
    if allow_recovery and (reference_needed or optional_closed_reference) and not reference_accepted and len(mesh.faces)<=reference_limit:
        import os,tempfile
        from ..reconstructors.brep_builder import build_ultra_safe_faceted_shape
        try:
            fallback,fb_info=build_ultra_safe_faceted_shape(mesh,max_tris=len(mesh.faces),
                    max_source_tris=reference_limit if large_exact_closed else 12000,
                    max_exact_solid_tris=reference_limit if large_exact_closed else 12000,
                    preserve_small_source_triangles=large_exact_closed)
            if fb_info.get("source_triangle_coverage")==len(mesh.faces):
                with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                    reference=Path(root)/"exact_source_reference.step"
                    export_step(fallback,reference,export_style="single_solid",step_schema=cfg.step_schema)
                    ref_audit,errs=audit_candidate(reference)
                    maxdev=max(errs.get("mesh_to_step",{}).get("max_mm",float("inf")),
                               errs.get("step_to_mesh",{}).get("max_mm",float("inf")))
                    if (ref_audit.get("brep_valid") and
                            (not (optional_closed_reference or large_exact_closed) or
                             (ref_audit.get("is_solid") and fb_info.get("exact_faceted_reference_solid")
                              and ref_audit.get("num_solids")==1 and ref_audit.get("free_edges")==0
                              and ref_audit.get("invalid_faces")==0
                              and ref_audit.get("num_faces")==len(mesh.faces)
                              and errs.get("volume_relative_difference",float("inf"))<=1e-6))
                            and (not large_exact_closed or
                                 (maxdev<=min(1e-4,cfg.rms_threshold_mm*.01)
                                  and errs.get("bbox_max_difference_mm",float("inf"))<=min(1e-4,cfg.rms_threshold_mm*.01)))
                            and maxdev+errs.get("brep_tessellation_deflection_mm",float("inf"))
                            <=cfg.rms_threshold_mm
                            and errs.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm):
                        initial_delivery=delivery
                        os.replace(reference,output_step)
                        delivery=ref_audit
                        delivery["initial_invalid_readback"]=initial_delivery
                        reference_accepted=True
                        delivery["source_reference_recovery"]=True
                        delivery["exact_faceted_reference_solid"]=bool(fb_info.get("exact_faceted_reference_solid") and delivery.get("is_solid"))
                        delivery["quality_grade"]="C"
                        if large_exact_closed:
                            delivery["large_exact_source_reference"]=True
                        if optional_closed_reference:
                            delivery["source_reference_closed_alternative"]=True
                            warnings.append("FACETED_REFERENCE: mostly faceted open STEP replaced by an independently verified exact closed source reference; not analytic reconstruction.")
                        else:
                            warnings.append("FACETED_REFERENCE: analytic STEP readback was invalid or source geometry grossly mismatched; all source triangles retained in independently verified exact reference.")
        except Exception as exc:
            warnings.append("Exact source reference rescue declined: "+str(exc))
    # Explicit opt-in, last resort only. Keep all existing analytic and
    # exact-source recovery priorities. The reduced candidate is compared
    # with ORIGINAL source geometry again on actual STEP readback.
    if (allow_recovery and reference_needed and not reference_accepted
            and getattr(cfg,"enable_verified_reduced_reference",False)
            and not repaired and cfg.step_export_style=="single_solid"
            and 12000<len(mesh.faces)<=150000):
        import os,tempfile
        try:
            from ..reconstructors.reduced_reference import build_verified_reduced_reference
            result=build_verified_reduced_reference(mesh,cfg)
            if result is not None:
                shape,info=result
                with tempfile.TemporaryDirectory(dir=output_step.parent) as root:
                    reference=Path(root)/"reduced_source_reference.step"
                    export_step(shape,reference,export_style="single_solid",step_schema=cfg.step_schema)
                    qa= audit_delivery(reference,mesh,cfg.rms_threshold_mm)
                    errs=qa.get("deviation",{})
                    maxdev=max(errs.get("mesh_to_step",{}).get("max_mm",float("inf")),
                               errs.get("step_to_mesh",{}).get("max_mm",float("inf")))
                    if (qa.get("brep_valid") and qa.get("is_solid")
                            and qa.get("free_edges")==0 and qa.get("invalid_faces")==0
                            and qa.get("num_faces")==info["reduced_reference_evidence"]["reduced_triangles"]
                            and maxdev+errs.get("brep_tessellation_deflection_mm",float("inf"))<=cfg.rms_threshold_mm
                            and errs.get("bbox_max_difference_mm",float("inf"))<=cfg.rms_threshold_mm
                            and errs.get("volume_relative_difference",float("inf"))<=.01):
                        initial=delivery
                        os.replace(reference,output_step)
                        delivery=qa;delivery["initial_invalid_readback"]=initial
                        delivery["source_reference_recovery"]=True
                        delivery["reduced_reference_evidence"]=info["reduced_reference_evidence"]
                        delivery["quality_grade"]="C"
                        delivery.setdefault("quality_reasons",[]).append("source-verified reduced faceted reference; not analytic reconstruction")
                        warnings.extend(info["warnings"]);reference_accepted=True
        except Exception as exc:
            warnings.append("Verified reduced reference declined: "+str(exc))
    if reference_needed and not reference_accepted:
        # Preserve the output for diagnosis but do not present a grossly
        # mismatched shape as a usable C reference when recovery exceeded
        # its budget or failed the independently checked source gate.
        delivery["source_reference_unsafe"]=True
        delivery["quality_grade"]="F"
        delivery.setdefault("quality_reasons",[]).append("gross source mismatch; no verified reference recovery")
        warnings.append("SOURCE_REFERENCE_UNSAFE: output is diagnostic only; source shape fidelity failed.")
    elif allow_recovery and not reference_accepted and not reference_needed:
        meridian=try_verified_meridian_solid(output_step,mesh,cfg,delivery,warnings)
        if meridian is not None:
            delivery=meridian
            warnings.append("Source-measured meridian solid: all native faces preserved and closed STEP independently verified.")
        alternate=try_precision_partial_sew(output_step,mesh,cfg,delivery)
        if alternate is not None:
            delivery=alternate
            info=alternate["precision_partial_sew"]
            warnings.append(f"Precision readback partial sew: {info['initial_free_edges']} -> {info['final_free_edges']} free edges; source geometry independently verified; no closure claim.")
        closed=try_precision_plane_cylinder_closure(output_step,mesh,cfg,delivery)
        if closed is not None:
            delivery=closed
            info=delivery["precision_plane_cylinder_closure"]
            warnings.append(f"Source-supported exact plane/cylinder intersection: {info['initial_free_edges']} -> 0 free edges; independently verified closed STEP and source volume.")
    return delivery


def compact_verified_planar_reference(output_step,mesh,cfg,delivery,warnings):
    """After native recovery is exhausted, remove only exact coplanar diagonals.

    Never replace A/B or any curved C candidate. Validate the complete
    signed source and actual independently exported alternative before
    selecting it, keeping C.
    """
    import tempfile,os
    from pathlib import Path
    from .step_audit import mesh_source_metrics,audit_delivery
    from .step_exporter import export_step
    from ..reconstructors.source_planar_reference import build_planar_source_reference
    n=delivery.get("num_faces",0);source_count=len(mesh.faces)
    if (delivery.get("quality_grade")!="C" or not delivery.get("is_solid")
        or not delivery.get("brep_valid") or delivery.get("num_solids")!=1 or delivery.get("free_edges")
        or delivery.get("invalid_faces") or delivery.get("surface_types")!={"GeomAbs_Plane":n}
        or delivery.get("triangular_planar_faces",0)<.9*n or n<.9*source_count
        or not 100<=source_count<=25000 or cfg.safe_mode or cfg.step_export_style!="single_solid"
        or delivery.get("planar_source_reference")
        or not mesh.is_watertight or (mesh.preprocess_report or {}).get("geometry_repair_applied")):
        return delivery
    src=mesh_source_metrics(mesh.vertices,mesh.faces)
    if not src["is_volume"] or src["components"]!=1:return delivery
    try:
        r=build_planar_source_reference(mesh,max_triangles=25000)
        if r is None:return delivery
        shape,e=r
        if e["native_faces"]>=.9*n or e["source_triangle_coverage"]!=source_count:return delivery
        path=Path(output_step)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            candidate=Path(tmp)/"compact_reference.step"
            export_step(shape,candidate,export_style="single_solid",step_schema=cfg.step_schema)
            q=audit_delivery(candidate,mesh,cfg.rms_threshold_mm);d=q.get("deviation",{})
            worst=max(d.get(k,{}).get("max_mm",float("inf")) for k in ("mesh_to_step","step_to_mesh"))
            strict=min(1e-5,cfg.rms_threshold_mm*.05)
            if (q.get("brep_valid") and q.get("is_solid") and q.get("num_solids")==1 and not q.get("free_edges")
                and not q.get("invalid_faces") and q.get("num_faces")==e["native_faces"]
                and worst<=strict and worst+d.get("brep_tessellation_deflection_mm",float("inf"))<=cfg.rms_threshold_mm
                and d.get("bbox_max_difference_mm",float("inf"))<=strict
                and d.get("volume_relative_difference",float("inf")) is not None and d["volume_relative_difference"]<=1e-6):
                os.replace(candidate,path)
                q["quality_grade"]="C";q["planar_source_reference"]=e
                q["source_reference_compacted_from_faces"]=n
                q["prior_reference_delivery"]=delivery
                q.setdefault("quality_reasons",[]).append("exact coplanar source patch reference after native recovery, not analytic design")
                warnings.append("FACETED_REFERENCE: removed strictly coplanar source diagonals after native recovery; C reference.")
                return q
    except Exception as exc:
        warnings.append("Planar source compact reference declined: "+str(exc))
    return delivery
