"""STEP AP214 shape sanitization, editable region decomposition, and file export."""

from __future__ import annotations

from pathlib import Path

from ..core.occ_compat import (
    BRepCheck_Analyzer,
    as_face, as_shell, as_edge, as_wire,
    IFSelect_RetDone,
    STEPControl_AsIs,
    STEPControl_Writer,
    ShapeFix_Face,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopExp_Explorer,
    TopoDS_Shape,
    set_step_unit_mm,
)


def _sanitize_shape_for_step(shape: TopoDS_Shape) -> TopoDS_Shape:
    """Filter invalid sub-faces while preserving structured multi-part Compound-of-Shells assembly hierarchy."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shell
    from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FACE

    # V8.6: If the shape (Solid, Shell, or Compound of Solids/Shells/Faces) is already 100% BRepCheck-valid,
    # return it untouched so ZERO free faces or sub-solids are ever dropped!
    # Fast path for huge multi-part assemblies (>400 faces): faces are already BRepCheck-validated at build time
    _fcnt = 0
    _fexp = TopExp_Explorer(shape, TopAbs_FACE)
    while _fexp.More():
        _fcnt += 1
        if _fcnt > 400:
            return shape
        _fexp.Next()

    if BRepCheck_Analyzer(shape).IsValid():
        return shape

    # If Compound has any invalid sub-entity, sanitize Solids, Shells, AND free Faces independently!
    if shape.ShapeType() == TopAbs_COMPOUND:
        bb = BRep_Builder()
        asm = TopoDS_Compound()
        bb.MakeCompound(asm)
        kept_any = 0

        sol_exp = TopExp_Explorer(shape, TopAbs_SOLID)
        while sol_exp.More():
            s_in = sol_exp.Current()
            if BRepCheck_Analyzer(s_in).IsValid():
                bb.Add(asm, s_in)
                kept_any += 1
            sol_exp.Next()

        sh_exp = TopExp_Explorer(shape, TopAbs_SHELL, TopAbs_SOLID)
        while sh_exp.More():
            sh_in = as_shell(sh_exp.Current())
            if BRepCheck_Analyzer(sh_in).IsValid():
                bb.Add(asm, sh_in)
                kept_any += 1
            else:
                sh_clean = TopoDS_Shell()
                bb.MakeShell(sh_clean)
                fe = TopExp_Explorer(sh_in, TopAbs_FACE)
                kf = 0
                while fe.More():
                    f = as_face(fe.Current())
                    if not BRepCheck_Analyzer(f).IsValid():
                        sff = ShapeFix_Face(f)
                        sff.FixOrientation()
                        sff.Perform()
                        f = sff.Face()
                    if BRepCheck_Analyzer(f).IsValid():
                        bb.Add(sh_clean, f)
                        kf += 1
                    fe.Next()
                if kf > 0:
                    bb.Add(asm, sh_clean)
                    kept_any += 1
            sh_exp.Next()

        ff_exp = TopExp_Explorer(shape, TopAbs_FACE, TopAbs_SHELL)
        while ff_exp.More():
            f = as_face(ff_exp.Current())
            if not BRepCheck_Analyzer(f).IsValid():
                sff = ShapeFix_Face(f)
                sff.FixOrientation()
                sff.Perform()
                f = sff.Face()
            if BRepCheck_Analyzer(f).IsValid():
                bb.Add(asm, f)
                kept_any += 1
            ff_exp.Next()

        if kept_any > 0:
            return asm

    if shape.ShapeType() != TopAbs_COMPOUND and BRepCheck_Analyzer(shape).IsValid():
        return shape

    shell = TopoDS_Shell()
    bb = BRep_Builder()
    bb.MakeShell(shell)
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    kept = 0
    while exp.More():
        f = as_face(exp.Current())
        if not BRepCheck_Analyzer(f).IsValid():
            sff = ShapeFix_Face(f)
            sff.FixOrientation()
            sff.Perform()
            f = sff.Face()
        if BRepCheck_Analyzer(f).IsValid():
            bb.Add(shell, f)
            kept += 1
        exp.Next()
    return shell if kept > 0 else shape


def _decompose_shape_to_editable_xde_specs(clean_shape: TopoDS_Shape, max_individual_faces: int = 160):
    """Decompose a B-Rep Solid/Shell/Compound into independent named editable CAD faces/shells."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import (
        GeomAbs_BSplineSurface,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_SurfaceOfExtrusion,
        GeomAbs_SurfaceOfRevolution,
        GeomAbs_Torus,
    )
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS, TopoDS_Shell
    from .xde_step_writer import CATEGORY_COLORS, XdePartSpec

    type_map = {
        GeomAbs_Plane: ("Plane", "plate"),
        GeomAbs_Cylinder: ("Cylinder", "pipe"),
        GeomAbs_Cone: ("Cone", "cone"),
        GeomAbs_Sphere: ("Sphere", "sphere"),
        GeomAbs_Torus: ("Torus", "elbow"),
        GeomAbs_BSplineSurface: ("Freeform_NURBS", "freeform"),
        GeomAbs_SurfaceOfRevolution: ("Revolved", "pipe"),
        GeomAbs_SurfaceOfExtrusion: ("Extruded", "ribbon"),
    }

    all_faces = []
    exp = TopExp_Explorer(clean_shape, TopAbs_FACE)
    while exp.More():
        all_faces.append(as_face(exp.Current()))
        exp.Next()

    if len(all_faces) <= 1:
        return []

    specs: list[XdePartSpec] = []
    # Keep all curved/analytic/NURBS faces individual; if too many tiny planar facets exist, group overflow planes cleanly
    if len(all_faces) <= max_individual_faces:
        for idx, fc in enumerate(all_faces, start=1):
            try:
                st = BRepAdaptor_Surface(fc, False).GetType()
            except Exception:
                st = None
            label, cat = type_map.get(st, ("Surface", "freeform"))
            specs.append(
                XdePartSpec(
                    shape=fc,
                    name=f"F{idx:03d}_{label}",
                    color_rgb=CATEGORY_COLORS.get(cat, CATEGORY_COLORS["freeform"]),
                )
            )
        return specs

    # Many faces (e.g. faceted fallback region): keep non-planar surfaces individual, cluster planes into editable groups
    non_planes = []
    planes = []
    for fc in all_faces:
        try:
            st = BRepAdaptor_Surface(fc, False).GetType()
        except Exception:
            st = None
        if st == GeomAbs_Plane:
            planes.append(fc)
        else:
            non_planes.append((fc, st))

    idx = 1
    for fc, st in non_planes[:max_individual_faces]:
        label, cat = type_map.get(st, ("Surface", "freeform"))
        specs.append(
            XdePartSpec(
                shape=fc,
                name=f"F{idx:03d}_{label}",
                color_rgb=CATEGORY_COLORS.get(cat, CATEGORY_COLORS["freeform"]),
            )
        )
        idx += 1

    # Group planar facets into chunks so CAD feature tree stays fast & editable
    chunk_size = max(1, (len(planes) + 39) // 40)
    bb = BRep_Builder()
    for g_idx in range(0, len(planes), chunk_size):
        chunk = planes[g_idx : g_idx + chunk_size]
        if len(chunk) == 1:
            sh_part = chunk[0]
        else:
            sh_part = TopoDS_Shell()
            bb.MakeShell(sh_part)
            for fc in chunk:
                bb.Add(sh_part, fc)
        specs.append(
            XdePartSpec(
                shape=sh_part,
                name=f"PlaneGroup_{g_idx // chunk_size + 1:02d}",
                color_rgb=CATEGORY_COLORS["plate"],
            )
        )
    return specs



def _rebuild_faces_from_pcurves(shape):
    """Rebuild every face from its trimmed p-curves on the same surface.

    STEP AP214 does not store per-edge tolerances.  Faces whose 3D edge
    curves deviate from the surface (masked in memory by raised sewing
    tolerances) shift on read-back and can self-intersect, especially
    narrow sliver faces.  Rebuilding edges from p-curves makes the 3D
    curve lie on the surface by construction, so the round trip is
    stable.  This dissolves shared-edge topology, so it is only used as
    a repair when the written file reads back invalid.
    Returns (compound, rebuilt_count) or (None, 0).
    """
    try:
        from OCP.BRep import BRep_Builder, BRep_Tool
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
        from OCP.BRepGProp import BRepGProp
        from OCP.Geom2d import Geom2d_TrimmedCurve
        from OCP.GProp import GProp_GProps
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Wire
        from OCP.BRepLib import BRepLib

        def area(face):
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props)
            return float(props.Mass())

        faces = []
        exp = TopExp_Explorer(shape, TopAbs_FACE)
        while exp.More():
            faces.append(as_face(exp.Current()))
            exp.Next()
        if not faces:
            return None, 0
        builder = BRep_Builder()
        comp = TopoDS_Compound()
        builder.MakeCompound(comp)
        rebuilt = 0
        for face in faces:
            new_face = None
            try:
                loc = TopLoc_Location()
                surf = BRep_Tool.Surface_s(face, loc)
                from OCP.BRepAdaptor import BRepAdaptor_Curve2d
                from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
                from OCP.BRepTools import BRepTools_WireExplorer
                from OCP.TopAbs import TopAbs_REVERSED

                wires = []
                wexp = TopExp_Explorer(face, TopAbs_WIRE)
                while wexp.More():
                    wire = as_wire(wexp.Current())
                    make_wire = BRepBuilderAPI_MakeWire()
                    wire_exp = BRepTools_WireExplorer(wire, face)
                    while wire_exp.More():
                        edge = as_edge(wire_exp.Current())
                        pcurve = BRep_Tool.CurveOnSurface_s(edge, face, 0.0, 0.0)
                        if pcurve is None:
                            raise RuntimeError("no pcurve")
                        adaptor2d = BRepAdaptor_Curve2d(edge, face)
                        trimmed = Geom2d_TrimmedCurve(
                            pcurve,
                            adaptor2d.FirstParameter(),
                            adaptor2d.LastParameter(),
                        )
                        maker = BRepBuilderAPI_MakeEdge(trimmed, surf)
                        if not maker.IsDone():
                            raise RuntimeError("make edge failed")
                        new_edge = maker.Edge()
                        if edge.Orientation() == TopAbs_REVERSED:
                            new_edge = as_edge(new_edge.Reversed())
                        make_wire.Add(new_edge)
                        wire_exp.Next()
                    wires.append(make_wire.Wire())
                    wexp.Next()
                if not wires:
                    raise RuntimeError("no wires")
                face_maker = BRepBuilderAPI_MakeFace(surf, wires[0], True)
                for extra in wires[1:]:
                    face_maker.Add(extra)
                if not face_maker.IsDone():
                    raise RuntimeError("make face failed")
                candidate = face_maker.Face()
                BRepLib.BuildCurves3d_s(candidate)
                from OCP.TopAbs import TopAbs_REVERSED as _REV

                if face.Orientation() == _REV:
                    candidate.Reverse()
                area0, area1 = area(face), area(candidate)
                if BRepCheck_Analyzer(candidate).IsValid() and (
                    area0 <= 0 or abs(area1 - area0) / area0 < 0.02
                ):
                    new_face = candidate
                    rebuilt += 1
            except Exception:
                new_face = None
            builder.Add(comp, new_face if new_face is not None else face)
        return comp, rebuilt
    except Exception:
        return None, 0


def _readback_invalid_faces(path):
    """Count invalid faces in a written STEP file; -1 if unreadable."""
    try:
        from OCP.IFSelect import IFSelect_RetDone as _Done
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_FACE as _FACE

        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != _Done or not reader.TransferRoots():
            return -1
        shape = reader.OneShape()
        invalid = 0
        exp = TopExp_Explorer(shape, _FACE)
        while exp.More():
            if not BRepCheck_Analyzer(exp.Current()).IsValid():
                invalid += 1
            exp.Next()
        return invalid
    except Exception:
        return -1


def _roundtrip_repair(out, clean_shape):
    """If the written STEP reads back with invalid faces, rewrite it from
    p-curve-rebuilt faces and keep the rewrite only if it reads back
    fully valid.  Returns True when the file was repaired."""
    try:
        from .step_audit import audit_shape, audit_step

        original = audit_step(out)
        if not original.get("readable") or original.get("invalid_faces", 0) <= 0:
            return False
        source = audit_shape(clean_shape)
        # Face-wise reconstruction breaks shared edges and assembly identity.
        # Only allow it on intentionally independent loose faces, not on
        # a solid/shell/assembly or a source that has shared topology.
        if source["num_solids"] or source["num_shells"] or source["num_faces"] != source["loose_faces"]:
            return False
        rebuilt_shape, rebuilt = _rebuild_faces_from_pcurves(clean_shape)
        if rebuilt_shape is None or rebuilt == 0:
            return False
        import tempfile

        fd, tmp_name = tempfile.mkstemp(prefix="mesh2step_repair_", suffix=".stp")
        import os
        import shutil

        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            writer = STEPControl_Writer()
            if writer.Transfer(rebuilt_shape, STEPControl_AsIs) != IFSelect_RetDone:
                return False
            if writer.Write(str(tmp_path)) != IFSelect_RetDone:
                return False
            candidate = audit_step(tmp_path)
            if not candidate.get("brep_valid"):
                return False
            if candidate["num_faces"] != source["num_faces"] or candidate["num_solids"] != source["num_solids"]:
                return False
            if candidate["free_edges"] > original["free_edges"]:
                return False
            if max(abs(a-b) for a,b in zip(candidate["bbox_mm"], source["bbox_mm"])) > 0.05:
                return False
            if abs(candidate["surface_area_mm2"]-source["surface_area_mm2"]) > max(1e-9, source["surface_area_mm2"]*0.01):
                return False
            shutil.move(str(tmp_path), str(out))
            return True
        finally:
            if tmp_path.exists():
                tmp_path.unlink()
    except Exception:
        return False



def _native_identity_groups(children):
    """Group only actual instances of the same native TShape.

    Independently reconstructed shapes may have similar samples and
    dimensions but different small holes, radii or face trims. Approximate
    grouping is not a valid STEP export transformation. Explicitly
    verified source-mesh instances are separately provided by the assembly
    reconstruction caller; this route groups only native identity.
    """
    from OCP.gp import gp_Trsf
    groups=[]
    for i,child in enumerate(children):
        placed=False
        for j,instances in groups:
            proto=children[j]
            if not child.IsPartner(proto) or child.Orientation()!=proto.Orientation():
                continue
            tr=child.Location().Transformation().Multiplied(proto.Location().Transformation().Inverted())
            if tr.IsNegative() or abs(tr.ScaleFactor()-1.)>1e-12:continue
            instances.append((i,tr));placed=True;break
        if not placed:groups.append((i,[(i,gp_Trsf())]))
    return groups

def export_step(
    shape: TopoDS_Shape,
    output_path: str | Path,
    use_xde: bool = True,
    export_style: str = "single_solid",
    step_schema: str = "AP214",
    prebuilt_xde_groups: list[tuple[TopoDS_Shape, list]] | None = None,
) -> None:
    """Export TopoDS_Shape to strict standard STEP AP214 (.stp) in millimeters (Windows Unicode-path safe).

    export_style:
      - "editable_regions": Decompose into individual named editable CAD surfaces/shells via XDE STEP.
      - "split_bodies": Export disconnected solids/shells as independent named sub-parts via XDE STEP.
      - "single_solid": Classic unified solid (or XDE assembly if shape is already a multi-part Compound).
    """
    import os
    import shutil
    import tempfile

    if shape is None or shape.IsNull():
        raise RuntimeError("无法导出 STP：当前 B-Rep 几何为空，请先执行“一键重建”。")

    out = Path(output_path)
    if out.suffix.lower() not in (".stp", ".step"):
        out = out.with_suffix(".stp")
    out.parent.mkdir(parents=True, exist_ok=True)
    set_step_unit_mm()

    clean_shape = _sanitize_shape_for_step(shape)
    # Sanitization may repair a face, but must never make an invalid face
    # disappear. A smaller "valid" model with missing source geometry is
    # not a successful conversion. Return a clear failure so the caller
    # can retry through bounded source-preserving reconstruction.
    if not clean_shape.IsSame(shape):
        from OCP.TopAbs import TopAbs_FACE
        def face_count(s):
            e=TopExp_Explorer(s,TopAbs_FACE);n=0
            while e.More():n+=1;e.Next()
            return n
        before,after=face_count(shape),face_count(clean_shape)
        if before!=after:
            raise RuntimeError(f"STEP sanitization changed face count ({before} -> {after}); export refused to prevent missing geometry")
    if use_xde:
        try:
            from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_SHELL, TopAbs_SOLID
            from OCP.TopoDS import TopoDS_Iterator
            from ..reconstructors.component_analyzer import infer_component_semantics
            from .xde_step_writer import CATEGORY_COLORS, XdePartSpec, export_xde_step

            if export_style == "editable_regions":
                specs = _decompose_shape_to_editable_xde_specs(clean_shape)
                if len(specs) >= 2:
                    export_xde_step(specs, out, assembly_name=out.stem or "Mesh2STEP_Editable", step_schema=step_schema)
                    return

            if prebuilt_xde_groups and export_style != "editable_regions":
                specs = []
                for proto_shape, trsf_list in prebuilt_xde_groups:
                    sem_name, cat_key = infer_component_semantics(proto_shape)
                    color = CATEGORY_COLORS.get(cat_key, CATEGORY_COLORS["freeform"])
                    inst_trfs = trsf_list if len(trsf_list) > 1 else None
                    specs.append(XdePartSpec(shape=proto_shape, name=sem_name, color_rgb=color, instances=inst_trfs))
                if specs:
                    export_xde_step(specs, out, assembly_name=out.stem or "Mesh2STEP_Assembly", step_schema=step_schema)
                    return

            if export_style == "split_bodies" or clean_shape.ShapeType() == TopAbs_COMPOUND:
                children: list[TopoDS_Shape] = []
                if clean_shape.ShapeType() == TopAbs_COMPOUND:
                    it = TopoDS_Iterator(clean_shape)
                    while it.More():
                        children.append(it.Value())
                        it.Next()
                else:
                    for stype in (TopAbs_SOLID, TopAbs_SHELL):
                        exp = TopExp_Explorer(clean_shape, stype)
                        while exp.More():
                            children.append(exp.Current())
                            exp.Next()
                        if children:
                            break
                if 2 <= len(children) <= 400:
                    # An open reference is a compound of actual native
                    # faces/shells, not multiple interchangeable parts.
                    # Approximate component clustering (even .01 mm)
                    # can enlarge a microscopic cap or substitute a
                    # different support cylinder. Such surfaces must
                    # be exported as their original geometry. Only
                    # independent valid closed solids enter instancing.
                    closed_bodies=all(c.ShapeType()==TopAbs_SOLID and BRepCheck_Analyzer(c).IsValid()
                                      for c in children)
                    if not closed_bodies:
                        if export_style=="single_solid":
                            # Preserve original compound without XDE
                            # instance transforms or approximate prototypes.
                            raise ValueError("open/surface compound must use native STEP")
                        from OCP.gp import gp_Trsf
                        groups=[(i,[(i,gp_Trsf())]) for i in range(len(children))]
                    else:
                        groups=_native_identity_groups(children)
                    specs = []
                    for proto_idx, inst_list in groups:
                        proto_shape = children[proto_idx]
                        sem_name, cat_key = infer_component_semantics(proto_shape)
                        color = CATEGORY_COLORS.get(cat_key, CATEGORY_COLORS["freeform"])
                        trsf_list = [tr for _, tr in inst_list] if len(inst_list) > 1 else None
                        specs.append(XdePartSpec(shape=proto_shape, name=sem_name, color_rgb=color, instances=trsf_list))
                    export_xde_step(specs, out, assembly_name=out.stem or "Mesh2STEP_Assembly", step_schema=step_schema)
                    return
        except Exception:
            pass

    # Configure strict STEP AP214 metadata for maximum Inventor / SolidWorks / Mayo / FreeCAD compatibility
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_Controller
    try:
        # Static parameters only register after the STEP controller initializes;
        # setting write.step.schema before this silently fails and yields AP214.
        STEPControl_Controller.Init_s()
        _schema = str(step_schema or "AP214").upper()
        if _schema not in ("AP214", "AP203", "AP242"):
            _schema = "AP214"
        Interface_Static.SetCVal_s("write.step.schema", "AP242DIS" if _schema == "AP242" else _schema)
        Interface_Static.SetCVal_s("write.step.unit", "MM")
        Interface_Static.SetCVal_s("write.step.product.name", "Mesh2STEP_Model")
        Interface_Static.SetIVal_s("write.step.nonmanifold", 0)
        Interface_Static.SetIVal_s("write.surfacecurve.mode", 1)
    except Exception:
        pass

    writer = STEPControl_Writer()
    tr_status = writer.Transfer(clean_shape, STEPControl_AsIs)
    if tr_status != IFSelect_RetDone:
        raise RuntimeError(f"STP 拓扑转换失败 (status={tr_status})")

    # Write to a pure-ASCII temp path first so OCCT C++ fopen never fails on Windows Chinese/Unicode paths
    tmp_dir = tempfile.gettempdir()
    if not str(tmp_dir).isascii():
        for cand in (str(Path(__file__).resolve().parent), os.environ.get("SystemRoot", "") + "\\Temp"):
            if cand and Path(cand).exists() and str(cand).isascii():
                tmp_dir = cand
                break
    fd, tmp_name = tempfile.mkstemp(prefix="mesh2step_out_", suffix=".stp", dir=tmp_dir)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        status = writer.Write(str(tmp_path))
        if status != IFSelect_RetDone or not tmp_path.exists() or tmp_path.stat().st_size < 100:
            raise RuntimeError(f"STP 文件写入失败 (status={status})：{out}")
        # Sanity-check STEP ISO-10303-21 framing before finalizing
        head = tmp_path.read_bytes()[:64]
        if b"ISO-10303-21" not in head:
            raise RuntimeError(f"STP 文件头异常：{out}")
        shutil.move(str(tmp_path), str(out))
        _roundtrip_repair(out, clean_shape)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
