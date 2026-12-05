"""Hardware-accelerated VTK OpenGL 3D CAD viewport for PySide6 / PyQt6 (60 FPS on 100k+ faces)."""

from __future__ import annotations

import math
import os
import time

import numpy as np

from ..core.types import MeshData, PrimitiveFit
from .qt_compat import QT_BINDING, QtCore, QtWidgets, Signal
from .viewport_3d import (
    MeshViewport3D,
    PRIMITIVE_COLORS,
    _REGION_PALETTE,
    _heatmap_rgb_vec,
    format_diameter_measurement,
)

try:
    # Lean targeted vtkmodules imports (avoids loading vtkmodules.all / 120+ unused DLLs)
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401 - register OpenGL2 render window factory
    import vtkmodules.vtkRenderingFreeType  # noqa: F401 - register FreeType text factory
    import vtkmodules.vtkRenderingUI  # noqa: F401 - register native window UI factory
    import vtkmodules.qt
    vtkmodules.qt.PyQtImpl = QT_BINDING

    from vtkmodules.vtkCommonCore import VTK_UNSIGNED_CHAR, vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPlane, vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkClipPolyData, vtkFeatureEdges, vtkPolyDataNormals
    from vtkmodules.vtkFiltersSources import vtkLineSource
    from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
    from vtkmodules.vtkRenderingCore import (
        vtkActor,
        vtkCellPicker,
        vtkPolyDataMapper,
        vtkRenderer,
    )
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor

    HAS_VTK = True
except Exception:
    HAS_VTK = False


class VtkMeshViewport3D(QtWidgets.QWidget):
    """Hardware OpenGL VTK 3D viewport: 100% full-mesh rendering, smooth normals, feature edges, XYZ axes, hardware pick."""

    region_clicked = Signal(int, bool)
    measure_result = Signal(str)
    measure_mode_changed = Signal(str)
    hover_deviation = Signal(str)

    MODE_REGION = MeshViewport3D.MODE_REGION
    MODE_PRIMITIVE = MeshViewport3D.MODE_PRIMITIVE
    MODE_HEATMAP = MeshViewport3D.MODE_HEATMAP
    MODE_WIREFRAME = MeshViewport3D.MODE_WIREFRAME

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

        self._cleaned_up: bool = False
        self._mesh: MeshData | None = None
        self._face_labels: np.ndarray | None = None
        self._fits: dict[int, PrimitiveFit] = {}
        self._vertex_errors: np.ndarray | None = None
        self._selected_regions: set[int] = set()
        self._hidden_regions: set[int] = set()
        self._visible_face_ids: np.ndarray | None = None
        self._display_mode: str = self.MODE_REGION
        self._heatmap_max_mm: float = 0.05

        self._polydata = None
        self._mesh_actor = None
        self._cloud_actor = None
        self._edge_actor = None
        self._normals_filter = None
        self._fe_filter = None
        self._mesh_clipper = None
        self._edge_clipper = None
        self._mesh_mapper = None
        self._edge_mapper = None
        self._step_actor = None
        self._step_edge_actor = None
        self._step_normals = None
        self._step_clipper = None
        self._step_mapper = None
        self._step_fe_filter = None
        self._step_edge_clipper = None
        self._step_edge_mapper = None
        self._step_bounds: tuple[np.ndarray, np.ndarray] | None = None
        self._step_compare_mode: str = "overlay"
        self._step_opacity: float = 0.50
        self._free_edge_actor = None
        self._press_xy: tuple[int, int] | None = None
        self._parallel_projection: bool = True

        # Real-time 3D Section Plane state
        self._section_enabled: bool = False
        self._section_axis: int = 2
        self._section_ratio: float = 0.5
        self._section_flip: bool = False
        self._clip_plane = vtkPlane()

        # Two-point distance & region diameter measurement state
        self._measure_mode: str | None = None
        self._measure_pts: list[np.ndarray] = []
        self._measure_line_source = None
        self._measure_actor = None

        # Hover deviation probe state (throttled)
        self._last_hover_ts: float = 0.0
        self._hover_active: bool = False

        # Highlight pulse animation state (3 crisp flashes on selection)
        self._flash_timer = QtCore.QTimer(self)
        self._flash_timer.setInterval(110)
        self._flash_timer.timeout.connect(self._on_flash_tick)
        self._flash_step: int = 0
        self._flash_total_steps: int = 14
        self._flash_phase: float = 0.0

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.setObjectName("panelCard")

        self.vtk_widget = QVTKRenderWindowInteractor(self)
        lay.addWidget(self.vtk_widget)

        self.renderer = vtkRenderer()
        self.renderer.GradientBackgroundOn()
        self.renderer.SetBackground(0.90, 0.93, 0.965)   # bottom (#E6EDF6)
        self.renderer.SetBackground2(0.975, 0.985, 0.995)  # top (#F9FBFE)

        self.ren_win = self.vtk_widget.GetRenderWindow()
        self.ren_win.SetMultiSamples(4)
        self.ren_win.AddRenderer(self.renderer)

        self.interactor = self.ren_win.GetInteractor()
        style = vtkInteractorStyleTrackballCamera()
        self.interactor.SetInteractorStyle(style)

        # Hardware cell picker for instant click-to-select even on 500k faces
        self._picker = vtkCellPicker()
        self._picker.SetTolerance(0.002)
        self._interactor_observer_ids: list[int] = [
            int(self.interactor.AddObserver("LeftButtonPressEvent", self._on_vtk_left_press)),
            int(self.interactor.AddObserver("LeftButtonReleaseEvent", self._on_vtk_left_release)),
            int(self.interactor.AddObserver("MouseMoveEvent", self._on_vtk_mouse_move)),
            int(self.interactor.AddObserver("KeyPressEvent", self._on_vtk_key_press)),
        ]

        # Lightweight 3D XYZ orientation triad in bottom-left Layer-1 overlay renderer
        # (avoids heavy widget/annotation/volume rendering DLLs)
        self.ren_win.SetNumberOfLayers(2)
        self.renderer.SetLayer(0)
        self._axes_renderer = vtkRenderer()
        self._axes_renderer.SetLayer(1)
        self._axes_renderer.SetViewport(0.0, 0.0, 0.16, 0.22)
        self._axes_renderer.InteractiveOff()
        self._axes_renderer.PreserveColorBufferOn()
        self._axes_actors: list = []
        for end_pt, rgb in (
            ((1.0, 0.0, 0.0), (0.86, 0.22, 0.20)),  # X red
            ((0.0, 1.0, 0.0), (0.16, 0.68, 0.32)),  # Y green
            ((0.0, 0.0, 1.0), (0.18, 0.44, 0.88)),  # Z blue
        ):
            ln = vtkLineSource()
            ln.SetPoint1(0.0, 0.0, 0.0)
            ln.SetPoint2(*end_pt)
            mp = vtkPolyDataMapper()
            mp.SetInputConnection(ln.GetOutputPort())
            ac = vtkActor()
            ac.SetMapper(mp)
            ac.GetProperty().SetColor(*rgb)
            ac.GetProperty().SetLineWidth(3.0)
            ac.PickableOff()
            self._axes_renderer.AddActor(ac)
            self._axes_actors.append((ln, mp, ac))
        ax_cam = self._axes_renderer.GetActiveCamera()
        ax_cam.ParallelProjectionOn()
        ax_cam.SetParallelScale(1.45)
        ax_cam.SetClippingRange(0.5, 10.0)
        self.ren_win.AddRenderer(self._axes_renderer)
        self._axes_widget = None

        # Default to CAD orthographic (parallel) projection
        main_cam = self.renderer.GetActiveCamera()
        main_cam.ParallelProjectionOn()
        self._cam_observer_id: int | None = int(
            main_cam.AddObserver("ModifiedEvent", self._sync_axes_camera)
        )
        self._sync_axes_camera()
        self.interactor.Initialize()

    def _safe_render(self) -> None:
        if self._cleaned_up or getattr(self, "ren_win", None) is None:
            return
        self.ren_win.Render()

    def _sync_axes_camera(self, _obj=None, _ev=None) -> None:
        """Sync bottom-left Layer-1 XYZ triad orientation with the main CAD camera."""
        if self._cleaned_up or getattr(self, "_axes_renderer", None) is None or getattr(self, "renderer", None) is None:
            return
        main_cam = self.renderer.GetActiveCamera()
        ax_cam = self._axes_renderer.GetActiveCamera()
        if main_cam is None or ax_cam is None:
            return
        pos = np.array(main_cam.GetPosition(), dtype=np.float64)
        fp = np.array(main_cam.GetFocalPoint(), dtype=np.float64)
        v = pos - fp
        n = float(np.linalg.norm(v))
        if n <= 1e-12:
            return
        v_hat = v / n
        up = np.array(main_cam.GetViewUp(), dtype=np.float64)
        up_norm = float(np.linalg.norm(up))
        # Guard against transient collinear view-dir / view-up during sequential camera setters
        if up_norm <= 1e-12 or float(np.linalg.norm(np.cross(v_hat, up / up_norm))) <= 1e-5:
            return
        v_scaled = v_hat * 4.0
        ax_cam.SetFocalPoint(0.0, 0.0, 0.0)
        ax_cam.SetPosition(float(v_scaled[0]), float(v_scaled[1]), float(v_scaled[2]))
        ax_cam.SetViewUp(float(up[0]), float(up[1]), float(up[2]))
        ax_cam.OrthogonalizeViewUp()
        ax_cam.ParallelProjectionOn()
        ax_cam.SetParallelScale(1.45)
        ax_cam.SetClippingRange(0.5, 10.0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        for ch in self.children():
            if isinstance(ch, QtWidgets.QWidget) and ch is not self.vtk_widget:
                ch.setGeometry(self.rect())

    def _build_cell_colors_u8(self) -> np.ndarray:
        assert self._mesh is not None
        m = len(self._mesh.faces)
        if self._face_labels is None:
            # Preview-only mode (before segmentation): clean metallic CAD silver-blue
            rgb = np.broadcast_to(np.array([198, 208, 220], dtype=np.uint8), (m, 3)).copy()
            return rgb

        labels = self._face_labels
        if self._display_mode == self.MODE_HEATMAP and self._vertex_errors is not None:
            face_errs = self._vertex_errors[self._mesh.faces].mean(axis=1)
            rgb_f = _heatmap_rgb_vec(face_errs, self._heatmap_max_mm)
        elif self._display_mode == self.MODE_PRIMITIVE and self._fits:
            max_rid = int(labels.max()) + 1
            lut = np.full((max_rid, 3), 165.0, dtype=np.float32)
            for rid, fit in self._fits.items():
                if 0 <= rid < max_rid:
                    lut[rid] = PRIMITIVE_COLORS.get(fit.ptype, (165, 178, 194))
            rgb_f = lut[labels]
        elif self._display_mode == self.MODE_WIREFRAME:
            rgb_f = np.broadcast_to(np.array([218.0, 228.0, 240.0], dtype=np.float32), (m, 3)).copy()
        else:
            rgb_f = _REGION_PALETTE[labels % len(_REGION_PALETTE)].copy()

        if self._selected_regions:
            sel_mask = np.isin(labels, list(self._selected_regions))
            if np.any(sel_mask):
                # Dim unselected faces slightly so the selected region pops unmistakably inside large assemblies
                unsel = ~sel_mask
                rgb_f[unsel] = rgb_f[unsel] * 0.42 + np.array([212.0, 219.0, 228.0], dtype=np.float32) * 0.58
                # Pulse between vivid bright yellow-coral and steady amber during flash
                if self._flash_phase > 0.01:
                    t = float(self._flash_phase)
                    hl_col = np.array([245.0, 158.0, 11.0], dtype=np.float32) * (1.0 - t) + np.array([255.0, 59.0, 48.0], dtype=np.float32) * t
                else:
                    hl_col = np.array([245.0, 158.0, 11.0], dtype=np.float32)
                rgb_f[sel_mask] = hl_col

        return np.clip(rgb_f, 0, 255).astype(np.uint8)

    def _apply_colors_and_style(self) -> None:
        if self._cleaned_up or self._polydata is None or self._mesh_actor is None or self._mesh is None:
            return
        rgb_u8 = self._build_cell_colors_u8()
        if self._visible_face_ids is not None:
            rgb_u8 = rgb_u8[self._visible_face_ids]
        vtk_colors = numpy_to_vtk(np.ascontiguousarray(rgb_u8), deep=True, array_type=VTK_UNSIGNED_CHAR)
        vtk_colors.SetName("Colors")
        self._polydata.GetCellData().SetScalars(vtk_colors)
        self._polydata.Modified()

        prop = self._mesh_actor.GetProperty()
        if self._display_mode == self.MODE_WIREFRAME:
            prop.EdgeVisibilityOn()
            prop.SetEdgeColor(0.18, 0.25, 0.35)
            prop.SetOpacity(0.88)
        else:
            prop.EdgeVisibilityOff()
            prop.SetOpacity(1.0)
        self._safe_render()

    def _get_scene_bounds(self) -> tuple[np.ndarray, np.ndarray] | None:
        mins: list[np.ndarray] = []
        maxs: list[np.ndarray] = []
        if self._mesh is not None and len(self._mesh.vertices) > 0:
            mins.append(self._mesh.vertices.min(axis=0))
            maxs.append(self._mesh.vertices.max(axis=0))
        if self._step_bounds is not None:
            mins.append(self._step_bounds[0])
            maxs.append(self._step_bounds[1])
        if not mins:
            return None
        bmin = np.minimum.reduce(mins)
        bmax = np.maximum.reduce(maxs)
        return bmin, bmax

    def _update_clip_plane_geometry(self) -> None:
        bounds = self._get_scene_bounds()
        if bounds is None:
            return
        bmin, bmax = bounds
        ax = self._section_axis
        origin = 0.5 * (bmin + bmax)
        origin[ax] = bmin[ax] + self._section_ratio * (bmax[ax] - bmin[ax])
        normal = [0.0, 0.0, 0.0]
        normal[ax] = -1.0 if self._section_flip else 1.0
        self._clip_plane.SetOrigin(float(origin[0]), float(origin[1]), float(origin[2]))
        self._clip_plane.SetNormal(float(normal[0]), float(normal[1]), float(normal[2]))
        self._clip_plane.Modified()

    def set_section_plane(
        self,
        enabled: bool,
        axis: int = 2,
        ratio: float = 0.5,
        flip: bool = False,
    ) -> None:
        self._section_enabled = bool(enabled)
        self._section_axis = int(axis) % 3
        self._section_ratio = float(np.clip(ratio, 0.0, 1.0))
        self._section_flip = bool(flip)

        if self._cleaned_up:
            return

        has_any_pipeline = (
            self._mesh_mapper is not None
            or self._edge_mapper is not None
            or self._step_mapper is not None
            or self._step_edge_mapper is not None
        )
        if not has_any_pipeline:
            return

        if self._section_enabled:
            self._update_clip_plane_geometry()
            if self._mesh_mapper is not None and self._mesh_clipper is not None:
                self._mesh_mapper.SetInputConnection(self._mesh_clipper.GetOutputPort())
            if self._edge_mapper is not None and self._edge_clipper is not None:
                self._edge_mapper.SetInputConnection(self._edge_clipper.GetOutputPort())
            if self._step_mapper is not None and self._step_clipper is not None:
                self._step_mapper.SetInputConnection(self._step_clipper.GetOutputPort())
            if self._step_edge_mapper is not None and self._step_edge_clipper is not None:
                self._step_edge_mapper.SetInputConnection(self._step_edge_clipper.GetOutputPort())
        else:
            if self._mesh_mapper is not None and self._normals_filter is not None:
                self._mesh_mapper.SetInputConnection(self._normals_filter.GetOutputPort())
            if self._edge_mapper is not None and self._fe_filter is not None:
                self._edge_mapper.SetInputConnection(self._fe_filter.GetOutputPort())
            if self._step_mapper is not None and self._step_normals is not None:
                self._step_mapper.SetInputConnection(self._step_normals.GetOutputPort())
            if self._step_edge_mapper is not None and self._step_fe_filter is not None:
                self._step_edge_mapper.SetInputConnection(self._step_fe_filter.GetOutputPort())
        self._sync_axes_camera()
        self._safe_render()

    def _clear_measure_actor(self) -> None:
        if self._measure_actor is not None:
            self.renderer.RemoveActor(self._measure_actor)
            self._measure_actor = None
            self._measure_line_source = None

    def _show_measure_line(self, p1: np.ndarray, p2: np.ndarray) -> None:
        self._clear_measure_actor()
        src = vtkLineSource()
        src.SetPoint1(float(p1[0]), float(p1[1]), float(p1[2]))
        src.SetPoint2(float(p2[0]), float(p2[1]), float(p2[2]))
        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(src.GetOutputPort())
        actor = vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(0.86, 0.15, 0.15)
        prop.SetLineWidth(2.5)
        actor.PickableOff()
        self._measure_line_source = src
        self._measure_actor = actor
        self.renderer.AddActor(actor)
        self._safe_render()

    def set_measure_mode(self, mode: str | None) -> None:
        norm_mode = mode if mode in ("distance", "diameter") else None
        self._measure_mode = norm_mode
        self._measure_pts.clear()
        self._clear_measure_actor()
        cursor = (
            QtCore.Qt.CursorShape.CrossCursor
            if norm_mode is not None
            else QtCore.Qt.CursorShape.ArrowCursor
        )
        self.setCursor(cursor)
        self.vtk_widget.setCursor(cursor)
        self._safe_render()

    def set_scene(
        self,
        mesh: MeshData | None,
        face_labels: np.ndarray | None,
        fits: dict[int, PrimitiveFit],
        vertex_errors: np.ndarray | None = None,
        reset_camera: bool = False,
    ) -> None:
        if self._cleaned_up:
            return
        if self._cloud_actor is not None:
            self.renderer.RemoveActor(self._cloud_actor)
            self._cloud_actor = None
        if reset_camera:
            self._measure_pts.clear()
            self._clear_measure_actor()
        self._mesh = mesh
        self._face_labels = face_labels
        self._fits = fits
        self._vertex_errors = vertex_errors

        if self._mesh_actor is not None:
            self.renderer.RemoveActor(self._mesh_actor)
            self._mesh_actor = None
        if self._edge_actor is not None:
            self.renderer.RemoveActor(self._edge_actor)
            self._edge_actor = None
        self._polydata = None
        self._normals_filter = None
        self._fe_filter = None
        self._mesh_clipper = None
        self._edge_clipper = None
        self._mesh_mapper = None
        self._edge_mapper = None

        if mesh is None or len(mesh.faces) == 0:
            self._safe_render()
            return

        # Build vtkPolyData with zero-copy NumPy arrays (100% of all triangles, zero decimation!)
        pts_arr = np.ascontiguousarray(mesh.vertices, dtype=np.float32)
        vtk_pts = vtkPoints()
        vtk_pts.SetData(numpy_to_vtk(pts_arr, deep=True))

        if reset_camera:
            self._hidden_regions.clear()
        if self._hidden_regions and face_labels is not None:
            vis_mask = ~np.isin(face_labels, list(self._hidden_regions))
            vis_ids = np.where(vis_mask)[0]
            self._visible_face_ids = vis_ids
            faces_to_draw = mesh.faces[vis_ids]
        else:
            self._visible_face_ids = None
            faces_to_draw = mesh.faces

        m = len(faces_to_draw)
        vtk_cells = vtkCellArray()
        vtk_cells.SetData(3, numpy_to_vtkIdTypeArray(np.ascontiguousarray(faces_to_draw.ravel(), dtype=np.int64), deep=True))

        poly = vtkPolyData()
        poly.SetPoints(vtk_pts)
        poly.SetPolys(vtk_cells)

        orig_ids = self._visible_face_ids if self._visible_face_ids is not None else np.arange(m, dtype=np.int64)
        vtk_orig = numpy_to_vtkIdTypeArray(np.ascontiguousarray(orig_ids, dtype=np.int64), deep=True)
        vtk_orig.SetName("OrigFaceId")
        poly.GetCellData().AddArray(vtk_orig)
        self._polydata = poly

        # Smooth Phong normals with 30-deg sharp crease splitting (Mayo-like CAD clarity!)
        normals_filter = vtkPolyDataNormals()
        normals_filter.SetInputData(poly)
        normals_filter.SetFeatureAngle(30.0)
        normals_filter.SplittingOn()
        normals_filter.ConsistencyOn()
        normals_filter.AutoOrientNormalsOff()
        normals_filter.ComputePointNormalsOn()
        normals_filter.ComputeCellNormalsOff()
        self._normals_filter = normals_filter

        mesh_clipper = vtkClipPolyData()
        mesh_clipper.SetInputConnection(normals_filter.GetOutputPort())
        mesh_clipper.SetClipFunction(self._clip_plane)
        self._mesh_clipper = mesh_clipper

        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(
            mesh_clipper.GetOutputPort() if self._section_enabled else normals_filter.GetOutputPort()
        )
        mapper.SetScalarModeToUseCellData()
        mapper.SetColorModeToDirectScalars()
        self._mesh_mapper = mapper

        actor = vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetInterpolationToPhong()
        prop.SetAmbient(0.22)
        prop.SetDiffuse(0.72)
        prop.SetSpecular(0.18)
        prop.SetSpecularPower(24.0)
        self._mesh_actor = actor
        self.renderer.AddActor(actor)

        # Crisp dark feature-edge overlay (30-deg sharp creases + open boundaries)
        fe = vtkFeatureEdges()
        fe.SetInputData(poly)
        fe.BoundaryEdgesOn()
        fe.FeatureEdgesOn()
        fe.NonManifoldEdgesOff()
        fe.ManifoldEdgesOff()
        fe.SetFeatureAngle(30.0)
        self._fe_filter = fe

        edge_clipper = vtkClipPolyData()
        edge_clipper.SetInputConnection(fe.GetOutputPort())
        edge_clipper.SetClipFunction(self._clip_plane)
        self._edge_clipper = edge_clipper

        fe_mapper = vtkPolyDataMapper()
        fe_mapper.SetInputConnection(
            edge_clipper.GetOutputPort() if self._section_enabled else fe.GetOutputPort()
        )
        fe_mapper.ScalarVisibilityOff()
        self._edge_mapper = fe_mapper

        fe_actor = vtkActor()
        fe_actor.SetMapper(fe_mapper)
        fe_prop = fe_actor.GetProperty()
        fe_prop.SetColor(0.14, 0.20, 0.28)
        fe_prop.SetLineWidth(1.1)
        fe_actor.PickableOff()
        self._edge_actor = fe_actor
        self.renderer.AddActor(fe_actor)

        if self._section_enabled:
            self._update_clip_plane_geometry()

        self._apply_colors_and_style()
        if reset_camera:
            self.reset_view()

    def _start_highlight_flash(self) -> None:
        if not self._selected_regions:
            self._flash_timer.stop()
            self._flash_phase = 0.0
            return
        self._flash_step = 0
        self._flash_phase = 1.0
        self._flash_timer.start()

    def _on_flash_tick(self) -> None:
        if self._cleaned_up or not self._selected_regions or self._polydata is None:
            self._flash_timer.stop()
            self._flash_phase = 0.0
            return
        self._flash_step += 1
        if self._flash_step >= self._flash_total_steps:
            self._flash_timer.stop()
            self._flash_phase = 0.0
            self._apply_colors_and_style()
            return
        # Smooth 3-cycle cosine pulse (1 -> 0 -> 1 -> 0 -> 1 -> 0)
        self._flash_phase = 0.5 * (1.0 + math.cos(self._flash_step * math.pi * 3.0 / (self._flash_total_steps * 0.5)))
        self._apply_colors_and_style()

    def set_selected_regions(self, region_ids: set[int]) -> None:
        new_sel = set(region_ids)
        changed = new_sel != self._selected_regions
        self._selected_regions = new_sel
        if new_sel and changed:
            self._start_highlight_flash()
        elif not new_sel:
            self._flash_timer.stop()
            self._flash_phase = 0.0
        self._apply_colors_and_style()

    def set_parallel_projection(self, enabled: bool) -> None:
        self._parallel_projection = bool(enabled)
        if self._cleaned_up:
            return
        cam = self.renderer.GetActiveCamera()
        if self._parallel_projection:
            cam.ParallelProjectionOn()
        else:
            cam.ParallelProjectionOff()
        self.renderer.ResetCameraClippingRange()
        self._sync_axes_camera()
        self._safe_render()

    def is_parallel_projection(self) -> bool:
        return self._parallel_projection

    def set_hidden_regions(self, region_ids: set[int]) -> None:
        new_hid = set(region_ids)
        if new_hid == self._hidden_regions:
            return
        self._hidden_regions = new_hid
        if self._mesh is not None:
            self.set_scene(
                self._mesh, self._face_labels, self._fits, self._vertex_errors, reset_camera=False
            )

    def set_display_mode(self, mode: str) -> None:
        self._display_mode = mode
        if mode != self.MODE_HEATMAP and self._hover_active:
            self._hover_active = False
            self.hover_deviation.emit("")
        self._apply_colors_and_style()

    def set_vertex_errors(self, errs: np.ndarray | None, vmax_mm: float = 0.05) -> None:
        self._vertex_errors = errs
        self._heatmap_max_mm = max(vmax_mm, 1e-4)
        self._apply_colors_and_style()

    def focus_regions(self, region_ids: set[int]) -> None:
        """Center and zoom VTK camera onto the 3D bounding box of the selected region(s)."""
        if self._cleaned_up or not region_ids or self._mesh is None or self._face_labels is None:
            return
        sel_mask = np.isin(self._face_labels, list(region_ids))
        if not np.any(sel_mask):
            return
        v_idx = np.unique(self._mesh.faces[sel_mask].ravel())
        pts = self._mesh.vertices[v_idx]
        pmin, pmax = pts.min(axis=0), pts.max(axis=0)
        center = 0.5 * (pmin + pmax)
        radius = max(float(np.linalg.norm(pmax - pmin)) * 0.5, self._mesh.bbox_diag * 0.03)

        cam = self.renderer.GetActiveCamera()
        old_pos = np.array(cam.GetPosition(), dtype=np.float64)
        old_fp = np.array(cam.GetFocalPoint(), dtype=np.float64)
        vdir = old_pos - old_fp
        vnorm = float(np.linalg.norm(vdir))
        vdir = vdir / vnorm if vnorm > 1e-6 else np.array([0.65, -0.78, 0.55])
        if cam.GetParallelProjection():
            # Keep camera well outside full assembly so nothing clips in orthographic view
            dist = max(self._mesh.bbox_diag * 2.2, radius * 4.0)
            new_pos = center + vdir * dist
            cam.SetFocalPoint(float(center[0]), float(center[1]), float(center[2]))
            cam.SetPosition(float(new_pos[0]), float(new_pos[1]), float(new_pos[2]))
            cam.SetParallelScale(max(radius * 1.45, self._mesh.bbox_diag * 0.045))
        else:
            dist = max(radius * 3.4, self._mesh.bbox_diag * 0.08)
            new_pos = center + vdir * dist
            cam.SetFocalPoint(float(center[0]), float(center[1]), float(center[2]))
            cam.SetPosition(float(new_pos[0]), float(new_pos[1]), float(new_pos[2]))
        self.renderer.ResetCameraClippingRange()
        self._sync_axes_camera()
        self._safe_render()

    def set_standard_view(self, view_name: str) -> None:
        """Snap camera to a standard CAD orthographic plane (front/back/left/right/top/bottom/iso)."""
        if self._cleaned_up:
            return
        presets = {
            "front":  ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
            "back":   ((0.0,  1.0, 0.0), (0.0, 0.0, 1.0)),
            "left":   ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
            "right":  ((1.0,  0.0, 0.0), (0.0, 0.0, 1.0)),
            "top":    ((0.0,  0.0, 1.0), (0.0, 1.0, 0.0)),
            "bottom": ((0.0,  0.0, -1.0), (0.0, -1.0, 0.0)),
            "iso":    ((1.0, -1.2, 0.85), (0.0, 0.0, 1.0)),
        }
        pos, up = presets.get(view_name, presets["iso"])
        cam = self.renderer.GetActiveCamera()
        cam.SetFocalPoint(0.0, 0.0, 0.0)
        cam.SetPosition(*pos)
        cam.SetViewUp(*up)
        cam.OrthogonalizeViewUp()
        if self._parallel_projection:
            cam.ParallelProjectionOn()
        self.renderer.ResetCamera()
        self.renderer.ResetCameraClippingRange()
        self._sync_axes_camera()
        self._safe_render()

    def reset_view(self) -> None:
        self.set_standard_view("iso")

    def _resolve_picked_face_id(self, cid: int) -> int | None:
        if cid < 0:
            return None
        if self._picker.GetActor() is not self._mesh_actor:
            return None
        ds = self._picker.GetDataSet()
        if ds is not None:
            orig_arr = ds.GetCellData().GetArray("OrigFaceId")
            if orig_arr is not None and 0 <= cid < orig_arr.GetNumberOfTuples():
                return int(orig_arr.GetTuple1(cid))
        if self._visible_face_ids is not None:
            return int(self._visible_face_ids[cid]) if cid < len(self._visible_face_ids) else None
        return cid

    def _on_vtk_left_press(self, obj, _evt) -> None:
        if self._cleaned_up:
            return
        self._press_xy = self.interactor.GetEventPosition()

    def _on_vtk_left_release(self, obj, _evt) -> None:
        if self._cleaned_up or self._press_xy is None:
            self._press_xy = None
            return
        press_xy = self._press_xy
        self._press_xy = None
        if self._mesh_actor is None:
            return
        x, y = self.interactor.GetEventPosition()
        if abs(x - press_xy[0]) + abs(y - press_xy[1]) <= 4:
            self._picker.Pick(x, y, 0, self.renderer)
            cid = int(self._picker.GetCellId())
            picked_mesh = cid >= 0 and self._picker.GetActor() is self._mesh_actor
            if self._measure_mode == "distance":
                if picked_mesh:
                    pt = np.array(self._picker.GetPickPosition(), dtype=np.float64)
                    self._measure_pts.append(pt)
                    if len(self._measure_pts) == 2:
                        p1, p2 = self._measure_pts[0], self._measure_pts[1]
                        diff = p2 - p1
                        dist = float(np.linalg.norm(diff))
                        dx, dy, dz = abs(float(diff[0])), abs(float(diff[1])), abs(float(diff[2]))
                        self._show_measure_line(p1, p2)
                        self._measure_pts.clear()
                        self.measure_result.emit(
                            f"测距: {dist:.2f} mm (ΔX={dx:.2f}, ΔY={dy:.2f}, ΔZ={dz:.2f})"
                        )
            elif self._measure_mode == "diameter":
                if picked_mesh and self._face_labels is not None:
                    real_fid = self._resolve_picked_face_id(cid)
                    if real_fid is not None and 0 <= real_fid < len(self._face_labels):
                        rid = int(self._face_labels[real_fid])
                        pt = np.array(self._picker.GetPickPosition(), dtype=np.float64)
                        self.measure_result.emit(
                            format_diameter_measurement(rid, self._fits.get(rid), pt)
                        )
            elif self._face_labels is not None:
                ctrl = bool(self.interactor.GetControlKey())
                if picked_mesh:
                    real_fid = self._resolve_picked_face_id(cid)
                    if real_fid is not None and 0 <= real_fid < len(self._face_labels):
                        self.region_clicked.emit(int(self._face_labels[real_fid]), ctrl)
                elif not ctrl:
                    self.region_clicked.emit(-1, False)

    def _on_vtk_mouse_move(self, obj, _evt) -> None:
        if self._cleaned_up or self._press_xy is not None:
            return
        if (
            self._display_mode != self.MODE_HEATMAP
            or self._vertex_errors is None
            or self._mesh is None
            or self._mesh_actor is None
        ):
            return
        now = time.monotonic()
        if now - self._last_hover_ts < 0.04:
            return
        self._last_hover_ts = now
        x, y = self.interactor.GetEventPosition()
        self._picker.Pick(x, y, 0, self.renderer)
        cid = int(self._picker.GetCellId())
        if cid >= 0 and self._picker.GetActor() is self._mesh_actor:
            real_fid = self._resolve_picked_face_id(cid)
            if real_fid is not None and 0 <= real_fid < len(self._mesh.faces):
                err = float(self._vertex_errors[self._mesh.faces[real_fid]].mean())
                self._hover_active = True
                self.hover_deviation.emit(f"悬停偏差: {err:.4f} mm")
                return
        if self._hover_active:
            self._hover_active = False
            self.hover_deviation.emit("")

    def _on_vtk_key_press(self, obj, _evt) -> None:
        if self._cleaned_up:
            return
        sym = (self.interactor.GetKeySym() or "").lower()
        if sym == "escape" and self._measure_mode is not None:
            self.set_measure_mode(None)
            self.measure_mode_changed.emit("")

    def clear_free_edges(self) -> None:
        if self._free_edge_actor is not None:
            self.renderer.RemoveActor(self._free_edge_actor)
            self._free_edge_actor = None
            self._safe_render()

    def set_free_edges(self, segments: np.ndarray | None) -> None:
        """Highlight unsewed/open free boundary edge segments as bold red lines in VTK."""
        if self._cleaned_up:
            return
        if self._free_edge_actor is not None:
            self.renderer.RemoveActor(self._free_edge_actor)
            self._free_edge_actor = None
        if segments is None or len(segments) == 0:
            self._safe_render()
            return
        k = len(segments)
        pts = np.ascontiguousarray(segments.reshape(-1, 3), dtype=np.float32)
        vtk_pts = vtkPoints()
        vtk_pts.SetData(numpy_to_vtk(pts, deep=True))

        vtk_lines = vtkCellArray()
        vtk_lines.SetData(2, numpy_to_vtkIdTypeArray(np.arange(0, 2 * k, dtype=np.int64), deep=True))

        poly = vtkPolyData()
        poly.SetPoints(vtk_pts)
        poly.SetLines(vtk_lines)

        mapper = vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.ScalarVisibilityOff()
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(0.95, 0.12, 0.12)
        actor.GetProperty().SetLineWidth(3.0)
        actor.PickableOff()
        self._free_edge_actor = actor
        self.renderer.AddActor(actor)
        self._sync_axes_camera()
        self._safe_render()

    def clear_step_comparison(self) -> None:
        """Remove any loaded STEP comparison overlay actor and restore original mesh visibility."""
        if self._cleaned_up:
            return
        for attr in ("_step_actor", "_step_edge_actor", "_free_edge_actor"):
            act = getattr(self, attr, None)
            if act is not None:
                self.renderer.RemoveActor(act)
                setattr(self, attr, None)
        self._step_normals = None
        self._step_clipper = None
        self._step_mapper = None
        self._step_fe_filter = None
        self._step_edge_clipper = None
        self._step_edge_mapper = None
        self._step_bounds = None
        if self._mesh_actor is not None:
            self._mesh_actor.SetVisibility(True)
            self._mesh_actor.GetProperty().SetOpacity(0.88 if self._display_mode == self.MODE_WIREFRAME else 1.0)
        if self._edge_actor is not None:
            self._edge_actor.SetVisibility(True)
        if self._section_enabled:
            self._update_clip_plane_geometry()
        self._sync_axes_camera()
        self._safe_render()

    def set_step_comparison(
        self,
        stp_verts: np.ndarray,
        stp_faces: np.ndarray,
        mode: str = "overlay",
        opacity: float = 0.50,
        reset_camera: bool = False,
    ) -> None:
        """Overlay a tessellated STEP model in VTK for visual comparison with the original mesh."""
        if self._cleaned_up:
            return
        for attr in ("_step_actor", "_step_edge_actor"):
            act = getattr(self, attr, None)
            if act is not None:
                self.renderer.RemoveActor(act)
                setattr(self, attr, None)
        self._step_normals = None
        self._step_clipper = None
        self._step_mapper = None
        self._step_fe_filter = None
        self._step_edge_clipper = None
        self._step_edge_mapper = None
        self._step_bounds = None

        if stp_verts is None or len(stp_verts) == 0 or stp_faces is None or len(stp_faces) == 0:
            self._safe_render()
            return

        pts_arr = np.ascontiguousarray(stp_verts, dtype=np.float32)
        self._step_bounds = (pts_arr.min(axis=0).astype(np.float64), pts_arr.max(axis=0).astype(np.float64))
        vtk_pts = vtkPoints()
        vtk_pts.SetData(numpy_to_vtk(pts_arr, deep=True))

        vtk_cells = vtkCellArray()
        vtk_cells.SetData(3, numpy_to_vtkIdTypeArray(np.ascontiguousarray(stp_faces.ravel(), dtype=np.int64), deep=True))

        poly = vtkPolyData()
        poly.SetPoints(vtk_pts)
        poly.SetPolys(vtk_cells)

        normals = vtkPolyDataNormals()
        normals.SetInputData(poly)
        normals.SetFeatureAngle(30.0)
        normals.SplittingOn()
        normals.ComputePointNormalsOn()
        self._step_normals = normals

        clipper = vtkClipPolyData()
        clipper.SetInputConnection(normals.GetOutputPort())
        clipper.SetClipFunction(self._clip_plane)
        self._step_clipper = clipper

        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(clipper.GetOutputPort() if self._section_enabled else normals.GetOutputPort())
        mapper.ScalarVisibilityOff()
        self._step_mapper = mapper

        actor = vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(0.10, 0.72, 0.92)  # Crisp CAD cyan for reconstructed STEP overlay
        prop.SetAmbient(0.25)
        prop.SetDiffuse(0.75)
        prop.SetSpecular(0.35)
        prop.SetSpecularPower(28.0)
        prop.SetOpacity(float(opacity))
        actor.PickableOff()
        self._step_actor = actor
        self.renderer.AddActor(actor)

        # Feature edges on the STEP model so CAD edges stand out clearly (also clipped by section plane)
        fe = vtkFeatureEdges()
        fe.SetInputData(poly)
        fe.BoundaryEdgesOn()
        fe.FeatureEdgesOn()
        fe.ManifoldEdgesOff()
        fe.NonManifoldEdgesOff()
        fe.SetFeatureAngle(28.0)
        self._step_fe_filter = fe

        fe_clipper = vtkClipPolyData()
        fe_clipper.SetInputConnection(fe.GetOutputPort())
        fe_clipper.SetClipFunction(self._clip_plane)
        self._step_edge_clipper = fe_clipper

        fe_mapper = vtkPolyDataMapper()
        fe_mapper.SetInputConnection(fe_clipper.GetOutputPort() if self._section_enabled else fe.GetOutputPort())
        fe_mapper.ScalarVisibilityOff()
        self._step_edge_mapper = fe_mapper

        fe_actor = vtkActor()
        fe_actor.SetMapper(fe_mapper)
        fe_actor.GetProperty().SetColor(0.03, 0.35, 0.55)
        fe_actor.GetProperty().SetLineWidth(1.5)
        fe_actor.PickableOff()
        self._step_edge_actor = fe_actor
        self.renderer.AddActor(fe_actor)

        if self._section_enabled:
            self._update_clip_plane_geometry()

        self._step_opacity = float(opacity)
        self.set_step_compare_mode(mode)
        if reset_camera:
            self.reset_view()

    def set_step_compare_mode(self, mode: str) -> None:
        """Switch STEP comparison view: 'overlay' | 'heatmap' | 'step_only' | 'mesh_only'."""
        if self._cleaned_up:
            return
        self._step_compare_mode = str(mode)
        has_mesh = self._mesh_actor is not None
        has_step = self._step_actor is not None
        if mode == "overlay":
            if has_mesh:
                self._mesh_actor.SetVisibility(True)
                self._mesh_actor.GetProperty().SetOpacity(1.0)
            if self._edge_actor is not None:
                self._edge_actor.SetVisibility(True)
            if has_step:
                self._step_actor.SetVisibility(True)
                self._step_actor.GetProperty().SetOpacity(self._step_opacity)
            if self._step_edge_actor is not None:
                self._step_edge_actor.SetVisibility(True)
        elif mode == "heatmap":
            if has_mesh:
                self._mesh_actor.SetVisibility(True)
                self._mesh_actor.GetProperty().SetOpacity(1.0)
            if self._edge_actor is not None:
                self._edge_actor.SetVisibility(True)
            if has_step:
                self._step_actor.SetVisibility(False)
            if self._step_edge_actor is not None:
                self._step_edge_actor.SetVisibility(True)
        elif mode == "step_only":
            if has_mesh:
                self._mesh_actor.SetVisibility(False)
            if self._edge_actor is not None:
                self._edge_actor.SetVisibility(False)
            if has_step:
                self._step_actor.SetVisibility(True)
                self._step_actor.GetProperty().SetOpacity(1.0)
            if self._step_edge_actor is not None:
                self._step_edge_actor.SetVisibility(True)
        elif mode == "mesh_only":
            if has_mesh:
                self._mesh_actor.SetVisibility(True)
                self._mesh_actor.GetProperty().SetOpacity(1.0)
            if self._edge_actor is not None:
                self._edge_actor.SetVisibility(True)
            if has_step:
                self._step_actor.SetVisibility(False)
            if self._step_edge_actor is not None:
                self._step_edge_actor.SetVisibility(False)
        self._sync_axes_camera()
        self._safe_render()

    def set_step_overlay_opacity(self, opacity: float) -> None:
        self._step_opacity = float(max(0.05, min(1.0, opacity)))
        if not self._cleaned_up and self._step_actor is not None and self._step_compare_mode == "overlay":
            self._step_actor.GetProperty().SetOpacity(self._step_opacity)
            self._safe_render()

    def cleanup(self) -> None:
        """Idempotently remove VTK observers, actors, renderers, timers, and finalize OpenGL context."""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        try:
            if hasattr(self, "_flash_timer") and self._flash_timer is not None:
                self._flash_timer.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_cam_observer_id", None) is not None and getattr(self, "renderer", None) is not None:
                cam = self.renderer.GetActiveCamera()
                if cam is not None:
                    cam.RemoveObserver(self._cam_observer_id)
                self._cam_observer_id = None
        except Exception:
            pass
        try:
            if getattr(self, "interactor", None) is not None:
                for obs_id in getattr(self, "_interactor_observer_ids", ()):
                    self.interactor.RemoveObserver(obs_id)
                self._interactor_observer_ids = []
        except Exception:
            pass
        try:
            if hasattr(self, "_axes_widget") and self._axes_widget is not None:
                self._axes_widget.SetEnabled(0)
        except Exception:
            pass
        try:
            if getattr(self, "_axes_renderer", None) is not None:
                self._axes_renderer.RemoveAllViewProps()
                if getattr(self, "ren_win", None) is not None:
                    self.ren_win.RemoveRenderer(self._axes_renderer)
                self._axes_renderer = None
                self._axes_actors = []
        except Exception:
            pass
        try:
            if getattr(self, "renderer", None) is not None:
                self.renderer.RemoveAllViewProps()
        except Exception:
            pass
        try:
            if hasattr(self, "ren_win") and self.ren_win is not None:
                self.ren_win.Finalize()
        except Exception:
            pass
        try:
            if hasattr(self, "vtk_widget") and self.vtk_widget is not None:
                self.vtk_widget.close()
        except Exception:
            pass

    def closeEvent(self, event) -> None:
        self.cleanup()
        super().closeEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == QtCore.Qt.Key.Key_Escape and self._measure_mode is not None:
            self.set_measure_mode(None)
            self.measure_mode_changed.emit("")
            event.accept()
            return
        super().keyPressEvent(event)


def create_viewport_3d(parent: QtWidgets.QWidget | None = None) -> QtWidgets.QWidget:
    """Create mandatory hardware VTK OpenGL 3D viewport (offscreen CI falls back only under QT_QPA_PLATFORM=offscreen)."""
    is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal")
    if is_offscreen:
        return MeshViewport3D(parent)
    if not HAS_VTK:
        raise RuntimeError(
            "Mesh2STEP 桌面工作台依赖 VTK GPU 渲染引擎，当前环境未安装 vtk。请执行：pip install vtk>=9.2"
        )
    return VtkMeshViewport3D(parent)
