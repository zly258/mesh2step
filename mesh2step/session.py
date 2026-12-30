"""Interactive semi-automatic reverse engineering session controller for GUI & API."""

from __future__ import annotations

from collections import Counter, defaultdict
import os
from pathlib import Path
from typing import Any

import numpy as np

from .export.step_exporter import export_step
from .reconstructors.analytic_faces import evaluate_brep_deviation
from .reconstructors.brep_builder import reconstruct_brep
from .geometry.fitting import _fit_cone, _fit_cylinder, _fit_plane, _fit_sphere, fit_region_primitive
from .io.mesh_loader import load_and_preprocess,effective_geometry_config
from .core.occ_compat import (
    BRepBuilderAPI_MakeVertex,
    BRepExtrema_DistShapeShape,
    BRepMesh_IncrementalMesh,
    TopoDS_Shape,
    gp_Pnt,
)
from .geometry.regularization import regularize_primitives
from .geometry.segmentation import extract_boundary_loops as _extract_boundary_loops, segment_mesh
from .core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType, ReconstructionReport


class ReverseEngineeringSession:
    """Stateful session managing mesh, editable regions, forced primitive types, B-Rep, and error heatmap."""

    def __init__(self, cfg: PipelineConfig | None = None) -> None:
        self.cfg: PipelineConfig = cfg or PipelineConfig()
        self.input_path: str = ""
        self.mesh: MeshData | None = None
        self.regions: list[FaceRegion] = []
        self.rag: dict[int, set[int]] = {}
        self.face_labels: np.ndarray | None = None
        self.fits: dict[int, PrimitiveFit] = {}
        self.forced_types: dict[int, PrimitiveType] = {}
        self.shape: TopoDS_Shape | None = None
        self._cached_step_path: str | None = None
        self._las_cached_mesh_path: str | None = None
        self.brep_info: dict[str, Any] = {}
        self.vertex_errors_mm: np.ndarray | None = None
        self.regularization_summary: dict[str, Any] = {}
        self._undo_stack: list[tuple[np.ndarray, dict[int, PrimitiveType]]] = []
        self._redo_stack: list[tuple[np.ndarray, dict[int, PrimitiveType]]] = []

    def load_mesh_preview(self, path: str | Path, cfg: PipelineConfig | None = None) -> MeshData:
        """Ultra-fast (<0.2s) preview-only load for large industrial FBX/STL without blocking on fitting."""
        if cfg is not None:
            self.cfg = cfg
        self.input_path = str(path)
        from .io.mesh_loader import load_mesh_with_fbx_bridge

        raw = load_mesh_with_fbx_bridge(path, self.cfg.input_unit)
        v = np.asarray(raw.vertices, dtype=np.float64)
        f = np.asarray(raw.faces, dtype=np.int64)
        v0, v1, v2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
        cross = np.cross(v1 - v0, v2 - v0)
        areas = 0.5 * np.linalg.norm(cross, axis=1)
        normals = cross / (2.0 * areas[:, None] + 1e-12)
        centroids = (v0 + v1 + v2) / 3.0
        diag = float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))) if len(v) > 0 else 1.0

        self.mesh = MeshData(
            vertices=v,
            faces=f,
            face_normals=normals,
            face_areas=areas,
            face_centroids=centroids,
            face_adjacency=np.zeros((0, 2), dtype=np.int64),
            face_adjacency_angles=np.zeros((0,), dtype=np.float64),
            face_adjacency_edges=np.zeros((0, 2), dtype=np.int64),
            sharp_edge_mask=np.zeros((0,), dtype=bool),
            bbox_diag=diag,
            is_watertight=False,
        )
        self.regions = []
        self.rag = {}
        self.face_labels = None
        self.fits = {}
        self.forced_types.clear()
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.shape = None
        self._cached_step_path = None
        self._las_cached_mesh_path = None
        self.brep_info = {}
        self.vertex_errors_mm = None
        self.regularization_summary = {}
        return self.mesh

    def run_segment_and_fit(self, cfg: PipelineConfig | None = None, progress_cb=None, cancel_event=None) -> list[FaceRegion]:
        """Run full preprocessing, segmentation, and analytic fitting with live progress callbacks."""
        if not self.input_path:
            raise RuntimeError("No mesh file loaded.")
        orig_path = self.input_path
        src_path = (
            self._las_cached_mesh_path
            if (self._las_cached_mesh_path and Path(self._las_cached_mesh_path).is_file())
            else orig_path
        )
        regs = self.load_mesh(src_path, cfg or self.cfg, progress_cb=progress_cb, cancel_event=cancel_event)
        self.input_path = orig_path
        return regs

    def load_mesh(self, path: str | Path, cfg: PipelineConfig | None = None, progress_cb=None, cancel_event=None) -> list[FaceRegion]:
        """Load mesh, segment into regions, fit primitives, and optionally regularize."""
        if cfg is not None:
            self.cfg = cfg
        self.input_path = str(path)
        if progress_cb: progress_cb(8, '步骤 1/4：预处理网格与提取特征边...')
        self.mesh = load_and_preprocess(path, self.cfg)
        if cancel_event and cancel_event.is_set(): raise RuntimeError('用户已取消任务')
        if progress_cb: progress_cb(20, '步骤 2/4：区域生长分割...')
        self.regions, self.rag, self.face_labels = segment_mesh(self.mesh, effective_geometry_config(self.mesh,self.cfg))
        self.forced_types.clear()
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.shape = None
        self._cached_step_path = None
        self.vertex_errors_mm = None
        self.refit_all(progress_cb=progress_cb, cancel_event=cancel_event, automatic_refinement=True)
        return self.regions

    def _rebuild_regions_from_labels(self) -> None:
        """Recompute FaceRegion list and RAG cleanly after manual merge/split."""
        assert self.mesh is not None and self.face_labels is not None
        unique_labels = np.unique(self.face_labels)
        remap = {int(old): new for new, old in enumerate(unique_labels)}
        self.face_labels = np.asarray([remap[int(x)] for x in self.face_labels], dtype=np.int64)

        # Remap forced_types to new contiguous IDs
        new_forced: dict[int, PrimitiveType] = {}
        for old_id, ptype in self.forced_types.items():
            if old_id in remap:
                new_forced[remap[old_id]] = ptype
        self.forced_types = new_forced

        rag: dict[int, set[int]] = {i: set() for i in range(len(unique_labels))}
        for f0, f1 in self.mesh.face_adjacency:
            r0, r1 = int(self.face_labels[f0]), int(self.face_labels[f1])
            if r0 != r1:
                rag[r0].add(r1)
                rag[r1].add(r0)
        self.rag = rag

        regions: list[FaceRegion] = []
        for rid in range(len(unique_labels)):
            f_idx = np.where(self.face_labels == rid)[0]
            r_area = float(self.mesh.face_areas[f_idx].sum())
            w_normal = (self.mesh.face_normals[f_idx] * self.mesh.face_areas[f_idx, None]).sum(axis=0)
            n_norm = float(np.linalg.norm(w_normal))
            mean_normal = w_normal / n_norm if n_norm > 1e-12 else self.mesh.face_normals[f_idx[0]]
            loops = _extract_boundary_loops(self.mesh, f_idx)
            regions.append(
                FaceRegion(
                    region_id=rid,
                    face_indices=f_idx,
                    area=r_area,
                    mean_normal=mean_normal,
                    boundary_loops=loops,
                    neighbor_ids=set(rag[rid]),
                )
            )
        self.regions = regions

    def _fit_with_override(self, reg: FaceRegion) -> PrimitiveFit:
        """Fit a single region, honoring any user-forced PrimitiveType override."""
        assert self.mesh is not None
        override = self.forced_types.get(reg.region_id)
        if override is None:
            fit = fit_region_primitive(self.mesh, reg, effective_geometry_config(self.mesh,self.cfg))
            if self.cfg.enable_freeform_fallback and fit.rms_error > self.cfg.rms_threshold_mm * 1.5:
                fit.ptype = PrimitiveType.FREEFORM
            return fit

        f_idx = reg.face_indices
        v_idx = np.unique(self.mesh.faces[f_idx].ravel())
        pts = self.mesh.vertices[v_idx]
        centroids = self.mesh.face_centroids[f_idx]
        normals = self.mesh.face_normals[f_idx]
        areas = self.mesh.face_areas[f_idx]

        fit: PrimitiveFit | None = None
        if override == PrimitiveType.PLANE:
            fit = _fit_plane(pts, centroids, normals, areas)
        elif override == PrimitiveType.CYLINDER:
            fit = _fit_cylinder(pts, centroids, normals, areas, self.mesh.bbox_diag)
        elif override == PrimitiveType.CONE:
            fit = _fit_cone(pts, centroids, normals, areas, self.mesh.bbox_diag, self.cfg.cone_min_half_angle_deg)
        elif override == PrimitiveType.SPHERE:
            fit = _fit_sphere(pts, centroids, normals, areas, self.mesh.bbox_diag)
        elif override == PrimitiveType.FREEFORM:
            fit = _fit_plane(pts, centroids, normals, areas)
            fit.ptype = PrimitiveType.FREEFORM

        if fit is None:
            fit = fit_region_primitive(self.mesh, reg, self.cfg)
        fit.region_id = reg.region_id
        return fit

    def refit_all(self, progress_cb=None, cancel_event=None, *, automatic_refinement=False) -> dict[int, PrimitiveFit]:
        """Refit all regions and apply global regularization if enabled."""
        assert self.mesh is not None
        total = max(len(self.regions), 1)
        fits = {}
        for i, reg in enumerate(self.regions):
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("用户已取消任务")
            if progress_cb and (i % max(1, total // 20) == 0 or i == total - 1):
                progress_cb(25 + int(25 * (i + 1) / total), f"步骤 3/4：拟合解析面 ({i + 1}/{total})...")
            fits[reg.region_id] = self._fit_with_override(reg)
        if automatic_refinement:
            from .geometry.region_refinement import refine_automatic_regions
            self.regions, fits, self.rag, self.face_labels = refine_automatic_regions(
                self.mesh, self.regions, fits, effective_geometry_config(self.mesh,self.cfg)
            )
        self.fits = fits
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("用户已取消任务")
        if self.cfg.enable_regularization:
            stats = regularize_primitives(self.mesh, self.regions, self.fits, effective_geometry_config(self.mesh,self.cfg))
            self.regularization_summary = {
                "parallel_snapped": stats.parallel_snapped,
                "orthogonal_snapped": stats.orthogonal_snapped,
                "coaxial_snapped": stats.coaxial_snapped,
                "coplanar_snapped": stats.coplanar_snapped,
                "max_angle_correction_deg": round(stats.max_angle_correction_deg, 4),
            }
        else:
            self.regularization_summary = {}
        return self.fits

    def _push_undo(self) -> None:
        if self.face_labels is not None:
            self._undo_stack.append((self.face_labels.copy(), dict(self.forced_types)))
            if len(self._undo_stack) > 30:
                self._undo_stack.pop(0)
            self._redo_stack.clear()

    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    def undo(self) -> bool:
        if not self._undo_stack or self.face_labels is None:
            return False
        self._redo_stack.append((self.face_labels.copy(), dict(self.forced_types)))
        labels, forced = self._undo_stack.pop()
        self.face_labels = labels
        self.forced_types = forced
        self._rebuild_regions_from_labels()
        self.refit_all()
        self.shape = None
        self._cached_step_path = None
        return True

    def redo(self) -> bool:
        if not self._redo_stack or self.face_labels is None:
            return False
        self._undo_stack.append((self.face_labels.copy(), dict(self.forced_types)))
        labels, forced = self._redo_stack.pop()
        self.face_labels = labels
        self.forced_types = forced
        self._rebuild_regions_from_labels()
        self.refit_all()
        self.shape = None
        self._cached_step_path = None
        return True

    def update_region_radius(self, region_id: int, new_radius: float) -> PrimitiveFit:
        """Directly edit fitted radius (mm) for cylinder/sphere/torus region and invalidate B-Rep."""
        if region_id not in self.fits:
            raise KeyError(f"Region {region_id} not found")
        fit = self.fits[region_id]
        if "radius" in fit.params:
            fit.params["radius"] = float(new_radius)
        elif "minor_radius" in fit.params:
            fit.params["minor_radius"] = float(new_radius)
        else:
            raise ValueError(f"Region {region_id} ({fit.ptype.value}) has no editable radius parameter.")
        self.shape = None
        self._cached_step_path = None
        return fit

    def merge_regions(self, region_ids: list[int]) -> int:
        """Merge >=2 selected regions into a single region and refit."""
        assert self.mesh is not None and self.face_labels is not None
        unique_ids = sorted(set(int(r) for r in region_ids))
        if len(unique_ids) < 2:
            raise ValueError("Select at least 2 regions to merge.")
        self._push_undo()
        target = unique_ids[0]
        for rid in unique_ids[1:]:
            self.face_labels[self.face_labels == rid] = target
            self.forced_types.pop(rid, None)
        self._rebuild_regions_from_labels()
        self.refit_all()
        self.shape = None
        self._cached_step_path = None
        return target

    def split_region(self, region_id: int) -> tuple[int, int]:
        """Split a region into 2 sub-regions along its dominant normal/spatial PCA axis."""
        assert self.mesh is not None and self.face_labels is not None
        f_idx = np.where(self.face_labels == region_id)[0]
        if len(f_idx) < 4:
            raise ValueError(f"Region {region_id} has too few faces ({len(f_idx)}) to split.")

        # Try splitting by face normals first (separates merged faces with different orientations)
        normals = self.mesh.face_normals[f_idx]
        n_centered = normals - normals.mean(axis=0)
        normal_spread = float(np.sqrt(np.mean(np.sum(n_centered * n_centered, axis=1))))

        if normal_spread > 0.08:
            _, _, vt = np.linalg.svd(n_centered, full_matrices=False)
            proj = n_centered @ vt[0]
        else:
            # Otherwise split spatially along longest principal centroid axis
            centroids = self.mesh.face_centroids[f_idx]
            c_centered = centroids - centroids.mean(axis=0)
            _, _, vt = np.linalg.svd(c_centered, full_matrices=False)
            proj = c_centered @ vt[0]

        median = float(np.median(proj))
        mask_b = proj > median
        if not np.any(mask_b) or np.all(mask_b):
            mask_b = np.arange(len(f_idx)) >= (len(f_idx) // 2)

        self._push_undo()
        new_label = int(self.face_labels.max()) + 1
        self.face_labels[f_idx[mask_b]] = new_label
        self.forced_types.pop(region_id, None)
        self._rebuild_regions_from_labels()
        self.refit_all()
        self.shape = None
        self._cached_step_path = None
        return region_id, len(self.regions) - 1

    def force_primitive_type(self, region_id: int, ptype: PrimitiveType | None) -> PrimitiveFit:
        """Force a specific PrimitiveType (or None to revert to automatic) and refit."""
        self._push_undo()
        if ptype is None:
            self.forced_types.pop(region_id, None)
        else:
            self.forced_types[region_id] = ptype
        self.refit_all()
        self.shape = None
        self._cached_step_path = None
        return self.fits[region_id]

    def has_rebuilt_result(self) -> bool:
        return (self.shape is not None) or (
            bool(self._cached_step_path) and Path(self._cached_step_path).is_file()
        )

    def has_manual_edits(self) -> bool:
        return bool(self.forced_types) or bool(self._undo_stack)

    def rebuild_brep(self, progress_cb=None, cancel_event=None) -> dict[str, Any]:
        """Reconstruct OCCT B-Rep solid/compound from current regions and fits."""
        assert self.mesh is not None
        self._cached_step_path = None
        self.shape, self.brep_info = reconstruct_brep(
            self.mesh, self.regions, self.fits, self.cfg, rag=self.rag,
            progress_cb=progress_cb, cancel_event=cancel_event,
        )
        return self.brep_info

    def rebuild_brep_isolated(self, progress_cb=None, cancel_event=None) -> dict[str, Any]:
        """Crash-isolated subprocess B-Rep rebuild with 3-tier fallback and zero duplicate fitting."""
        import tempfile
        from .safe_worker import safe_reconstruct_from_state, safe_reconstruct_to_step

        cache_dir = Path(tempfile.gettempdir()) / "mesh2step_gui_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(self.input_path).stem if self.input_path else "session_mesh"
        cached_stp = cache_dir / f"{stem}_{os.getpid()}.stp"

        if self.input_path and Path(self.input_path).suffix.lower()==".fbx":
            if self.has_manual_edits():
                raise RuntimeError("FBX 按原始对象重建；全局网格编辑尚不能安全映射到各子件，请先撤销手工分割修改。")
            info=safe_reconstruct_to_step(self.input_path,cached_stp,self.cfg,progress_cb=progress_cb,cancel_event=cancel_event)
        elif self.mesh is not None and self.regions and self.fits:
            info = safe_reconstruct_from_state(
                self.mesh,
                self.regions,
                self.rag,
                self.fits,
                self.cfg,
                cached_stp,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
        elif self.input_path and Path(self.input_path).is_file():
            info = safe_reconstruct_to_step(
                self.input_path,
                cached_stp,
                self.cfg,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
        else:
            return self.rebuild_brep(progress_cb=progress_cb, cancel_event=cancel_event)

        self.shape = None
        self._cached_step_path = str(cached_stp)
        self.brep_info = info
        return info

    def compute_error_heatmap(self, max_eval_verts: int = 800) -> np.ndarray:
        """Compute per-vertex deviation (mm) from mesh vertices to current analytic fits / B-Rep.

        Uses fast exact analytic distance per region when B-Rep is not yet built or for dense meshes,
        and exact OCCT BRepExtrema distance on sampled vertices when B-Rep is available.
        """
        assert self.mesh is not None and self.face_labels is not None
        n_verts = len(self.mesh.vertices)
        errs = np.zeros(n_verts, dtype=np.float64)

        if self.shape is not None and n_verts > max_eval_verts:
            from .reconstructors.multi_body import fast_brep_deviation_kdtree
            _, _, errs = fast_brep_deviation_kdtree(self.shape, self.mesh.vertices, linear_deflection=max(0.05, self.mesh.bbox_diag * 0.002))
            self.vertex_errors_mm = errs
            return errs
        if self.shape is not None and n_verts <= max_eval_verts:
            for i, p in enumerate(self.mesh.vertices):
                vtx = BRepBuilderAPI_MakeVertex(gp_Pnt(float(p[0]), float(p[1]), float(p[2]))).Vertex()
                ext = BRepExtrema_DistShapeShape(vtx, self.shape)
                ext.Perform()
                if ext.IsDone():
                    errs[i] = float(ext.Value())
            self.vertex_errors_mm = errs
            return errs

        # Fast vectorized analytic point-to-surface distance for all vertices (real-time heatmap)
        counts = np.zeros(n_verts, dtype=np.float64)
        for reg in self.regions:
            fit = self.fits.get(reg.region_id)
            if fit is None:
                continue
            v_idx = np.unique(self.mesh.faces[reg.face_indices].ravel())
            pts = self.mesh.vertices[v_idx]
            if fit.ptype == PrimitiveType.PLANE:
                d = np.abs((pts - fit.params["origin"]) @ fit.params["normal"])
            elif fit.ptype == PrimitiveType.SPHERE:
                d = np.abs(np.linalg.norm(pts - fit.params["center"], axis=1) - fit.params["radius"])
            elif fit.ptype == PrimitiveType.CYLINDER:
                rel = pts - fit.params["origin"]
                a = fit.params["axis"]
                perp = rel - ((rel @ a)[:, None] * a[None, :])
                d = np.abs(np.linalg.norm(perp, axis=1) - fit.params["radius"])
            elif fit.ptype == PrimitiveType.CONE:
                rel = pts - fit.params["origin"]
                a = fit.params["axis"]
                h = rel @ a
                rho = np.linalg.norm(rel - h[:, None] * a[None, :], axis=1)
                alpha = fit.params["half_angle"]
                d = np.abs((rho - fit.params["ref_radius"]) * np.cos(alpha) - h * np.sin(alpha))
            else:
                d = np.full(len(v_idx), fit.rms_error, dtype=np.float64)
            errs[v_idx] += d
            counts[v_idx] += 1.0

        errs = errs / np.maximum(counts, 1.0)
        self.vertex_errors_mm = errs
        return errs

    def export_current_step(self, output_path: str | Path) -> dict[str, Any]:
        """Export STEP AP214 (instant copy from crash-isolated cache if available)."""
        import shutil

        if self.shape is None and self._cached_step_path and Path(self._cached_step_path).is_file():
            out_p = Path(output_path)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self._cached_step_path, out_p)
            return self.brep_info
        if self.shape is None:
            self.rebuild_brep_isolated()
            if self._cached_step_path and Path(self._cached_step_path).is_file():
                out_p = Path(output_path)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self._cached_step_path, out_p)
                return self.brep_info
        assert self.shape is not None
        export_step(self.shape, output_path, export_style=self.cfg.step_export_style, step_schema=self.cfg.step_schema)
        from .export.step_audit import audit_delivery
        out = Path(output_path)
        if out.suffix.lower() not in (".stp", ".step"):
            out = out.with_suffix(".stp")
        audit = audit_delivery(out, self.mesh, self.cfg.rms_threshold_mm)
        if self.mesh is not None:
            from .export.delivery_recovery import recover_source_reference
            fraction=sum(float(r.area) for r in self.regions
                if self.fits.get(r.region_id) is not None and self.fits[r.region_id].ptype==PrimitiveType.FREEFORM
                )/max(sum(float(r.area) for r in self.regions),1e-12)
            audit=recover_source_reference(out,self.mesh,self.cfg,audit,
                          self.brep_info.setdefault("warnings",[]),fraction)
        self.brep_info.update(delivery_audit=audit, quality_grade=audit["quality_grade"],
                              brep_valid=audit["brep_valid"], is_solid=audit["is_solid"],
                              volume_mm3=float(audit.get("volume_mm3", 0.0)))
        return self.brep_info
