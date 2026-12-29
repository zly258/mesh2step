"""Optional, source-verified reduced faceted reference; not CAD reconstruction.

VTK is already an optional desktop dependency. Imports are lazy and the
normal analytic engine does not need or run the reducer.
"""
from __future__ import annotations
import numpy as np


def _witnesses(v, f):
    """One deterministic witness for every vertex, unique edge and face."""
    e=np.concatenate((f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]))
    e=np.unique(np.sort(e,axis=1),axis=0)
    return np.vstack([v,v[e].mean(axis=1),v[f].mean(axis=1)])


def verified_reduced_mesh(mesh, tolerance_mm, *, target_faces=12000):
    """Return a reduced mesh and evidence, or None; no source geometry invented.

    Only one consistently oriented, closed, positive volume is eligible.
    Every source and output vertex/edge midpoint/triangle centroid is
    checked by a native exact closest-triangle query (not continuous
    Hausdorff distance); volume and topology must also agree.
    """
    tol=float(tolerance_mm)
    v=np.ascontiguousarray(mesh.vertices,dtype=np.float64)
    f=np.ascontiguousarray(mesh.faces,dtype=np.int64)
    if not (np.isfinite(tol) and tol>0 and 500<=target_faces<len(f)<=150000
            and np.isfinite(v).all() and (getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied") is not True):
        return None
    # Desktop VTK may be absent for the headless core installation.
    try:
        from vtkmodules.vtkCommonCore import vtkPoints,reference
        from vtkmodules.vtkCommonDataModel import vtkCellArray,vtkPolyData,vtkStaticCellLocator
        from vtkmodules.vtkFiltersCore import vtkQuadricDecimation
        from vtkmodules.util.numpy_support import numpy_to_vtk,numpy_to_vtkIdTypeArray,vtk_to_numpy
    except ImportError:
        return None
    from ..export.step_audit import mesh_source_metrics
    source=mesh_source_metrics(v,f)
    if not source.get("is_volume") or source.get("components")!=1:
        return None
    def poly(vv,ff):
        pts=vtkPoints();pts.SetData(numpy_to_vtk(np.ascontiguousarray(vv),deep=True))
        cells=vtkCellArray()
        offsets=np.arange(0,3*len(ff)+1,3,dtype=np.int64)
        cells.SetData(numpy_to_vtkIdTypeArray(offsets,deep=True),
                      numpy_to_vtkIdTypeArray(np.ascontiguousarray(ff.ravel(),dtype=np.int64),deep=True))
        pd=vtkPolyData();pd.SetPoints(pts);pd.SetPolys(cells)
        return pd
    def max_error(points, target, limit):
        locator=vtkStaticCellLocator();locator.SetDataSet(target);locator.BuildLocator()
        cell=reference(0);sub=reference(0);dist=reference(0.);closest=[0.,0.,0.]
        vals=[]
        for p in points:
            locator.FindClosestPoint(p,closest,cell,sub,dist)
            val=float(dist)**.5
            if not np.isfinite(val) or val>limit:return None
            vals.append(val)
        return {"max_mm":float(np.max(vals)),"p95_mm":float(np.percentile(vals,95)),
                "witness_count":len(vals)}
    try:
        base=poly(v,f)
        reducer=vtkQuadricDecimation();reducer.SetInputData(base)
        reducer.SetTargetReduction(1-target_faces/len(f));reducer.VolumePreservationOn();reducer.Update()
        out=reducer.GetOutput()
        cells=out.GetPolys()
        offsets=np.asarray(vtk_to_numpy(cells.GetOffsetsArray()))
        if np.any(np.diff(offsets)!=3):return None
        ff=np.array(vtk_to_numpy(cells.GetConnectivityArray()),dtype=np.int64).reshape(-1,3)
        vv=np.array(vtk_to_numpy(out.GetPoints().GetData()),dtype=np.float64)
        if not 0<len(ff)<=target_faces or not np.isfinite(vv).all():return None
        reduced=mesh_source_metrics(vv,ff)
        if not reduced.get("is_volume") or reduced.get("components")!=1:return None
        vol=abs(reduced["volume_mm3"]-source["volume_mm3"])/source["volume_mm3"]
        box=float(np.max(np.abs(np.r_[vv.min(0),vv.max(0)]-np.r_[v.min(0),v.max(0)])))
        # Reserve the same tessellation allowance as the final delivery audit.
        limit=tol-max(.001,min(.01,tol/5))
        if limit<=0 or box>tol or vol>.01:return None
        fd=max_error(_witnesses(v,f),out,limit)
        if fd is None:return None
        rd=max_error(_witnesses(vv,ff),base,limit)
        if rd is None:return None
        from ..io.mesh_loader import _build_meshdata_from_vf_fast
        from ..core.types import PipelineConfig
        mm=_build_meshdata_from_vf_fast(vv,ff,PipelineConfig(input_unit="mm"),weld=False)
        if mm is None or not mm.is_watertight or len(mm.faces)!=len(ff):return None
        return mm,{"method":"optional VTK quadric, exact closest-triangle vertex/edge/face witnesses",
                   "source_triangles":len(f),"reduced_triangles":len(ff),
                   "mesh_to_reduced":fd,"reduced_to_mesh":rd,"bbox_max_difference_mm":box,
                   "volume_relative_difference":vol,"reference_only":True}
    except Exception:
        return None


def build_verified_reduced_reference(mesh,cfg):
    """Native closed reference candidate, explicitly reduced, never A/B."""
    result=verified_reduced_mesh(mesh,cfg.rms_threshold_mm)
    if result is None:return None
    reduced,evidence=result
    from .brep_builder import build_ultra_safe_faceted_shape
    shape,info=build_ultra_safe_faceted_shape(reduced,max_tris=len(reduced.faces),max_source_tris=12000)
    if not info.get("exact_faceted_reference_solid") or info.get("source_triangle_coverage")!=len(reduced.faces):
        return None
    info["reduced_reference_evidence"]=evidence
    # Coverage above concerns the reduced mesh, not the original.
    info.pop("exact_faceted_reference_solid",None)
    info.pop("source_triangle_coverage",None)
    info["source_triangles"]=len(mesh.faces)
    info["warnings"]=[f"FACETED_REDUCED: verified reduced C reference {len(mesh.faces)} -> {len(reduced.faces)} triangles; not analytic reconstruction."]
    return shape,info
