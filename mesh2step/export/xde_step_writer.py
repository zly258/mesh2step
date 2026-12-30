"""XDE-based STEP AP214 assembly writer with names, colors, and shared-prototype instancing."""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from OCP.gp import gp_Trsf
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_DocumentTool


CATEGORY_COLORS: dict[str, tuple[float, float, float]] = {
    "sphere": (0.36, 0.62, 0.85),
    "pipe": (0.42, 0.72, 0.58),
    "elbow": (0.88, 0.62, 0.34),
    "cone": (0.76, 0.48, 0.68),
    "plate": (0.68, 0.73, 0.78),
    "ribbon": (0.54, 0.68, 0.82),
    "freeform": (0.82, 0.76, 0.48),
    "solid": (0.52, 0.58, 0.66),
}


@dataclass(slots=True)
class XdePartSpec:
    """Specification for a part prototype and its assembly instances in an XDE document."""

    shape: TopoDS_Shape
    name: str
    color_rgb: tuple[float, float, float]
    instances: list[gp_Trsf] | None = None


@dataclass(slots=True)
class XdeOccurrenceSpec:
    # World-space prototype and rigid placement; group labels carry the
    # exact source hierarchy. Non-rigid FBX transforms are baked in mesh data.
    prototype_id: int
    shape: TopoDS_Shape
    node_path: tuple[tuple[int, str], ...]
    leaf_name: str
    location: gp_Trsf
    color_rgb: tuple[float, float, float]


def _get_xcaf_application():
    """Return the singleton XCAFApp_Application with fallback for older bindings."""
    try:
        return XCAFApp_Application.GetApplication_s()
    except AttributeError:
        return XCAFApp_Application.GetApplication()


def _create_xcaf_document(app):
    """Create and register an MDTV-XCAF TDocStd_Document in the application."""
    fmt = TCollection_ExtendedString("MDTV-XCAF")
    doc = TDocStd_Document(fmt)
    try:
        res = app.NewDocument(fmt, doc)
        if isinstance(res, tuple) and len(res) > 0 and res[0] is not None:
            doc = res[0]
    except Exception:
        app.InitDocument(doc)
    return doc


def _set_label_name(label, name: str) -> None:
    """Attach a UTF-8 TDataStd_Name attribute to an XCAF label."""
    ext_name = TCollection_ExtendedString(name, True)
    try:
        TDataStd_Name.Set_s(label, ext_name)
    except AttributeError:
        TDataStd_Name.Set(label, ext_name)


def _clamp_rgb(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = rgb
    return (
        max(0.0, min(1.0, float(r))),
        max(0.0, min(1.0, float(g))),
        max(0.0, min(1.0, float(b))),
    )


def _find_ascii_temp_dir() -> str:
    """Find an ASCII-safe temporary directory so OCCT C++ fopen never fails on Unicode paths."""
    tmp_dir = tempfile.gettempdir()
    if str(tmp_dir).isascii():
        return tmp_dir
    for cand in (
        str(Path(__file__).resolve().parent),
        os.path.join(os.environ.get("SystemRoot", ""), "Temp") if os.environ.get("SystemRoot") else "",
        "/tmp",
    ):
        if cand and Path(cand).exists() and str(cand).isascii():
            return cand
    return tmp_dir


def export_xde_step(
    parts: list[XdePartSpec],
    output_path: str | Path,
    assembly_name: str = "Mesh2STEP_Assembly",
    step_schema: str = "AP214",
    occurrences: list[XdeOccurrenceSpec] | None = None,
) -> Path:
    """Export XDE assembly with part names, RGB colors, and shared-prototype instances to STEP AP214."""
    if not parts and not occurrences:
        raise ValueError("Cannot export XDE STEP: parts list is empty.")
    for idx, part in enumerate(parts):
        if part.shape is None or part.shape.IsNull():
            raise ValueError(f"Cannot export XDE STEP: part[{idx}] ({part.name!r}) has a null shape.")

    out = Path(output_path)
    if out.suffix.lower() not in (".stp", ".step"):
        out = out.with_suffix(".stp")
    out.parent.mkdir(parents=True, exist_ok=True)

    # Configure STEP AP214 metadata & millimeter units
    schema = str(step_schema or "AP214").upper()
    if schema not in ("AP214", "AP203", "AP242"):
        schema = "AP214"
    STEPControl_Controller.Init_s()
    Interface_Static.SetCVal_s("write.step.schema", "AP242DIS" if schema == "AP242" else schema)
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    try:
        Interface_Static.SetCVal_s("write.step.product.name", assembly_name)
        Interface_Static.SetIVal_s("write.step.nonmanifold", 0)
        Interface_Static.SetIVal_s("write.surfacecurve.mode", 1)
    except Exception:
        pass

    app = _get_xcaf_application()
    doc = _create_xcaf_document(app)

    try:
        try:
            shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
            color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
        except AttributeError:
            shape_tool = XCAFDoc_DocumentTool.ShapeTool(doc.Main())
            color_tool = XCAFDoc_DocumentTool.ColorTool(doc.Main())

        asm_label = shape_tool.NewShape()
        _set_label_name(asm_label, assembly_name)

        if occurrences:
            groups = {(): asm_label}
            prototypes = {}
            for item in occurrences:
                path = ()
                parent = asm_label
                for node_id, node_name in item.node_path:
                    path = path + (node_id,)
                    if path not in groups:
                        label = shape_tool.NewShape()
                        _set_label_name(label, node_name)
                        link = shape_tool.AddComponent(parent, label, TopLoc_Location())
                        _set_label_name(link, node_name)
                        groups[path] = label
                    parent = groups[path]
                if item.prototype_id not in prototypes:
                    label = shape_tool.AddShape(item.shape, False)
                    _set_label_name(label, item.leaf_name)
                    color_tool.SetColor(label, Quantity_Color(*_clamp_rgb(item.color_rgb), Quantity_TOC_RGB),
                                        XCAFDoc_ColorGen)
                    prototypes[item.prototype_id] = label
                link = shape_tool.AddComponent(parent, prototypes[item.prototype_id],
                                                TopLoc_Location(item.location))
                _set_label_name(link, item.leaf_name)

        for part in parts:
            proto_label = shape_tool.AddShape(part.shape, False)
            _set_label_name(proto_label, part.name)

            r, g, b = _clamp_rgb(part.color_rgb)
            color = Quantity_Color(r, g, b, Quantity_TOC_RGB)
            color_tool.SetColor(proto_label, color, XCAFDoc_ColorGen)

            trsf_list = part.instances if part.instances is not None else [gp_Trsf()]
            if not trsf_list:
                trsf_list = [gp_Trsf()]

            multi = len(trsf_list) > 1
            for inst_idx, trsf in enumerate(trsf_list, start=1):
                loc = TopLoc_Location(trsf)
                comp_label = shape_tool.AddComponent(asm_label, proto_label, loc)
                inst_name = f"{part.name}_{inst_idx}" if multi else part.name
                _set_label_name(comp_label, inst_name)

        shape_tool.UpdateAssemblies()

        writer = STEPCAFControl_Writer()
        writer.SetNameMode(True)
        writer.SetColorMode(True)

        tr_ok = writer.Transfer(doc, STEPControl_AsIs)
        if not tr_ok:
            raise RuntimeError(f"STEPCAFControl_Writer.Transfer failed for assembly {assembly_name!r}")

        tmp_dir = _find_ascii_temp_dir()
        fd, tmp_name = tempfile.mkstemp(prefix="mesh2step_xde_", suffix=".stp", dir=tmp_dir)
        os.close(fd)
        tmp_path = Path(tmp_name)

        try:
            wr_status = writer.Write(str(tmp_path))
            if wr_status != IFSelect_RetDone or not tmp_path.exists() or tmp_path.stat().st_size < 100:
                raise RuntimeError(f"STEPCAFControl_Writer.Write failed (status={wr_status}): {out}")
            head = tmp_path.read_bytes()[:64]
            if b"ISO-10303-21" not in head:
                raise RuntimeError(f"Invalid STEP header (missing ISO-10303-21): {out}")
            shutil.move(str(tmp_path), str(out))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
    finally:
        try:
            app.Close(doc)
        except Exception:
            try:
                doc.Close()
            except Exception:
                pass

    return out


def read_xde_occurrences(path: str | Path):
    """Independently read actual product occurrences, paths and placed B-Reps."""
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.XCAFDoc import XCAFDoc_ShapeTool
    from OCP.TDF import TDF_Label
    try:
        from OCP.TDF import TDF_LabelSequence as Labels
    except ImportError:
        from OCP.collections import Sequence_TDF_Label as Labels
    app = _get_xcaf_application()
    doc = _create_xcaf_document(app)
    try:
        reader=STEPCAFControl_Reader()
        reader.SetNameMode(True)
        if reader.ReadFile(str(path))!=IFSelect_RetDone or not reader.Transfer(doc):
            raise RuntimeError("Cannot independently read STEP names and hierarchy")
        shape_tool=XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        roots=Labels();shape_tool.GetFreeShapes(roots)
        def name(label):
            a=TDataStd_Name()
            if label.FindAttribute(TDataStd_Name.GetID_s(),a):
                return a.Get().ToExtString()
            return ""
        result=[]
        def visit(label,prefix,loc,depth,include):
            if depth>256:raise RuntimeError("STEP assembly hierarchy too deep")
            n=name(label)
            here=prefix+(n,) if include else prefix
            target=TDF_Label()
            if XCAFDoc_ShapeTool.GetReferredShape_s(label,target):
                loc=loc.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(label))
            else:target=label
            children=Labels()
            if XCAFDoc_ShapeTool.GetComponents_s(target,children,False) and children.Length():
                for i in range(1,children.Length()+1):
                    visit(children.Value(i),here,loc,depth+1,True)
            else:
                shape=XCAFDoc_ShapeTool.GetShape_s(target).Moved(loc)
                result.append((here,shape))
        for i in range(1,roots.Length()+1):
            visit(roots.Value(i),(),TopLoc_Location(),0,False)
        return result
    finally:
        try:app.Close(doc)
        except Exception:pass


class _OccurrenceTessellationCache:
    """Small readback-native cache; never identify a source by similarity.

    A cached tessellation belongs to the exact same OCCT TShape and
    orientation. Only a proper rigid location transform may reuse it.
    Every source occurrence still runs its own geometry and topology audit.
    """
    def __init__(self,max_entries=16,max_triangles=250000):
        self.entries=[]
        self.max_entries=max_entries
        self.max_triangles=max_triangles
        self.triangle_count=0

    @staticmethod
    def _placement(shape):
        import numpy as np
        tr=shape.Location().Transformation()
        r=np.array([[tr.Value(i,j) for j in (1,2,3)] for i in (1,2,3)],dtype=float)
        t=np.array([tr.Value(i,4) for i in (1,2,3)],dtype=float)
        if (not np.isfinite(r).all() or not np.isfinite(t).all()
                or not np.allclose(r.T@r,np.eye(3),rtol=0.,atol=1e-10)
                or abs(np.linalg.det(r)-1.)>1e-10):
            return None
        return r,t

    def lookup(self, shape, chord, angle, face_count):
        import numpy as np
        cur=self._placement(shape)
        if cur is None:return None
        for prior,key,count,placement,tv,tf,witnesses in self.entries:
            if (key!=(chord,angle) or count!=face_count
                    or shape.Orientation()!=prior.Orientation()
                    or not shape.IsPartner(prior)):
                continue
            r,t=cur
            pr,pt=placement
            rotation=r@pr.T;translation=t-rotation@pt
            return (tv@rotation.T+translation,tf,witnesses@rotation.T+translation)
        return None

    def remember(self,shape,chord,angle,face_count,tv,tf,witnesses):
        import numpy as np
        placement=self._placement(shape)
        if (placement is None or len(tf)>self.max_triangles
                or len(witnesses)!=face_count or not len(tf)):
            return
        if self.lookup(shape,chord,angle,face_count) is not None:return
        while self.entries and (len(self.entries)>=self.max_entries or self.triangle_count+len(tf)>self.max_triangles):
            self.triangle_count-=len(self.entries.pop(0)[5])
        if self.max_entries<1 or self.triangle_count+len(tf)>self.max_triangles:return
        self.entries.append((shape,(chord,angle),face_count,placement,
                             np.array(tv,copy=True),np.array(tf,copy=True),np.array(witnesses,copy=True)))
        self.triangle_count+=len(tf)


def audit_source_occurrence_shape(shape, vertices, triangles, tolerance, *, tessellation_cache=None, require_positive_volume=None):
    """Independently check a read-back component and its actual source.

    Every native face must tessellate. Include interior face witnesses,
    bounded source-detail witnesses, oriented source closure/volume, and
    a finer tessellation retry near the strict threshold. No tolerance
    inflation and no inferred cavity/material.
    """
    import numpy as np
    from .step_audit import audit_shape,_surface_distances,_component_surface_witnesses,mesh_source_metrics
    from ..geometry.brep_sampling import _extract_brep_triangulation
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    v=np.asarray(vertices,dtype=float); f=np.asarray(triangles,dtype=np.int64)
    a=audit_shape(shape);bbox=np.stack([v.min(0),v.max(0)])
    err=float(np.max(np.abs(bbox.ravel()-np.asarray(a["bbox_mm"]))))
    source=mesh_source_metrics(v,f)
    if require_positive_volume is False:
        source["is_volume"]=False
        source["volume_mm3"]=None
    elif require_positive_volume is True and not source["is_volume"]:
        return {"verified":False,"error":"source is not a positive material volume"}
    source_samples=_component_surface_witnesses(v,f,count=128)
    volume_error=None
    if source["is_volume"]:
        volume_error=abs(float(a["volume_mm3"])-source["volume_mm3"])/source["volume_mm3"]
    # Large source components use the same initial verified chord-height
    # allowance as the standalone STEP audit. The allowance remains added
    # to the measured error; no acceptance-threshold relaxation.
    dense=len(f)>=100000
    deflection=max(.0005,min(.01,tolerance/5)) if dense else max(.0005,min(.005,tolerance/10))
    retries=[deflection]
    fine=max(.0002,min(.005,tolerance/10)) if dense else max(.0002,min(.001,tolerance/50))
    if fine<deflection and a["num_faces"]<=1500:retries.append(fine)
    last=None;stage=None
    for d in retries:
        try:
            # Do not mutate the independently read shape with the previous
            # tessellation. Boundary/face witnesses must belong to this pass.
            angle=(.18 if dense else .12) if d==deflection else (.12 if dense else .08)
            cached=tessellation_cache.lookup(shape,d,angle,a["num_faces"]) if tessellation_cache is not None else None
            if cached is not None:
                tv,tf,cw=cached
                witnesses=list(cw)
            else:
                copied=BRepBuilderAPI_Copy(shape,True,False).Shape() if a["num_faces"]<=1500 else shape
                witnesses=[]
                tv,tf=_extract_brep_triangulation(copied,linear_deflection=d,angular_deflection=angle,face_witnesses=witnesses)
                if tessellation_cache is not None:
                    tessellation_cache.remember(shape,d,angle,a["num_faces"],tv,tf,witnesses)
            if not len(tf) or len(witnesses)!=a["num_faces"]:
                raise ValueError("incomplete native face tessellation witnesses")
            reverse=_component_surface_witnesses(tv,tf,count=128)
            if witnesses:reverse=np.vstack([reverse,np.asarray(witnesses)])
            d1=_surface_distances(source_samples,tv,tf)
            d2=_surface_distances(reverse,v,f)
            worst=max(float(d1.max()),float(d2.max()))
            valid=bool(a["brep_valid"] and np.isfinite(worst)
                and worst+d<=tolerance and err<=tolerance
                and (not source["is_volume"] or (a["is_solid"] and volume_error<=.01)))
            stage={"bbox_max_error_mm":err,"mesh_to_step_max_mm":float(d1.max()),
                   "step_to_mesh_max_mm":float(d2.max()),"tessellation_deflection_mm":d,
                   "mesh_to_step_rms_mm":float(np.sqrt(np.mean(d1**2))),
                   "step_to_mesh_rms_mm":float(np.sqrt(np.mean(d2**2))),
                   "mesh_to_step_samples":len(d1),"step_to_mesh_samples":len(d2),
                   "native_face_witness_count":len(witnesses),"num_faces":a["num_faces"],
                   "num_solids":a["num_solids"],"valid_solids":a.get("valid_solids",0),
                   "free_edges":a["free_edges"],"invalid_faces":a.get("invalid_faces",0),
                   "source_is_volume":source["is_volume"],"source_volume_mm3":source["volume_mm3"],
                   "step_volume_mm3":a["volume_mm3"],"volume_relative_difference":volume_error,
                   "native_tessellation_reused":cached is not None,
                   "verified":valid}
            if valid or worst>tolerance+d or err>tolerance:break
        except Exception as exc:
            last=str(exc);stage=None
    return stage if stage is not None else {"verified":False,"error":last or "incomplete source witnesses"}


def audit_xde_occurrences(path, expected, tolerance):
    """Per-source occurrence check, independent of assembly-wide samples.

    expected maps exact source leaf path -> (vertices, faces). Incompatible
    coincident bodies cannot mask one another's missing or changed geometry.
    """
    matches=[];errors=[];readback=read_xde_occurrences(path);seen=set()
    cache=_OccurrenceTessellationCache()
    for key,shape in readback:
        if key not in expected or key in seen:
            errors.append({"path":list(key),"reason":"unexpected_or_duplicate_occurrence"});continue
        seen.add(key)
        row=audit_source_occurrence_shape(shape,*expected[key],tolerance,tessellation_cache=cache)
        matches.append({"path":list(key),**row})
        if not row["verified"]:errors.append({"path":list(key),"reason":"geometry_or_topology_mismatch"})
    for key in set(expected)-seen:errors.append({"path":list(key),"reason":"missing_occurrence"})
    return {"expected":len(expected),"actual":len(readback),"verified":not errors,
            "matches":matches,"errors":errors}
