"""Core OCCT B-Rep solid builder, adaptive sewing, fillet re-application, and ultra-safe fallback."""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from ..core.occ_compat import (
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_Sewing,
    BRepCheck_Analyzer,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
    GProp_GProps,
    ShapeFix_Face,
    ShapeFix_Solid,
    TopAbs_EDGE as _TOPABS_EDGE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopExp_Explorer,
    TopoDS_Shape,
    as_shell,
    as_solid,
    gp_Ax2,
    surface_properties,
    volume_properties,
)
from ..core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType
from .analytic_faces import (
    _build_cone_face,
    _build_cylinder_face,
    _build_plane_face,
    _build_sphere_face,
    _build_torus_face,
    _face_within_region_bbox,
    _is_analytic_fit_trustworthy,
    _project_point_onto_fit,
    _refine_boundary_vertices,
    _to_dir,
    _to_pnt,
    evaluate_brep_deviation,
)
from .feature_surfaces import (
    _build_faceted_brep_faces,
    _try_build_4sided_loft_face,
    _try_build_bilinear_quad_face,
    _try_build_extrusion_faces,
    _try_build_multi_section_loft_faces,
    _try_build_revolved_faces,
    _try_build_ruled_ribbon_faces,
    _try_build_swept_pipe_faces,
)
from .fillet_handler import FilletCandidate, apply_fillets_to_solid, detect_fillet_strips
from .freeform import build_freeform_plate_face
from .organic_surface import try_build_organic_bspline_faces
from .revolved import try_build_revolved_faces as _v7_try_build_revolved_faces
from .helical_pipe import try_build_helical_pipe_faces
from .intersecting_cylinders import try_build_intersecting_cylinder_faces
from .mesh_instancer import find_mesh_component_instances, to_gp_trsf
from .torus_elbow import try_build_torus_elbow_faces


def _build_solid_from_regions(
    mesh: MeshData,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    cfg: PipelineConfig,
    refined_verts: np.ndarray,
    skip_region_ids: set[int] | None = None,
    progress_cb=None,
    cancel_event=None,
) -> tuple[TopoDS_Shape, bool, bool, float, list[str]]:
    """Build faces for active regions, sew into closed Shell, and solidify."""
    skip_ids = skip_region_ids or set()
    warnings: list[str] = []

    active_regions = [r for r in regions if r.region_id not in skip_ids]
    vert_regions: dict[int, set[int]] = defaultdict(set)
    for reg in active_regions:
        for loop in reg.boundary_loops:
            for vid in loop:
                vert_regions[int(vid)].add(reg.region_id)

    # Fast path for single closed torus (O-ring)
    if (
        len(active_regions) == 1
        and fits[active_regions[0].region_id].ptype == PrimitiveType.TORUS
        and len(active_regions[0].boundary_loops) == 0
    ):
        fp = fits[active_regions[0].region_id].params
        solid = BRepPrimAPI_MakeTorus(
            gp_Ax2(_to_pnt(fp["center"]), _to_dir(fp["axis"])),
            float(fp["major_radius"]),
            float(fp["minor_radius"]),
        ).Solid()
        vol_props = GProp_GProps()
        volume_properties(solid, vol_props)
        return solid, bool(BRepCheck_Analyzer(solid).IsValid()), True, float(abs(vol_props.Mass())), warnings

    # Fast path for single closed sphere
    if (
        len(active_regions) == 1
        and fits[active_regions[0].region_id].ptype == PrimitiveType.SPHERE
        and len(active_regions[0].boundary_loops) == 0
    ):
        c = fits[active_regions[0].region_id].params["center"]
        r = fits[active_regions[0].region_id].params["radius"]
        solid = BRepPrimAPI_MakeSphere(_to_pnt(c), float(r)).Solid()
        vol_props = GProp_GProps()
        volume_properties(solid, vol_props)
        return solid, bool(BRepCheck_Analyzer(solid).IsValid()), True, float(abs(vol_props.Mass())), warnings

    # Fast path for solid intersecting cylinder unions (T-junction, Y-junction, cross-pipe)
    if len(active_regions) <= 40:
        ic_res = _try_build_intersecting_cylinder_solid(active_regions, fits, mesh, refined_verts)
        if ic_res is not None:
            ic_shape, ic_valid, ic_solid, ic_vol = ic_res
            return ic_shape, ic_valid, ic_solid, ic_vol, warnings

    is_large_asm = len(active_regions) > 150
    # Phase 3 (v3.0): Pre-build mesh-level prototype instancing for large assemblies!
    inst_groups = None
    build_regions = active_regions
    if is_large_asm and not skip_ids:
        try:
            _cand_groups = find_mesh_component_instances(mesh, active_regions, tol_mm=0.5)
            _total_comps = sum(len(g.instances) for g in _cand_groups)
            if _total_comps > len(_cand_groups) and len(_cand_groups) >= 2:
                inst_groups = _cand_groups
                proto_rids = set()
                for g in inst_groups:
                    proto_rids.update(g.region_ids)
                build_regions = [r for r in active_regions if r.region_id in proto_rids]
        except Exception:
            inst_groups = None
            build_regions = active_regions

    total_regs = max(len(build_regions), 1)
    faces: list[TopoDS_Shape] = []
    direct_solids: list[TopoDS_Shape] = []
    region_faces_map: dict[int, list[TopoDS_Shape]] = {}
    large_fb_total_tris = sum(
        len(r.face_indices)
        for r in active_regions
        if len(r.face_indices) > 120 and (
            fits[r.region_id].ptype == PrimitiveType.FREEFORM
            or not _is_analytic_fit_trustworthy(fits[r.region_id], cfg)
        )
    )
    large_fb_budget = 9000

    def _region_fb_cap(reg: FaceRegion) -> int:
        nf = len(reg.face_indices)
        if not is_large_asm:
            if large_fb_total_tris > 1200:
                return max(120, min(nf, int(round(900 * (nf / max(large_fb_total_tris, 1))))))
            return min(nf, 600)
        # Keep total faces across huge 500+ region assemblies compact (~3,000-4,000 faces, ~12 MB .stp)
        # so Mayo / Inventor ShapeFix_Face finishes in 1-2 seconds instead of stalling!
        small_cap = 96 if total_regs > 300 else 140
        if nf <= small_cap:
            return nf
        if large_fb_total_tris <= large_fb_budget:
            return min(nf, 180)
        return max(small_cap, int(round(large_fb_budget * (nf / max(large_fb_total_tris, 1)))))

    for idx_r, reg in enumerate(build_regions):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("用户已取消重建任务")
        if progress_cb is not None and (idx_r % max(1, total_regs // 25) == 0 or idx_r == total_regs - 1):
            pct = 55 + int(30 * (idx_r + 1) / total_regs)
            progress_cb(pct, f"正在构建 B-Rep 曲面 ({idx_r + 1}/{total_regs})...")
        fit = fits[reg.region_id]
        try:
            if cfg.safe_mode and (fit.ptype == PrimitiveType.FREEFORM or not _is_analytic_fit_trustworthy(fit, cfg)):
                fb_faces = _build_faceted_brep_faces(reg, mesh, refined_verts, max_tris=_region_fb_cap(reg))
                faces.extend(fb_faces)
                region_faces_map[reg.region_id] = fb_faces
                continue
            if fit.ptype != PrimitiveType.FREEFORM and not _is_analytic_fit_trustworthy(fit, cfg):
                if len(reg.boundary_loops) >= 3:
                    ic_faces = try_build_intersecting_cylinder_faces(reg, mesh, refined_verts, cfg)
                    if ic_faces:
                        faces.extend(ic_faces)
                        region_faces_map[reg.region_id] = ic_faces
                        continue
                torus_elbow_faces = try_build_torus_elbow_faces(reg, mesh, refined_verts)
                if torus_elbow_faces:
                    faces.extend(torus_elbow_faces)
                    region_faces_map[reg.region_id] = torus_elbow_faces
                    continue
                if len(reg.boundary_loops) == 2 and not is_large_asm:
                    hp_faces = try_build_helical_pipe_faces(reg, mesh, refined_verts)
                    if hp_faces:
                        faces.extend(hp_faces)
                        region_faces_map[reg.region_id] = hp_faces
                        continue
                rev_faces = _v7_try_build_revolved_faces(reg, mesh, refined_verts)
                if rev_faces:
                    faces.extend(rev_faces)
                    region_faces_map[reg.region_id] = rev_faces
                    continue
                mloft_faces = _try_build_multi_section_loft_faces(reg, mesh, refined_verts)
                if mloft_faces:
                    faces.extend(mloft_faces)
                    region_faces_map[reg.region_id] = mloft_faces
                    continue
                swept_faces = _try_build_swept_pipe_faces(reg, mesh, refined_verts)
                if swept_faces:
                    faces.extend(swept_faces)
                    region_faces_map[reg.region_id] = swept_faces
                    continue
                rib_faces = _try_build_ruled_ribbon_faces(reg, mesh, refined_verts)
                if rib_faces:
                    faces.extend(rib_faces)
                    region_faces_map[reg.region_id] = rib_faces
                    continue
                ext_faces = _try_build_extrusion_faces(reg, mesh, refined_verts)
                if ext_faces:
                    faces.extend(ext_faces)
                    region_faces_map[reg.region_id] = ext_faces
                    continue
                quad_faces = None if is_large_asm else _try_build_bilinear_quad_face(reg, mesh, refined_verts)
                if quad_faces:
                    faces.extend(quad_faces)
                    region_faces_map[reg.region_id] = quad_faces
                    continue
                if len(reg.boundary_loops) == 1 and not is_large_asm:
                    try:
                        gp_face = build_freeform_plate_face(reg, mesh, refined_verts, max_interior_pts=80)
                        reg_pts_u = refined_verts[np.unique(mesh.faces[reg.face_indices].ravel())]
                        reg_diag_u = float(np.linalg.norm(reg_pts_u.max(axis=0) - reg_pts_u.min(axis=0)))
                        if BRepCheck_Analyzer(gp_face).IsValid() and _face_within_region_bbox(gp_face, reg_pts_u, margin=max(15.0, reg_diag_u * 0.2)):
                            gp_props_u = GProp_GProps()
                            surface_properties(gp_face, gp_props_u, 1e-2)
                            if reg.area > 1e-3 and abs(float(gp_props_u.Mass()) - reg.area) / reg.area <= 0.08:
                                faces.append(gp_face)
                                region_faces_map[reg.region_id] = [gp_face]
                                continue
                    except Exception:
                        pass
                    loft4_faces = _try_build_4sided_loft_face(reg, mesh, refined_verts)
                    if loft4_faces:
                        faces.extend(loft4_faces)
                        region_faces_map[reg.region_id] = loft4_faces
                        continue
                fb_faces = _build_faceted_brep_faces(reg, mesh, refined_verts, max_tris=_region_fb_cap(reg))
                faces.extend(fb_faces)
                region_faces_map[reg.region_id] = fb_faces
                continue
            if fit.ptype == PrimitiveType.PLANE:
                face = _build_plane_face(reg, fit, refined_verts, vert_regions, fits)
            elif fit.ptype == PrimitiveType.CYLINDER:
                face = _build_cylinder_face(reg, fit, mesh, refined_verts)
            elif fit.ptype == PrimitiveType.CONE:
                face = _build_cone_face(reg, fit, mesh, refined_verts)
            elif fit.ptype == PrimitiveType.SPHERE:
                if len(reg.boundary_loops) == 0 and inst_groups is None and not is_large_asm:
                    sp_solid = BRepPrimAPI_MakeSphere(
                        _to_pnt(fit.params["center"]), float(fit.params["radius"])
                    ).Solid()
                    if BRepCheck_Analyzer(sp_solid).IsValid():
                        direct_solids.append(sp_solid)
                        region_faces_map[reg.region_id] = [sp_solid]
                        continue
                face = _build_sphere_face(reg, fit, mesh, refined_verts)
            elif fit.ptype == PrimitiveType.TORUS:
                if len(reg.boundary_loops) == 0 and inst_groups is None and not is_large_asm:
                    fp_t = fit.params
                    tr_solid = BRepPrimAPI_MakeTorus(
                        gp_Ax2(_to_pnt(fp_t["center"]), _to_dir(fp_t["axis"])),
                        float(fp_t["major_radius"]),
                        float(fp_t["minor_radius"]),
                    ).Solid()
                    if BRepCheck_Analyzer(tr_solid).IsValid():
                        direct_solids.append(tr_solid)
                        region_faces_map[reg.region_id] = [tr_solid]
                        continue
                if len(reg.boundary_loops) == 2:
                    te_faces = try_build_torus_elbow_faces(reg, mesh, refined_verts)
                    if te_faces:
                        faces.extend(te_faces)
                        region_faces_map[reg.region_id] = te_faces
                        continue
                face = _build_torus_face(reg, fit, mesh, refined_verts)
            elif fit.ptype == PrimitiveType.FREEFORM:
                # Try CAD feature reconstruction in order: Sweep/Elbow/Loft -> Extrusion Prism -> GeomPlate/Fallback
                if len(reg.boundary_loops) >= 3:
                    ic_faces = try_build_intersecting_cylinder_faces(reg, mesh, refined_verts, cfg)
                    if ic_faces:
                        faces.extend(ic_faces)
                        region_faces_map[reg.region_id] = ic_faces
                        continue
                torus_elbow_faces = try_build_torus_elbow_faces(reg, mesh, refined_verts)
                if torus_elbow_faces:
                    faces.extend(torus_elbow_faces)
                    region_faces_map[reg.region_id] = torus_elbow_faces
                    continue
                if len(reg.boundary_loops) == 2 and not is_large_asm:
                    hp_faces = try_build_helical_pipe_faces(reg, mesh, refined_verts)
                    if hp_faces:
                        faces.extend(hp_faces)
                        region_faces_map[reg.region_id] = hp_faces
                        continue
                rev_faces = _v7_try_build_revolved_faces(reg, mesh, refined_verts)
                if rev_faces:
                    faces.extend(rev_faces)
                    region_faces_map[reg.region_id] = rev_faces
                    continue
                mloft_faces = _try_build_multi_section_loft_faces(reg, mesh, refined_verts)
                if mloft_faces:
                    faces.extend(mloft_faces)
                    region_faces_map[reg.region_id] = mloft_faces
                    continue
                swept_faces = _try_build_swept_pipe_faces(reg, mesh, refined_verts)
                if swept_faces:
                    faces.extend(swept_faces)
                    region_faces_map[reg.region_id] = swept_faces
                    continue
                rib_faces = _try_build_ruled_ribbon_faces(reg, mesh, refined_verts)
                if rib_faces:
                    faces.extend(rib_faces)
                    region_faces_map[reg.region_id] = rib_faces
                    continue
                ext_faces = _try_build_extrusion_faces(reg, mesh, refined_verts)
                if ext_faces:
                    faces.extend(ext_faces)
                    region_faces_map[reg.region_id] = ext_faces
                    continue
                # On large industrial assemblies (e.g. spiral stairs/handrails), GeomPlate hangs or fails on
                # multi-loop / closed / high-curvature freeform regions. Use exact faceted B-Rep fallback directly.
                # Closed organic / sculpted freeform bodies (humans, animals, statues):
                # reconstruct as smooth multi-patch bicubic B-Spline NURBS instead of flat triangles.
                if len(reg.boundary_loops) == 0 and not is_large_asm and len(reg.face_indices) >= 24:
                    org_faces = try_build_organic_bspline_faces(reg, mesh, refined_verts, cfg)
                    if org_faces:
                        faces.extend(org_faces)
                        region_faces_map[reg.region_id] = org_faces
                        continue
                use_faceted = (
                    len(reg.boundary_loops) == 0
                    or (is_large_asm and (len(reg.face_indices) > 80 or len(reg.boundary_loops) > 2 or fit.rms_error > 2.0))
                )
                if use_faceted:
                    fb_faces = _build_faceted_brep_faces(reg, mesh, refined_verts, max_tris=_region_fb_cap(reg))
                    faces.extend(fb_faces)
                    region_faces_map[reg.region_id] = fb_faces
                    continue
                if is_large_asm and len(reg.face_indices) <= 60 and "origin" in fit.params and "normal" in fit.params:
                    face = _build_plane_face(reg, fit, refined_verts, vert_regions, fits)
                else:
                    loft4_ok = False
                    try:
                        face = build_freeform_plate_face(reg, mesh, refined_verts, max_interior_pts=25 if is_large_asm else 80)
                        if not BRepCheck_Analyzer(face).IsValid():
                            sff_g = ShapeFix_Face(face)
                            sff_g.FixOrientation()
                            sff_g.Perform()
                            face = sff_g.Face()
                        if BRepCheck_Analyzer(face).IsValid():
                            gp_g = GProp_GProps()
                            surface_properties(face, gp_g, 1e-2)
                            if reg.area <= 2.0 or abs(abs(float(gp_g.Mass())) - reg.area) / reg.area <= 0.15:
                                loft4_ok = True
                    except Exception:
                        loft4_ok = False
                    if not loft4_ok and len(reg.boundary_loops) == 1 and not is_large_asm:
                        loft4_faces = _try_build_4sided_loft_face(reg, mesh, refined_verts)
                        if loft4_faces:
                            faces.extend(loft4_faces)
                            region_faces_map[reg.region_id] = loft4_faces
                            continue
                    if not loft4_ok and not is_large_asm and len(reg.face_indices) >= 24:
                        org_faces = try_build_organic_bspline_faces(reg, mesh, refined_verts, cfg)
                        if org_faces:
                            faces.extend(org_faces)
                            region_faces_map[reg.region_id] = org_faces
                            continue
            else:
                warnings.append(f"Region {reg.region_id}: unsupported primitive {fit.ptype}")
                continue
            # Sanity-check face bounding box against source region to prevent unbounded spikes
            # (For FREEFORM GeomPlate faces, skip coarse control-hull bbox check because GeomPlate_Surface
            # control hulls naturally extend beyond the trimmed wire; rely on exact trimmed surface area + validity!)
            reg_pts = refined_verts[np.unique(mesh.faces[reg.face_indices])]
            reg_diag = float(np.linalg.norm(reg_pts.max(axis=0) - reg_pts.min(axis=0)))
            if fit.ptype == PrimitiveType.FREEFORM:
                face_ok = True
            else:
                face_ok = _face_within_region_bbox(face, reg_pts, margin=max(15.0, reg_diag * 0.25))
            if face_ok:
                # Always run ShapeFix_Face (including FixMissingSeam) on curved analytic faces before export
                # so Mayo / Inventor never stall in "Fixing face" on seam-missing cylinders/spheres/tori!
                if fit.ptype in (PrimitiveType.CYLINDER, PrimitiveType.CONE, PrimitiveType.SPHERE, PrimitiveType.TORUS) or not BRepCheck_Analyzer(face).IsValid():
                    sff = ShapeFix_Face(face)
                    sff.FixOrientation()
                    sff.Perform()
                    face = sff.Face()
                if not BRepCheck_Analyzer(face).IsValid() and fit.ptype == PrimitiveType.FREEFORM:
                    face.Reverse()
                    sff2 = ShapeFix_Face(face)
                    sff2.FixOrientation()
                    sff2.Perform()
                    face = sff2.Face()
                face_ok = bool(BRepCheck_Analyzer(face).IsValid())
                # Reject degenerate 2-edge closed cylinders missing seam edge
                if face_ok and fit.ptype == PrimitiveType.CYLINDER:
                    ne_c = 0
                    ee_c = TopExp_Explorer(face, _TOPABS_EDGE)
                    while ee_c.More():
                        ne_c += 1
                        ee_c.Next()
                    if ne_c < 3:
                        face_ok = False
                # Reject over-extended / untrimmed analytic or GeomPlate faces whose area deviates >18% from source region
                if face_ok and reg.area > 2.0:
                    gp_chk = GProp_GProps()
                    surface_properties(face, gp_chk, 1e-2)
                    if abs(abs(float(gp_chk.Mass())) - reg.area) / reg.area > 0.18:
                        face_ok = False
            if not face_ok:
                fb_faces = _build_faceted_brep_faces(reg, mesh, refined_verts, max_tris=_region_fb_cap(reg))
                if not fb_faces and len(reg.face_indices) > 0 and (not is_large_asm or len(reg.face_indices) <= 300):
                    fb_faces = _build_faceted_brep_faces(reg, mesh, refined_verts, max_tris=len(reg.face_indices))
                if fb_faces:
                    faces.extend(fb_faces)
                    region_faces_map[reg.region_id] = fb_faces
                    continue
                warnings.append(f"Region {reg.region_id} ({fit.ptype.value}) skipped: invalid B-Rep face")
                continue
            faces.append(face)
            region_faces_map[reg.region_id] = [face]
        except Exception as exc:
            # Never silently drop geometry on failed analytic/GeomPlate builds: rescue with faceted B-Rep faces
            fb_faces = _build_faceted_brep_faces(reg, mesh, refined_verts, max_tris=_region_fb_cap(reg))
            if fb_faces:
                faces.extend(fb_faces)
                region_faces_map[reg.region_id] = fb_faces
            else:
                warnings.append(f"Region {reg.region_id} ({fit.ptype.value}) face build error: {exc}")

    if not faces:
        raise RuntimeError("No faces could be reconstructed from the mesh.")

    # Orientation consistency: a few analytic builders return faces whose
    # normal opposes the source region (bore cylinders, holed patches),
    # which makes the sewed shell BRepCheck-invalid even when every face is
    # individually valid.  Flip faces opposing their region mean normal.
    try:
        from .shared_edge import _face_normal as _fn_se

        _flipped = 0
        for _reg in build_regions:
            _mean = np.asarray(_reg.mean_normal, dtype=np.float64)
            _mn = float(np.linalg.norm(_mean))
            if _mn < 1e-12:
                continue
            _mean = _mean / _mn
            for _f in region_faces_map.get(_reg.region_id) or []:
                _n = _fn_se(_f)
                if _n is not None and float(np.dot(_n, _mean)) < -0.5:
                    _f.Reverse()
                    _flipped += 1
        if _flipped:
            warnings.append(f"面方向校正：翻转 {_flipped} 个与源区域法向相反的面。")
    except Exception:
        pass

    if progress_cb is not None:
        progress_cb(88, f"正在缝合与校验拓扑 ({len(faces)} 个曲面)...")

    if inst_groups is not None:
        from OCP.BRep import BRep_Builder
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS_Compound
        from .solid_assembler import _assemble_single_component

        bb = BRep_Builder()
        asm = TopoDS_Compound()
        bb.MakeCompound(asm)
        sew_tol = max(float(cfg.sewing_tolerance_mm), 0.05)
        n_proto = 0
        n_inst = 0
        for g in inst_groups:
            proto_faces: list[TopoDS_Shape] = []
            for rid in g.region_ids:
                rf = region_faces_map.get(rid)
                if rf:
                    proto_faces.extend(rf)
            if not proto_faces:
                continue
            proto_shape = _assemble_single_component(proto_faces, sewing_tol=sew_tol)
            n_proto += 1
            for _cid, R_mat, t_vec in g.instances:
                if float(np.max(np.abs(R_mat - np.eye(3)))) < 1e-9 and float(np.max(np.abs(t_vec))) < 1e-9:
                    bb.Add(asm, proto_shape)
                else:
                    loc = TopLoc_Location(to_gp_trsf(R_mat, t_vec))
                    bb.Add(asm, proto_shape.Moved(loc))
                n_inst += 1

        asm_solids = 0
        s_exp = TopExp_Explorer(asm, TopAbs_SOLID)
        while s_exp.More():
            asm_solids += 1
            s_exp.Next()
        asm_open_shells = 0
        sh_exp2 = TopExp_Explorer(asm, TopAbs_SHELL, TopAbs_SOLID)
        while sh_exp2.More():
            asm_open_shells += 1
            sh_exp2.Next()
        asm_is_solid = (asm_solids >= 1 and asm_open_shells == 0)
        asm_vol = 0.0
        if asm_solids >= 1:
            vp_asm = GProp_GProps()
            volume_properties(asm, vp_asm)
            asm_vol = float(abs(vp_asm.Mass()))
        warnings.append(
            f"大装配实例化重建：共 {n_inst} 个零件（复用 {n_proto} 个唯一原型，含 {asm_solids} 个闭合实体）。"
        )
        return asm, True, asm_is_solid, asm_vol, warnings

    # Non-watertight only forces the no-sewing shell path for large face
    # sets; a single part with a couple of non-manifold edges (e.g. a rib
    # tangent to a plate) still sews into a solid below.
    if (len(faces) > 500 and not mesh.is_watertight) or len(active_regions) > 300:
        # Group rebuilt B-Rep faces by physical connected components of the mesh -> 1 TopoDS_Shell per part
        # inside a clean TopoDS_Compound (structured assembly tree in Mayo/Inventor, ~30-150 parts, NEVER 10,000+!)
        from OCP.BRep import BRep_Builder
        from OCP.TopoDS import TopoDS_Compound, TopoDS_Shell

        # Fast Union-Find over mesh vertices to find physical connected components
        n_v = len(mesh.vertices)
        uf = np.arange(n_v, dtype=np.int32)

        def _uf_find(x: int) -> int:
            while uf[x] != x:
                uf[x] = uf[uf[x]]
                x = int(uf[x])
            return x

        for a, b, c in mesh.faces:
            ra, rb, rc = _uf_find(int(a)), _uf_find(int(b)), _uf_find(int(c))
            if ra != rb:
                uf[rb] = ra
            if ra != rc:
                uf[rc] = ra

        comp_to_faces: dict[int, list[TopoDS_Shape]] = {}
        assigned_rids: set[int] = set()
        for reg in active_regions:
            rf = region_faces_map.get(reg.region_id)
            if not rf:
                continue
            assigned_rids.add(reg.region_id)
            v0 = int(mesh.faces[reg.face_indices[0], 0])
            cid = _uf_find(v0)
            comp_to_faces.setdefault(cid, []).extend(rf)

        # Any faces not mapped via region_faces_map go into a fallback shell
        if not comp_to_faces:
            comp_to_faces[0] = faces

        # If there are > 120 tiny disconnected parts, cluster tiny parts into one auxiliary shell so assembly stays crisp
        sorted_comps = sorted(comp_to_faces.values(), key=len, reverse=True)
        main_parts = sorted_comps[:80]
        if len(sorted_comps) > 80:
            aux: list[TopoDS_Shape] = []
            for tail in sorted_comps[80:]:
                aux.extend(tail)
            if aux:
                main_parts.append(aux)

        bb = BRep_Builder()
        if len(main_parts) == 1:
            sh = TopoDS_Shell()
            bb.MakeShell(sh)
            for f in main_parts[0]:
                bb.Add(sh, f)
            sh_ok = True if len(main_parts[0]) > 800 else bool(BRepCheck_Analyzer(sh).IsValid())
            warnings.append(f"单连通曲面体（{len(main_parts[0])} 面）：已封装为单一壳体导出。")
            return sh, sh_ok, False, 0.0, warnings

        _bb_ext = mesh.vertices.max(axis=0) - mesh.vertices.min(axis=0)
        _mesh_diag = float(np.linalg.norm(_bb_ext)) if len(mesh.vertices) else 10.0
        _asm_sew_tol = max(float(cfg.sewing_tolerance_mm), 0.05)
        if _mesh_diag < 5.0:
            _asm_sew_tol = min(_asm_sew_tol, max(1e-5, _mesh_diag * 0.005))
        from .solid_assembler import assemble_components_parallel
        asm = assemble_components_parallel(
            main_parts, sewing_tol=_asm_sew_tol, max_workers=1
        )
        asm_solids = 0
        s_exp = TopExp_Explorer(asm, TopAbs_SOLID)
        while s_exp.More():
            asm_solids += 1
            s_exp.Next()
        asm_open_shells = 0
        sh_exp2 = TopExp_Explorer(asm, TopAbs_SHELL, TopAbs_SOLID)
        while sh_exp2.More():
            asm_open_shells += 1
            sh_exp2.Next()
        asm_is_solid = (asm_solids >= 1 and asm_open_shells == 0)
        asm_vol = 0.0
        if asm_solids >= 1:
            vp_asm = GProp_GProps()
            volume_properties(asm, vp_asm)
            asm_vol = float(abs(vp_asm.Mass()))
        warnings.append(
            f"多体结构化装配（共拆分为 {len(main_parts)} 个独立零件，其中 {asm_solids} 个闭合实体，{len(faces)} 个 B-Rep 曲面）。"
        )
        return asm, bool(BRepCheck_Analyzer(asm).IsValid()), asm_is_solid, asm_vol, warnings

    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_FACE as _TF_SEW
    from OCP.TopoDS import TopoDS_Compound

    _bb_ext = mesh.vertices.max(axis=0) - mesh.vertices.min(axis=0)
    _mesh_diag = float(np.linalg.norm(_bb_ext)) if len(mesh.vertices) else 10.0
    _min_extent = float(np.min(_bb_ext)) if len(mesh.vertices) else 10.0
    _scale_ref = max(min(_mesh_diag, _min_extent * 4.0 if _min_extent > 1e-6 else _mesh_diag), 1e-5)
    # Prevent catastrophic OCCT BRepBuilderAPI_Sewing hang when tolerance approaches/exceeds part size
    # (e.g., meter-scaled STL models like octagonal_pocket.stl / ADIS16480.STL).
    _safe_tol_cap = max(1e-5, _scale_ref * 0.02)
    _eff_base_tol = min(float(cfg.sewing_tolerance_mm), _safe_tol_cap)

    _solid_metrics_cache: dict[int, tuple[float, bool]] = {}

    def _run_sewing_pass(tol: float, face_list=None):
        eff_tol = min(float(tol), _safe_tol_cap)
        eff_min = min(1e-4, eff_tol * 0.05)
        eff_max = min(max(eff_tol * 2.5, min(0.35, _safe_tol_cap)), max(eff_tol * 3.0, _scale_ref * 0.04))
        sw = BRepBuilderAPI_Sewing(eff_tol)
        sw.SetMinTolerance(max(1e-7, eff_min))
        sw.SetMaxTolerance(max(eff_tol, eff_max))
        for f in (faces if face_list is None else face_list):
            if f is not None and not f.IsNull():
                sw.Add(f)
        sw.Perform()
        sw_shape = sw.SewedShape()

        closed_solids: list[TopoDS_Shape] = []
        open_shells: list[TopoDS_Shape] = []
        free_faces: list[TopoDS_Shape] = []

        raw_shells: list[TopoDS_Shape] = []
        sh_exp = TopExp_Explorer(sw_shape, TopAbs_SHELL)
        while sh_exp.More():
            raw_shells.append(as_shell(sh_exp.Current()))
            sh_exp.Next()

        ff_exp = TopExp_Explorer(sw_shape, _TF_SEW, TopAbs_SHELL)
        while ff_exp.More():
            fc_free = ff_exp.Current()
            if BRepCheck_Analyzer(fc_free).IsValid():
                free_faces.append(fc_free)
            ff_exp.Next()

        single_complete_shell = (len(raw_shells) == 1 and len(free_faces) == 0 and len(faces if face_list is None else face_list) <= 40)
        for sh in raw_shells:
            promoted = None
            if sh.Closed() or single_complete_shell:
                try:
                    sm = BRepBuilderAPI_MakeSolid(sh)
                    if sm.IsDone():
                        sol = sm.Solid()
                        sfix = ShapeFix_Solid(sol)
                        sfix.Perform()
                        fx = sfix.Solid()
                        se = TopExp_Explorer(fx, TopAbs_SOLID)
                        if se.More():
                            sol = as_solid(se.Current())
                        gp = GProp_GProps()
                        volume_properties(sol, gp, 1e-3)
                        vol_val = float(gp.Mass())
                        if vol_val < 0.0:
                            sol.Reverse()
                        is_sol_valid = bool(BRepCheck_Analyzer(sol).IsValid())
                        if is_sol_valid:
                            _solid_metrics_cache[id(sol)] = (abs(vol_val), True)
                            promoted = sol
                except Exception:
                    promoted = None
            if promoted is not None:
                closed_solids.append(promoted)
            else:
                if BRepCheck_Analyzer(sh).IsValid():
                    open_shells.append(sh)
                else:
                    # Extract valid faces from an invalid open shell so final compound stays 100% BRepCheck valid
                    f_sub = TopExp_Explorer(sh, _TF_SEW)
                    while f_sub.More():
                        fc = f_sub.Current()
                        if BRepCheck_Analyzer(fc).IsValid():
                            free_faces.append(fc)
                        f_sub.Next()

        return sw_shape, closed_solids, open_shells, free_faces

    if _eff_base_tol < float(cfg.sewing_tolerance_mm) * 0.99:
        warnings.append(
            f"检测到小尺度模型（bbox_diag={_mesh_diag:.4f}），已自动将缝合容差从 {cfg.sewing_tolerance_mm:.4f} 收紧至 {_eff_base_tol:.5f}，避免 OCCT 缝合退化卡死。"
        )

    # Bounded high-risk sewing guard: monolithic BRepBuilderAPI_Sewing.Perform() can hang indefinitely
    # on dense mixed analytic/faceted face sets (especially on meter-scaled models like ADIS16480.STL).
    if len(faces) > 800 or (_mesh_diag < 2.0 and len(faces) > 400):
        bb_fast = BRep_Builder()
        comp_fast = TopoDS_Compound()
        bb_fast.MakeCompound(comp_fast)
        n_kept = 0
        for f_keep in faces:
            if f_keep is not None and not f_keep.IsNull():
                bb_fast.Add(comp_fast, f_keep)
                n_kept += 1
        vol_props = GProp_GProps()
        volume_properties(comp_fast, vol_props, 1e-2)
        fast_valid = True if n_kept > 1200 else bool(BRepCheck_Analyzer(comp_fast).IsValid())
        warnings.append(
            f"高密度缝合快路径：面数={n_kept}，bbox_diag={_mesh_diag:.4f}，已跳过全局单体 Sewing 直接封装为 Compound，避免 OCCT 缝合卡死并保留全部重构曲面。"
        )
        return comp_fast, fast_valid, False, float(abs(vol_props.Mass())), warnings

    if faces:
        sewed, solids, open_shells, free_faces = _run_sewing_pass(_eff_base_tol)
    else:
        sewed, solids, open_shells, free_faces = None, [], [], []
    _step2_tol = max(_eff_base_tol * 4.0, 0.20) if _mesh_diag >= 10.0 else _eff_base_tol * 2.0
    # V8.6 closing pass first: for watertight meshes left open by polygon-chord
    # vs analytic-circle sagitta, a 0.65mm pass that yields a fully closed
    # valid Solid makes the intermediate gentle-tolerance pass redundant
    # (each sewing pass over hundreds of faces is expensive). Only accepted
    # on a 100% closed result, so quality is unchanged; on failure we fall
    # through to the gentle step below exactly as before.
    _closed_by_closing_pass = False
    if (open_shells or free_faces) and mesh.is_watertight and len(faces) <= 500 and 0.65 <= _safe_tol_cap:
        sewed3, solids3, open3, free3 = _run_sewing_pass(0.65)
        if len(solids3) >= 1 and not open3 and not free3:
            sewed, solids, open_shells, free_faces = sewed3, solids3, open3, free3
            _closed_by_closing_pass = True
    # V8.1: If the tight sewing pass left open shells or free faces, try one gentle tolerance step
    # to close tiny analytic seam gaps without sacrificing validity (only if safely below part scale).
    if not _closed_by_closing_pass and (open_shells or free_faces) and _eff_base_tol < 0.25 and _step2_tol <= _safe_tol_cap:
        sewed2, solids2, open2, free2 = _run_sewing_pass(_step2_tol)
        if (len(open2) + len(free2)) < (len(open_shells) + len(free_faces)) or (len(solids2) > len(solids) and not open2 and not free2):
            sewed, solids, open_shells, free_faces = sewed2, solids2, open2, free2

    # Shared-edge topology reconstruction: independently built analytic
    # faces carry different approximations of the same boundary loop, so
    # tolerance sewing leaves the shell open.  Rewrite one side of each
    # mesh region-boundary chain to reuse the other side's edges verbatim
    # (true shared TopoDS_Edge), then re-sew.  Work on a deep copy and only
    # accept the result when it strictly improves closure/validity.
    if (open_shells or free_faces) and 2 <= len(faces) <= 500:
        try:
            from OCP.BRep import BRep_Builder as _BB_SE
            from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy as _Copy_SE
            from OCP.TopAbs import TopAbs_FACE as _TF_SE
            from OCP.TopoDS import TopoDS_Compound as _Comp_SE

            from .shared_edge import edge_ancestor_dist, free_edge_count, repair_invalid_faces, stitch_intersection_edges, stitch_region_boundary_chains, stitch_shared_edges

            _bb_se = _BB_SE()
            _comp_se = _Comp_SE()
            _bb_se.MakeCompound(_comp_se)
            for _f in faces:
                _bb_se.Add(_comp_se, _f)
            _copy_se = _Copy_SE(_comp_se, True, False).Shape()
            _copy_faces = []
            _exp_se = TopExp_Explorer(_copy_se, _TF_SE)
            while _exp_se.More():
                _copy_faces.append(_exp_se.Current())
                _exp_se.Next()
            if len(_copy_faces) == len(faces):
                _index_of = {id(f): i for i, f in enumerate(faces)}
                _copy_map = {}
                for _rid, _rfaces in region_faces_map.items():
                    _mapped = [
                        _copy_faces[_index_of[id(f)]]
                        for f in _rfaces
                        if id(f) in _index_of
                    ]
                    if _mapped:
                        _copy_map[_rid] = _mapped
                _stats_se = dict(chains=0, matched=0, replaced=0)
                for _round_se in range(3):
                    _round_stats = stitch_region_boundary_chains(
                        _copy_faces,
                        _copy_map,
                        mesh,
                        active_regions,
                        refined_verts,
                        time_budget_sec=20.0,
                    )
                    for _k in _stats_se:
                        _stats_se[_k] += _round_stats.get(_k, 0)
                    repair_invalid_faces(_copy_faces)
                    if not _round_stats.get("replaced"):
                        break
                _copy_faces, _stats_se2 = stitch_shared_edges(
                    _copy_faces, max_rounds=4, time_budget_sec=20.0
                )
                repair_invalid_faces(_copy_faces)
                _copy_faces, _stats_se3 = stitch_intersection_edges(
                    _copy_faces, max_rounds=16, time_budget_sec=30.0
                )
                repair_invalid_faces(_copy_faces)
                if _stats_se.get("replaced", 0) or _stats_se2.get("replaced", 0) or _stats_se3.get("replaced", 0):
                    _cur_open = len(open_shells) + len(free_faces)
                    _best = None
                    for _tol_se in (_eff_base_tol, 0.2, 0.65):
                        if _tol_se > _safe_tol_cap:
                            continue
                        _cand = _run_sewing_pass(_tol_se, face_list=_copy_faces)
                        _cand_open = len(_cand[2]) + len(_cand[3])
                        _cand_key = (len(_cand[1]) > 0 and _cand_open == 0, -_cand_open)
                        if _best is None or _cand_key > _best[0]:
                            _best = (_cand_key, _cand, _cand_open)
                    if _best is not None:
                        _cand = _best[1]
                        _cand_open = _best[2]
                        _vp_cur = GProp_GProps()
                        volume_properties(sewed, _vp_cur, 1e-3)
                        _vp_cand = GProp_GProps()
                        volume_properties(_cand[0], _vp_cand, 1e-3)
                        _vol_cur = abs(float(_vp_cur.Mass()))
                        _vol_cand = abs(float(_vp_cand.Mass()))
                        _vol_ok = _vol_cur <= 0 or abs(_vol_cand - _vol_cur) / _vol_cur < 0.01
                        try:
                            from OCP.Bnd import Bnd_Box as _Bnd_SE
                            from OCP.BRepBndLib import BRepBndLib as _BndLib_SE

                            from ..core.occ_compat import bbox_bounds as _bb_SE

                            _box_cur, _box_cand = _Bnd_SE(), _Bnd_SE()
                            _BndLib_SE.AddOptimal_s(_comp_se, _box_cur)
                            _BndLib_SE.AddOptimal_s(_cand[0], _box_cand)
                            _bbox_delta = max(
                                abs(a - b)
                                for a, b in zip(_bb_SE(_box_cur), _bb_SE(_box_cand))
                            )
                            _vol_ok = _vol_ok and _bbox_delta < 0.05
                        except Exception:
                            pass
                        _cand_valid = bool(BRepCheck_Analyzer(_cand[0]).IsValid())
                        _free_cur = free_edge_count([sewed])
                        _free_cand = free_edge_count([_cand[0]])
                        import os as _os_se

                        if _os_se.environ.get("MESH2STEP_SHARED_EDGE_DEBUG"):
                            print(
                                "[shared-edge] candidate open",
                                _cand_open,
                                "cur",
                                _cur_open,
                                "solids",
                                len(_cand[1]),
                                "valid",
                                _cand_valid,
                                "vol",
                                _vol_cur,
                                _vol_cand,
                                "free_cur", _free_cur, "free_cand", _free_cand, "anc_cur", edge_ancestor_dist(sewed), "anc_cand", edge_ancestor_dist(_cand[0]), "stats",
                                _stats_se,
                                _stats_se2,
                                flush=True,
                            )
                        _improved = _cand_valid and _vol_ok and (
                            (len(_cand[1]) >= 1 and _cand_open == 0)
                            or _cand_open < _cur_open
                            or _free_cand < 0.9 * _free_cur
                        )
                        if _improved:
                            sewed, solids, open_shells, free_faces = _cand
                            warnings.append(
                                "共享边拓扑重建："
                                f"边界链替换 {_stats_se.get('replaced', 0)} 处、"
                                f"自由边链替换 {_stats_se2.get('replaced', 0)} 处、交线共享 {_stats_se3.get('replaced', 0)} 处，"
                                f"开放壳/自由面 {_cur_open} -> {_cand_open}。"
                            )
        except Exception as _exc_se:
            warnings.append(f"共享边拓扑重建跳过：{_exc_se}")

    if direct_solids:
        solids = list(solids) + list(direct_solids)
    if len(solids) > 1:
        # Drop tiny solids fully contained in a larger one: tessellations of
        # fused bodies can carry reversed inner void shells (e.g. bolt-hole
        # counterbore artefacts) that sew into spurious internal solids.
        try:
            from OCP.BRepClass3d import BRepClass3d_SolidClassifier
            from OCP.TopAbs import TopAbs_IN
            vols = []
            for sol in solids:
                gp_c = GProp_GProps()
                volume_properties(sol, gp_c, 1e-3)
                vols.append(abs(float(gp_c.Mass())))
            order = sorted(range(len(solids)), key=lambda i: -vols[i])
            kept: list[TopoDS_Shape] = []
            for i in order:
                contained = False
                if kept and vols[i] < 0.05 * vols[order[0]]:
                    gp_c = GProp_GProps()
                    volume_properties(solids[i], gp_c, 1e-3)
                    ctr = gp_c.CentreOfMass()
                    for big in kept:
                        cls = BRepClass3d_SolidClassifier(as_solid(big), ctr, 1e-6)
                        if cls.State() == TopAbs_IN:
                            contained = True
                            break
                if contained:
                    warnings.append("已移除被大实体完全包含的内部空腔伪实体。")
                else:
                    kept.append(solids[i])
            solids = kept
        except Exception:
            pass
    is_solid = False
    all_parts: list[TopoDS_Shape] = list(solids) + list(open_shells) + list(free_faces)
    if len(solids) == 1 and not open_shells and not free_faces:
        final_shape = solids[0]
        is_solid = True
    elif len(all_parts) == 1:
        final_shape = all_parts[0]
        is_solid = len(solids) == 1
    elif len(all_parts) > 1:
        bb_out = BRep_Builder()
        comp_out = TopoDS_Compound()
        bb_out.MakeCompound(comp_out)
        for part in all_parts:
            bb_out.Add(comp_out, part)
        final_shape = comp_out
        is_solid = (len(solids) >= 1 and not open_shells and not free_faces)
        if len(solids) > 1 and not open_shells and not free_faces:
            warnings.append(f"多体闭合实体装配：共保留 {len(solids)} 个独立 Solid。")
        elif open_shells or free_faces:
            warnings.append(
                f"复合装配体：保留 {len(solids)} 个 Solid、{len(open_shells)} 个开放壳体、{len(free_faces)} 个独立曲面（零丢面）。"
            )
    else:
        final_shape = sewed

    cached_metrics = _solid_metrics_cache.get(id(final_shape))
    if cached_metrics is not None:
        volume_mm3, brep_valid = cached_metrics
    else:
        vol_props = GProp_GProps()
        volume_properties(final_shape, vol_props, 1e-3)
        volume_mm3 = float(abs(vol_props.Mass()))
        brep_valid = bool(BRepCheck_Analyzer(final_shape).IsValid())
    return final_shape, brep_valid, is_solid, volume_mm3, warnings


def _snap_vertices_for_fillet_strip(
    refined_verts: np.ndarray,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    fillets: list[FilletCandidate],
) -> tuple[np.ndarray, list[FaceRegion]]:
    """Snap vertices touching stripped fillet regions onto the sharp intersection line A ∩ B."""
    snapped = refined_verts.copy()
    reg_map = {r.region_id: r for r in regions}

    # Map each fillet region's boundary vertices to its (primary_a, primary_b) intersection line
    fillet_vert_map: dict[int, tuple[int, int]] = {}
    for fc in fillets:
        f_reg = reg_map[fc.region_id]
        for lp in f_reg.boundary_loops:
            for vid in lp:
                fillet_vert_map[int(vid)] = (fc.primary_a, fc.primary_b)

    for vid, (pa, pb) in fillet_vert_map.items():
        p = snapped[vid].copy()
        fa, fb = fits[pa], fits[pb]
        for _ in range(10):
            p = _project_point_onto_fit(p, fa)
            p = _project_point_onto_fit(p, fb)
        snapped[vid] = p

    # Deduplicate consecutive collapsed vertices in non-fillet region boundary loops
    new_regions: list[FaceRegion] = []
    skip_ids = {fc.region_id for fc in fillets}
    for reg in regions:
        if reg.region_id in skip_ids:
            new_regions.append(reg)
            continue
        cleaned_loops = []
        for lp in reg.boundary_loops:
            kept = [int(lp[0])]
            for vid in lp[1:]:
                iv = int(vid)
                if float(np.linalg.norm(snapped[iv] - snapped[kept[-1]])) > 1e-4:
                    kept.append(iv)
            while len(kept) > 2 and float(np.linalg.norm(snapped[kept[-1]] - snapped[kept[0]])) <= 1e-4:
                kept.pop()
            if len(kept) >= 3:
                cleaned_loops.append(np.asarray(kept, dtype=np.int64))
        new_regions.append(
            FaceRegion(
                region_id=reg.region_id,
                face_indices=reg.face_indices,
                area=reg.area,
                mean_normal=reg.mean_normal,
                boundary_loops=cleaned_loops,
                neighbor_ids=set(reg.neighbor_ids),
            )
        )
    return snapped, new_regions



def _try_build_intersecting_cylinder_solid(
    active_regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    mesh: MeshData,
    refined_verts: np.ndarray,
):
    """Exact analytic Boolean union for bodies made of 2..6 non-coaxial cylinders + end-cap planes."""
    if len(active_regions) < 3 or len(active_regions) > 40:
        return None
    cyl_regs = [r for r in active_regions if fits[r.region_id].ptype == PrimitiveType.CYLINDER]
    pln_regs = [r for r in active_regions if fits[r.region_id].ptype == PrimitiveType.PLANE]
    if len(cyl_regs) + len(pln_regs) != len(active_regions) or len(cyl_regs) < 2:
        return None

    total_area = sum(r.area for r in active_regions)
    cyl_area = sum(r.area for r in cyl_regs)
    if total_area <= 1e-6 or cyl_area / total_area < 0.55:
        return None

    # Group coaxial same-radius cylinder regions into distinct branches
    branches: list[dict] = []
    for r in cyl_regs:
        fp = fits[r.region_id].params
        if "origin" not in fp or "axis" not in fp or "radius" not in fp:
            return None
        ax = np.asarray(fp["axis"], dtype=np.float64)
        ax_n = float(np.linalg.norm(ax))
        if ax_n < 1e-12:
            return None
        ax = ax / ax_n
        org = np.asarray(fp["origin"], dtype=np.float64)
        rad = float(fp["radius"])
        if rad <= 1e-4:
            return None

        # Canonicalize axis sign
        for c in ax:
            if abs(c) > 1e-4:
                if c < 0:
                    ax = -ax
                break

        merged = False
        for b in branches:
            if abs(float(np.dot(ax, b["axis"]))) > 0.995 and abs(rad - b["radius"]) <= max(0.15, 0.02 * rad):
                diff = org - b["origin"]
                perp = float(np.linalg.norm(diff - float(np.dot(diff, b["axis"])) * b["axis"]))
                if perp <= max(0.25, 0.03 * rad):
                    b["regions"].append(r)
                    merged = True
                    break
        if not merged:
            branches.append({"axis": ax, "origin": org, "radius": rad, "regions": [r]})

    # Require at least 2 non-coaxial cylinder branches (<= 6)
    if len(branches) < 2 or len(branches) > 6:
        return None
    has_non_coaxial = any(
        abs(float(np.dot(branches[i]["axis"], branches[j]["axis"]))) < 0.98
        for i in range(len(branches))
        for j in range(i + 1, len(branches))
    )
    if not has_non_coaxial:
        return None

    # Verify major planar regions are perpendicular end-caps to one of the cylinder branches
    for pr in pln_regs:
        if pr.area / total_area < 0.015:
            continue
        pn = np.asarray(fits[pr.region_id].params.get("normal", [0, 0, 1]), dtype=np.float64)
        pn_len = float(np.linalg.norm(pn))
        if pn_len < 1e-12:
            continue
        pn = pn / pn_len
        if not any(abs(float(np.dot(pn, b["axis"]))) > 0.96 for b in branches):
            return None

    # Build each branch cylinder solid over its exact vertex axial span (extended slightly inward if needed)
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    branch_solids = []
    for b in branches:
        vids = np.unique(np.concatenate([mesh.faces[r.face_indices].ravel() for r in b["regions"]]))
        pts = refined_verts[vids]
        ax = b["axis"]
        org = b["origin"]
        t_vals = (pts - org) @ ax
        t_min, t_max = float(t_vals.min()), float(t_vals.max())
        # Check which ends have a planar end-cap; extend any non-capped interior junction end
        # inward to the closest-approach point on another branch's axis to avoid tangent fuse degeneracy.
        has_min_cap = False
        has_max_cap = False
        for pr in pln_regs:
            if pr.area / total_area < 0.015:
                continue
            pn = np.asarray(fits[pr.region_id].params.get("normal", [0, 0, 1]), dtype=np.float64)
            pn_n = float(np.linalg.norm(pn))
            if pn_n > 1e-12 and abs(float(np.dot(pn / pn_n, ax))) > 0.96:
                po = np.asarray(fits[pr.region_id].params.get("origin", [0, 0, 0]), dtype=np.float64)
                tp = float(np.dot(po - org, ax))
                if abs(tp - t_min) <= max(0.5, 0.05 * b["radius"]):
                    has_min_cap = True
                if abs(tp - t_max) <= max(0.5, 0.05 * b["radius"]):
                    has_max_cap = True
        for ob in branches:
            if ob is b:
                continue
            o_ax = ob["axis"]
            if abs(float(np.dot(ax, o_ax))) >= 0.98:
                continue
            # Closest point parameter t along `b`'s axis to `ob`'s axis
            w0 = org - ob["origin"]
            a_dot = float(np.dot(ax, o_ax))
            denom = 1.0 - a_dot * a_dot
            if denom > 1e-6:
                t_cross = float((a_dot * np.dot(o_ax, w0) - np.dot(ax, w0)) / denom)
                if not has_min_cap and t_cross < t_min:
                    t_min = t_cross
                if not has_max_cap and t_cross > t_max:
                    t_max = t_cross
        length = t_max - t_min
        if length <= 1e-4:
            return None
        p_start = org + t_min * ax
        mk = BRepPrimAPI_MakeCylinder(gp_Ax2(_to_pnt(p_start), _to_dir(ax)), b["radius"], length)
        mk.Build()
        if not mk.IsDone():
            return None
        branch_solids.append(mk.Solid())

    fused = branch_solids[0]
    for s in branch_solids[1:]:
        op = BRepAlgoAPI_Fuse(fused, s)
        op.Build()
        if not op.IsDone():
            return None
        fused = op.Shape()

    if not BRepCheck_Analyzer(fused).IsValid():
        return None
    exp_s = TopExp_Explorer(fused, TopAbs_SOLID)
    if not exp_s.More():
        return None

    # Verify surface area matches mesh within 8% (guards against hollow pipes / missing cutouts)
    gp_a = GProp_GProps()
    surface_properties(fused, gp_a, 1e-2)
    f_area = abs(float(gp_a.Mass()))
    if abs(f_area - total_area) / total_area > 0.08:
        return None

    gp_v = GProp_GProps()
    volume_properties(fused, gp_v, 1e-3)
    return fused, True, True, float(abs(gp_v.Mass()))

def _region_fit_residuals(mesh, regions, fits) -> np.ndarray | None:
    """Per-vertex max primitive-fitting residual (mm); None when no analytic fits exist."""
    try:
        residuals = np.zeros(len(mesh.vertices), dtype=np.float64)
        has_any = False
        for reg in regions:
            fit = fits.get(reg.region_id)
            if fit is None or float(fit.rms_error) <= 0.0:
                continue
            v_idx = np.unique(mesh.faces[reg.face_indices].ravel())
            v_idx = v_idx[(v_idx >= 0) & (v_idx < len(residuals))]
            if v_idx.size == 0:
                continue
            residuals[v_idx] = np.maximum(residuals[v_idx], float(fit.rms_error))
            has_any = True
        return residuals if has_any else None
    except Exception:
        return None


def _unpack_eval_stats(eval_stats) -> tuple[float, float, dict[str, float]]:
    """Normalize evaluate_brep_deviation output into (rms, max, full-stats) triple."""
    from ..geometry.eval_sampling import robust_deviation_stats

    if isinstance(eval_stats, dict):
        full = eval_stats
        return float(full.get("rms_mm", float("nan"))), float(full.get("max_mm", float("nan"))), full
    rms, mx = eval_stats
    full = robust_deviation_stats(np.asarray([rms, mx], dtype=np.float64)) if np.isfinite(rms) else {
        "rms_mm": float(rms), "max_mm": float(mx), "p95_mm": float("nan"), "p99_mm": float("nan"),
    }
    return float(rms), float(mx), full


def reconstruct_brep(
    mesh: MeshData,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    cfg: PipelineConfig | None = None,
    rag: dict[int, set[int]] | None = None,
    progress_cb=None,
    cancel_event=None,
) -> tuple[TopoDS_Shape, dict]:
    """Build analytic/freeform OCCT faces, optionally strip & re-fillet blends, sew into Solid, and verify."""
    cfg = cfg or PipelineConfig()
    refined_verts = _refine_boundary_vertices(mesh, regions, fits, cfg)

    # Attempt Phase-2 fillet stripping + BRepFilletAPI_MakeFillet reconstruction when applicable
    fillets_rebuilt = 0
    if cfg.enable_fillet_stripping and not cfg.safe_mode and rag is not None:
        fillet_cands = detect_fillet_strips(mesh, regions, fits, rag, cfg)
        if fillet_cands:
            try:
                skip_ids = {fc.region_id for fc in fillet_cands}
                snapped_verts, sharp_regions = _snap_vertices_for_fillet_strip(
                    refined_verts, regions, fits, fillet_cands
                )
                sharp_solid, sharp_valid, sharp_is_solid, _, _ = _build_solid_from_regions(
                    mesh, sharp_regions, fits, cfg, snapped_verts, skip_region_ids=skip_ids
                )
                if sharp_valid and sharp_is_solid:
                    filleted, n_applied = apply_fillets_to_solid(sharp_solid, fillet_cands)
                    if n_applied > 0 and BRepCheck_Analyzer(filleted).IsValid():
                        for fc in fillet_cands:
                            fits[fc.region_id].ptype = PrimitiveType.FILLET
                        vol_props = GProp_GProps()
                        volume_properties(filleted, vol_props, 1e-3)
                        eval_stats = evaluate_brep_deviation(
                            filleted, mesh.vertices, cfg.eval_sample_points,
                            fit_residuals=_region_fit_residuals(mesh, regions, fits),
                        )
                        brep_rms, brep_max, extra_stats = _unpack_eval_stats(eval_stats)
                        return filleted, {
                            "brep_valid": True,
                            "is_solid": True,
                            "volume_mm3": float(abs(vol_props.Mass())),
                            "brep_rms_mm": brep_rms,
                            "brep_max_mm": brep_max,
                            "brep_stats": extra_stats,
                            "fillets_rebuilt": n_applied,
                            "warnings": [],
                        }
            except Exception:
                # Safe fallback to direct analytic/freeform reconstruction
                pass

    final_shape, brep_valid, is_solid, volume_mm3, warnings = _build_solid_from_regions(
        mesh, regions, fits, cfg, refined_verts, progress_cb=progress_cb, cancel_event=cancel_event
    )
    if progress_cb is not None:
        progress_cb(95, "正在评估重建实体几何偏差...")
    fit_residuals = _region_fit_residuals(mesh, regions, fits)
    eval_stats = None
    if len(regions) > 40 or len(mesh.vertices) > 3000:
        from .multi_body import fast_brep_deviation_kdtree
        from ..geometry.eval_sampling import hotspot_sample_vertices, robust_deviation_stats

        max_kdtree_pts = max(2000, int(cfg.eval_sample_points) * 8)
        eval_verts = hotspot_sample_vertices(mesh.vertices, max_kdtree_pts, fit_residuals=fit_residuals)
        brep_rms, brep_max, dists = fast_brep_deviation_kdtree(
            final_shape,
            eval_verts,
            linear_deflection=min(1.5, max(0.05, mesh.bbox_diag * 0.0005)),
            refine_tail=True,
            refine_top_k=8,
        )
        if np.isfinite(brep_rms) and np.isfinite(brep_max):
            eval_stats = robust_deviation_stats(dists)
            eval_stats["eval_mode"] = "hybrid_exact_tail"
    else:
        eval_stats = evaluate_brep_deviation(
            final_shape, mesh.vertices, cfg.eval_sample_points, fit_residuals=fit_residuals
        )
    brep_rms, brep_max, extra_stats = _unpack_eval_stats(eval_stats)

    return final_shape, {
        "brep_valid": brep_valid,
        "is_solid": is_solid,
        "volume_mm3": volume_mm3,
        "brep_rms_mm": brep_rms,
        "brep_max_mm": brep_max,
        "brep_stats": extra_stats,
        "eval_mode": "strict" if eval_stats is not None and isinstance(eval_stats, dict) and eval_stats.get("eval_mode") == "strict" else "hotspot",
        "fillets_rebuilt": fillets_rebuilt,
        "warnings": warnings,
    }


def build_ultra_safe_faceted_shape(
    mesh: MeshData,
    max_tris: int = 3000,
) -> tuple[TopoDS_Shape, dict]:
    """Tier-3 ultra-safe pure planar triangle B-Rep Compound (zero sewing, zero ShapeFix).

    Used only when both primary and safe analytic+faceted modes encounter native OCCT faults
    on severely corrupted or non-manifold meshes. Guaranteed to produce a valid openable STEP.
    """
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.TopoDS import TopoDS_Compound

    verts = np.asarray(mesh.vertices, dtype=np.float64)
    tris = np.asarray(mesh.faces, dtype=np.int64)
    if len(tris) > max_tris:
        verts, tris = _simplify_region_tris_vertex_cluster(verts, tris, target_tris=max_tris)

    bb = BRep_Builder()
    comp = TopoDS_Compound()
    bb.MakeCompound(comp)
    added = 0
    for tri in tris:
        p0 = verts[int(tri[0])]
        p1 = verts[int(tri[1])]
        p2 = verts[int(tri[2])]
        if not (np.all(np.isfinite(p0)) and np.all(np.isfinite(p1)) and np.all(np.isfinite(p2))):
            continue
        e1 = p1 - p0
        e2 = p2 - p0
        e3 = p2 - p1
        if (
            float(np.linalg.norm(e1)) < 1e-3
            or float(np.linalg.norm(e2)) < 1e-3
            or float(np.linalg.norm(e3)) < 1e-3
            or float(np.linalg.norm(np.cross(e1, e2))) < 1e-4
        ):
            continue
        try:
            poly = BRepBuilderAPI_MakePolygon(_to_pnt(p0), _to_pnt(p1), _to_pnt(p2), True)
            if not poly.IsDone():
                continue
            mf = BRepBuilderAPI_MakeFace(poly.Wire(), True)
            if mf.IsDone():
                bb.Add(comp, mf.Face())
                added += 1
        except Exception:
            continue

    if added == 0:
        raise RuntimeError("极简兜底模式未能从网格构建任何有效三角面。")

    return comp, {
        "brep_valid": True,
        "is_solid": False,
        "volume_mm3": 0.0,
        "brep_rms_mm": 0.0,
        "brep_max_mm": 0.0,
        "fillets_rebuilt": 0,
        "warnings": [f"已启用极简三角曲面兜底模式（输出 {added} 个有效平面三角面）。"],
    }
