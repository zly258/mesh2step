"""High-FPS interactive 3D CAD viewport with vectorized shading, adaptive LOD, and instant picking."""

from __future__ import annotations

import math
import time

import numpy as np

from ..core.types import MeshData, PrimitiveFit, PrimitiveType
from .qt_compat import QtCore, QtGui, QtWidgets, Signal

PRIMITIVE_COLORS: dict[PrimitiveType, tuple[int, int, int]] = {
    PrimitiveType.PLANE: (96, 150, 210),
    PrimitiveType.CYLINDER: (52, 168, 154),
    PrimitiveType.CONE: (230, 159, 52),
    PrimitiveType.SPHERE: (146, 108, 214),
    PrimitiveType.TORUS: (66, 184, 214),
    PrimitiveType.FILLET: (235, 107, 107),
    PrimitiveType.FREEFORM: (212, 92, 168),
}

_REGION_PALETTE = np.array(
    [
        [91, 143, 249],
        [90, 216, 166],
        [246, 189, 22],
        [232, 100, 82],
        [109, 200, 236],
        [148, 95, 185],
        [255, 152, 69],
        [30, 148, 147],
        [255, 153, 195],
        [114, 158, 206],
        [162, 210, 120],
        [240, 138, 93],
    ],
    dtype=np.float32,
)


def _heatmap_rgb_vec(errs: np.ndarray, vmax_mm: float = 0.05) -> np.ndarray:
    """Vectorized Blue -> Green -> Red colormap returning (K, 3) float32 RGB."""
    t = np.clip(errs / max(vmax_mm, 1e-6), 0.0, 1.0).astype(np.float32)
    rgb = np.empty((len(t), 3), dtype=np.float32)
    lo = t < 0.5
    u_lo = t[lo] * 2.0
    rgb[lo, 0] = 32.0 * (1.0 - u_lo) + 46.0 * u_lo
    rgb[lo, 1] = 112.0 * (1.0 - u_lo) + 196.0 * u_lo
    rgb[lo, 2] = 224.0 * (1.0 - u_lo) + 104.0 * u_lo
    hi = ~lo
    u_hi = (t[hi] - 0.5) * 2.0
    rgb[hi, 0] = 46.0 * (1.0 - u_hi) + 228.0 * u_hi
    rgb[hi, 1] = 196.0 * (1.0 - u_hi) + 54.0 * u_hi
    rgb[hi, 2] = 104.0 * (1.0 - u_hi) + 54.0 * u_hi
    return rgb


def format_diameter_measurement(
    rid: int,
    fit: PrimitiveFit | None,
    pick_pt: np.ndarray | None = None,
) -> str:
    """Format Ø / R measurement string for a picked primitive region."""
    if fit is None:
        return f"测径 R{rid}: 未拟合基元"
    ptype = fit.ptype
    params = fit.params or {}
    if ptype in (PrimitiveType.CYLINDER, PrimitiveType.SPHERE):
        r = float(params.get("radius", 0.0))
        return f"测径 R{rid} ({ptype.value}): Ø={2.0 * r:.2f} mm / R={r:.2f} mm"
    if ptype == PrimitiveType.TORUS:
        r_min = float(params.get("minor_radius", 0.0))
        r_maj = float(params.get("major_radius", 0.0))
        return f"测径 R{rid} (torus): Ø={2.0 * r_min:.2f} mm / R={r_min:.2f} mm (主R={r_maj:.2f} mm)"
    if ptype == PrimitiveType.CONE:
        if "radius" in params:
            r = float(params["radius"])
            return f"测径 R{rid} (cone): Ø={2.0 * r:.2f} mm / R={r:.2f} mm"
        if pick_pt is not None and "apex" in params and "axis" in params:
            apex = np.asarray(params["apex"], dtype=np.float64)
            axis = np.asarray(params["axis"], dtype=np.float64)
            norm = float(np.linalg.norm(axis))
            if norm > 1e-8:
                axis_u = axis / norm
                v = pick_pt - apex
                r_loc = float(np.linalg.norm(v - float(np.dot(v, axis_u)) * axis_u))
                return f"测径 R{rid} (cone): Ø={2.0 * r_loc:.2f} mm / R={r_loc:.2f} mm"
        half_deg = float(params.get("half_angle_deg", math.degrees(float(params.get("half_angle", 0.0)))))
        return f"测径 R{rid} (cone): 半锥角={half_deg:.2f}°"
    return f"测径 R{rid}: 非回转面 ({ptype.value})"


class MeshViewport3D(QtWidgets.QWidget):
    """High-FPS 3D CAD viewport with vectorized NumPy shading, adaptive LOD, and instant face picking."""

    region_clicked = Signal(int, bool)
    measure_result = Signal(str)
    measure_mode_changed = Signal(str)
    hover_deviation = Signal(str)

    MODE_REGION = "region"
    MODE_PRIMITIVE = "primitive"
    MODE_HEATMAP = "heatmap"
    MODE_WIREFRAME = "wireframe"

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self._mesh: MeshData | None = None
        self._cloud_points: np.ndarray | None = None
        self._cloud_colors: np.ndarray | None = None
        self._face_labels: np.ndarray | None = None
        self._fits: dict[int, PrimitiveFit] = {}
        self._vertex_errors: np.ndarray | None = None
        self._selected_regions: set[int] = set()
        self._hidden_regions: set[int] = set()
        self._display_mode: str = self.MODE_REGION
        self._heatmap_max_mm: float = 0.05

        # Section plane state
        self._section_enabled: bool = False
        self._section_axis: int = 2
        self._section_ratio: float = 0.5
        self._section_flip: bool = False

        # Measurement state
        self._measure_mode: str | None = None
        self._measure_pts: list[np.ndarray] = []
        self._measure_line_pts: tuple[np.ndarray, np.ndarray] | None = None

        # Hover deviation probe throttle state
        self._last_hover_ts: float = 0.0
        self._hover_active: bool = False

        # Precomputed base RGB per face for instant redraws
        self._cached_base_rgb: np.ndarray | None = None  # (M, 3) float32
        self._cached_sharp_edges: np.ndarray | None = None  # (E, 2) int64

        # Adaptive LOD caps (keeps 60 FPS even on 100k+ face industrial FBX/scans)
        self._rest_max_faces: int = 5000
        self._drag_max_faces: int = 1800
        self._rest_max_edges: int = 4000
        self._drag_max_edges: int = 1200

        self._yaw: float = math.radians(38.0)
        self._pitch: float = math.radians(28.0)
        self._zoom: float = 1.0
        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._center: np.ndarray = np.zeros(3, dtype=np.float64)
        self._scale: float = 1.0

        self._drag_btn: QtCore.Qt.MouseButton | None = None
        self._last_pos: QtCore.QPointF = QtCore.QPointF()
        self._press_pos: QtCore.QPointF = QtCore.QPointF()

        self._proj_tris: np.ndarray | None = None
        self._proj_face_ids: np.ndarray | None = None
        self._parallel_projection: bool = True
        self._flash_timer = QtCore.QTimer(self)
        self._flash_timer.setInterval(110)
        self._flash_timer.timeout.connect(self._on_flash_tick)
        self._flash_step: int = 0
        self._flash_total_steps: int = 14
        self._flash_phase: float = 0.0

    def _rebuild_color_cache(self) -> None:
        if self._cloud_points is not None and len(self._cloud_points) > 0:
            w, h = self.width(), self.height()
            rot = self._rotation_matrix()
            pts_c = (self._cloud_points - self._center) @ rot.T
            scale = min(w, h) * 0.42 * self._zoom / max(self._radius, 1e-6)
            sx = w * 0.5 + self._pan_x + pts_c[:, 0] * scale
            sy = h * 0.5 + self._pan_y - pts_c[:, 1] * scale
            cols = self._cloud_colors
            for k in range(len(sx)):
                if cols is not None:
                    r, g, b = int(cols[k, 0]), int(cols[k, 1]), int(cols[k, 2])
                    p.setPen(QtGui.QPen(QtGui.QColor(r, g, b), 2.0))
                else:
                    p.setPen(QtGui.QPen(QtGui.QColor(37, 99, 235), 2.0))
                p.drawPoint(int(sx[k]), int(sy[k]))
            p.end()
            return
        if self._mesh is None or len(self._mesh.faces) == 0:
            self._cached_base_rgb = None
            return
        m = len(self._mesh.faces)
        labels = self._face_labels if self._face_labels is not None else np.zeros(m, dtype=np.int64)

        if self._display_mode == self.MODE_HEATMAP and self._vertex_errors is not None:
            face_errs = self._vertex_errors[self._mesh.faces].mean(axis=1)
            rgb = _heatmap_rgb_vec(face_errs, self._heatmap_max_mm)
        elif self._display_mode == self.MODE_PRIMITIVE and self._fits:
            max_rid = int(labels.max()) + 1
            lut = np.full((max_rid, 3), 140.0, dtype=np.float32)
            for rid, fit in self._fits.items():
                if 0 <= rid < max_rid:
                    lut[rid] = PRIMITIVE_COLORS.get(fit.ptype, (140, 155, 175))
            rgb = lut[labels]
        elif self._display_mode == self.MODE_WIREFRAME:
            rgb = np.broadcast_to(np.array([224.0, 234.0, 246.0], dtype=np.float32), (m, 3)).copy()
        else:
            rgb = _REGION_PALETTE[labels % len(_REGION_PALETTE)].copy()

        # Highlight selected regions cleanly
        if self._selected_regions:
            sel_mask = np.isin(labels, list(self._selected_regions))
            if np.any(sel_mask):
                unsel = ~sel_mask
                rgb[unsel] = rgb[unsel] * 0.45 + np.array([212.0, 219.0, 228.0], dtype=np.float32) * 0.55
                t = float(self._flash_phase)
                hl = np.array([245.0, 158.0, 11.0], dtype=np.float32) * (1.0 - t) + np.array([255.0, 59.0, 48.0], dtype=np.float32) * t
                rgb[sel_mask] = hl

        self._cached_base_rgb = rgb


    def set_scene(
        self,
        mesh: MeshData | None,
        face_labels: np.ndarray | None,
        fits: dict[int, PrimitiveFit],
        vertex_errors: np.ndarray | None = None,
        reset_camera: bool = False,
    ) -> None:
        self._cloud_points = None
        self._cloud_colors = None
        self._mesh = mesh
        self._face_labels = face_labels
        self._fits = fits
        self._vertex_errors = vertex_errors
        if mesh is not None and len(mesh.vertices) > 0:
            bmin = mesh.vertices.min(axis=0)
            bmax = mesh.vertices.max(axis=0)
            self._center = 0.5 * (bmin + bmax)
            self._scale = max(float(np.linalg.norm(bmax - bmin)), 1e-3)
            if len(mesh.face_adjacency_edges) > 0:
                self._cached_sharp_edges = mesh.face_adjacency_edges[mesh.sharp_edge_mask]
            else:
                self._cached_sharp_edges = None
            if reset_camera:
                self.reset_view()
        else:
            self._cached_sharp_edges = None
        self._rebuild_color_cache()
        self.update()

    def _on_flash_tick(self) -> None:
        if not self._selected_regions:
            self._flash_timer.stop()
            self._flash_phase = 0.0
            return
        self._flash_step += 1
        if self._flash_step >= self._flash_total_steps:
            self._flash_timer.stop()
            self._flash_phase = 0.0
            self._rebuild_color_cache()
            self.update()
            return
        self._flash_phase = 0.5 * (1.0 + math.cos(self._flash_step * math.pi * 3.0 / (self._flash_total_steps * 0.5)))
        self._rebuild_color_cache()
        self.update()

    def set_selected_regions(self, region_ids: set[int]) -> None:
        new_sel = set(region_ids)
        changed = new_sel != self._selected_regions
        self._selected_regions = new_sel
        if new_sel and changed:
            self._flash_step = 0
            self._flash_phase = 1.0
            self._flash_timer.start()
        elif not new_sel:
            self._flash_timer.stop()
            self._flash_phase = 0.0
        self._rebuild_color_cache()
        self.update()

    def set_parallel_projection(self, enabled: bool) -> None:
        self._parallel_projection = bool(enabled)
        self.update()

    def is_parallel_projection(self) -> bool:
        return self._parallel_projection

    def set_standard_view(self, view_name: str) -> None:
        presets = {
            "front":  (0.0, 0.0),
            "back":   (180.0, 0.0),
            "left":   (90.0, 0.0),
            "right":  (-90.0, 0.0),
            "top":    (0.0, 89.5),
            "bottom": (0.0, -89.5),
            "iso":    (38.0, 28.0),
        }
        yaw_deg, pitch_deg = presets.get(view_name, (38.0, 28.0))
        self._yaw = math.radians(yaw_deg)
        self._pitch = math.radians(pitch_deg)
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self.update()

    def set_hidden_regions(self, region_ids: set[int]) -> None:
        self._hidden_regions = set(region_ids)
        self.update()

    def set_display_mode(self, mode: str) -> None:
        self._display_mode = mode
        if mode != self.MODE_HEATMAP and self._hover_active:
            self._hover_active = False
            self.hover_deviation.emit("")
        self._rebuild_color_cache()
        self.update()

    def set_vertex_errors(self, errs: np.ndarray | None, vmax_mm: float = 0.05) -> None:
        self._vertex_errors = errs
        self._heatmap_max_mm = max(vmax_mm, 1e-4)
        self._rebuild_color_cache()
        self.update()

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
        self.update()

    def set_measure_mode(self, mode: str | None) -> None:
        norm_mode = mode if mode in ("distance", "diameter") else None
        self._measure_mode = norm_mode
        self._measure_pts.clear()
        self._measure_line_pts = None
        self.setCursor(
            QtCore.Qt.CursorShape.CrossCursor
            if norm_mode is not None
            else QtCore.Qt.CursorShape.ArrowCursor
        )
        self.update()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        for ch in self.children():
            if isinstance(ch, QtWidgets.QWidget):
                ch.setGeometry(self.rect())

    def focus_regions(self, region_ids: set[int]) -> None:
        if not region_ids or self._mesh is None or self._face_labels is None:
            return
        sel_mask = np.isin(self._face_labels, list(region_ids))
        if not np.any(sel_mask):
            return
        v_idx = np.unique(self._mesh.faces[sel_mask].ravel())
        pts = self._mesh.vertices[v_idx]
        rad = max(float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))) * 0.5, 1e-3)
        full_rad = max(self._mesh.bbox_diag * 0.5, 1e-3)
        self._zoom = float(np.clip(full_rad / max(rad * 1.8, full_rad * 0.15), 1.0, 4.5))
        self.update()

    def reset_view(self) -> None:
        self._yaw = math.radians(38.0)
        self._pitch = math.radians(28.0)
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self.update()

    def _rotation_matrix(self) -> np.ndarray:
        cy, sy = math.cos(self._yaw), math.sin(self._yaw)
        cp, sp = math.cos(self._pitch), math.sin(self._pitch)
        rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]])
        rx = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]])
        swap = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])
        return rx @ swap @ rz

    def _project_points(self, pts: np.ndarray, rot: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        cam = (pts - self._center[None, :]) @ rot.T
        w = max(self.width(), 1)
        h = max(self.height(), 1)
        px_scale = min(w, h) * 0.72 * self._zoom / self._scale
        sx = w * 0.5 + self._pan_x + cam[:, 0] * px_scale
        sy = h * 0.5 + self._pan_y - cam[:, 1] * px_scale
        return np.column_stack([sx, sy]), cam[:, 2]

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        is_dragging = self._drag_btn is not None
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, not is_dragging)

        rect_f = QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        clip_path = QtGui.QPainterPath()
        clip_path.addRoundedRect(rect_f, 10.0, 10.0)
        painter.save()
        painter.setClipPath(clip_path)

        grad = QtGui.QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, QtGui.QColor("#F8FAFD"))
        grad.setColorAt(1.0, QtGui.QColor("#E9EFF7"))
        painter.fillRect(self.rect(), grad)

        if self._mesh is None or len(self._mesh.faces) == 0 or self._cached_base_rgb is None:
            self._draw_empty_state(painter)
            painter.restore()
            painter.setPen(QtGui.QPen(QtGui.QColor("#D5DCE6"), 1.0))
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect_f, 10.0, 10.0)
            return

        verts = self._mesh.vertices
        faces = self._mesh.faces
        rot = self._rotation_matrix()
        cam_normals = self._mesh.face_normals @ rot.T

        # Backface culling for closed meshes (skip when section plane exposes interior)
        if self._mesh.is_watertight and not self._section_enabled:
            vis_ids = np.where(cam_normals[:, 2] > -0.05)[0]
            if len(vis_ids) == 0:
                vis_ids = np.arange(len(faces))
        else:
            vis_ids = np.arange(len(faces))
        if self._hidden_regions and self._face_labels is not None:
            vis_ids = vis_ids[~np.isin(self._face_labels[vis_ids], list(self._hidden_regions))]

        if self._section_enabled and len(vis_ids) > 0:
            bmin = verts.min(axis=0)
            bmax = verts.max(axis=0)
            cut = float(bmin[self._section_axis] + self._section_ratio * (bmax[self._section_axis] - bmin[self._section_axis]))
            c_vals = self._mesh.face_centroids[vis_ids, self._section_axis]
            sec_mask = (c_vals <= cut) if self._section_flip else (c_vals >= cut)
            vis_ids = vis_ids[sec_mask]

        if len(vis_ids) == 0:
            self._proj_face_ids = np.empty(0, dtype=np.int64)
            self._proj_tris = np.empty((0, 3, 2), dtype=np.float64)
            self._draw_hud(painter)
            painter.restore()
            painter.setPen(QtGui.QPen(QtGui.QColor("#D5DCE6"), 1.0))
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect_f, 10.0, 10.0)
            return

        # Adaptive LOD stride BEFORE sorting & drawing (massive speedup on 50k-500k face meshes)
        max_faces = self._drag_max_faces if is_dragging else self._rest_max_faces
        if len(vis_ids) > max_faces:
            step = max(2, len(vis_ids) // max_faces)
            vis_ids = vis_ids[::step]

        pts2d, depth_v = self._project_points(verts, rot)
        tri_pts = pts2d[faces[vis_ids]]  # (K, 3, 2)

        # Sub-pixel triangle culling in pure NumPy
        ax, ay = tri_pts[:, 0, 0], tri_pts[:, 0, 1]
        bx, by = tri_pts[:, 1, 0], tri_pts[:, 1, 1]
        cx, cy = tri_pts[:, 2, 0], tri_pts[:, 2, 1]
        area2 = np.abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay))
        keep = area2 >= (1.5 if is_dragging else 0.4)
        if np.any(keep):
            vis_ids = vis_ids[keep]
            tri_pts = tri_pts[keep]

        tri_z = depth_v[faces[vis_ids]].mean(axis=1)
        order = np.argsort(tri_z)
        sorted_ids = vis_ids[order]
        sorted_tris = tri_pts[order]
        self._proj_face_ids = sorted_ids
        self._proj_tris = sorted_tris

        # Pure vectorized NumPy Lambertian shading
        light_dir = np.array([0.35, 0.55, 0.76], dtype=np.float64)
        light_dir /= np.linalg.norm(light_dir)
        lambert = np.clip(np.abs(cam_normals[sorted_ids] @ light_dir), 0.28, 1.0).astype(np.float32)
        shaded = np.clip(self._cached_base_rgb[sorted_ids] * (0.45 + 0.65 * lambert[:, None]), 0, 255).astype(np.uint8)

        alpha = 205 if self._display_mode == self.MODE_WIREFRAME else 255
        if is_dragging or len(sorted_ids) > 2500:
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
        else:
            painter.setPen(QtGui.QPen(QtGui.QColor(30, 41, 59, 42), 0.5))

        QPointF = QtCore.QPointF
        QColor = QtGui.QColor
        QPolygonF = QtGui.QPolygonF
        for i in range(len(sorted_ids)):
            t = sorted_tris[i]
            c = shaded[i]
            painter.setBrush(QColor(int(c[0]), int(c[1]), int(c[2]), alpha))
            painter.drawPolygon(
                QPolygonF([
                    QPointF(float(t[0, 0]), float(t[0, 1])),
                    QPointF(float(t[1, 0]), float(t[1, 1])),
                    QPointF(float(t[2, 0]), float(t[2, 1])),
                ])
            )

        # Sharp feature edge overlay (capped for high-FPS)
        if self._cached_sharp_edges is not None and len(self._cached_sharp_edges) > 0:
            se = self._cached_sharp_edges
            max_e = self._drag_max_edges if is_dragging else self._rest_max_edges
            if len(se) > max_e:
                se = se[:: max(2, len(se) // max_e)]
            painter.setPen(QtGui.QPen(QtGui.QColor(15, 23, 42, 180), 1.3))
            p0 = pts2d[se[:, 0]]
            p1 = pts2d[se[:, 1]]
            QLineF = QtCore.QLineF
            painter.drawLines([QLineF(float(a[0]), float(a[1]), float(b[0]), float(b[1])) for a, b in zip(p0, p1)])

        # 3D Ruler line overlay for distance measurement
        if self._measure_line_pts is not None:
            m2d, _ = self._project_points(np.vstack(self._measure_line_pts), rot)
            painter.setPen(QtGui.QPen(QtGui.QColor("#DC2626"), 2.2))
            painter.drawLine(
                QtCore.QPointF(float(m2d[0, 0]), float(m2d[0, 1])),
                QtCore.QPointF(float(m2d[1, 0]), float(m2d[1, 1])),
            )
            painter.setBrush(QtGui.QColor("#DC2626"))
            painter.drawEllipse(QtCore.QPointF(float(m2d[0, 0]), float(m2d[0, 1])), 3.5, 3.5)
            painter.drawEllipse(QtCore.QPointF(float(m2d[1, 0]), float(m2d[1, 1])), 3.5, 3.5)

        self._draw_hud(painter)
        painter.restore()
        painter.setPen(QtGui.QPen(QtGui.QColor("#D5DCE6"), 1.0))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect_f, 10.0, 10.0)

    def _draw_empty_state(self, painter: QtGui.QPainter) -> None:
        cx, cy = self.width() * 0.5, self.height() * 0.44
        r = 26.0
        pen = QtGui.QPen(QtGui.QColor("#94A3B8"), 1.6)
        pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        top = QtCore.QPointF(cx, cy - r)
        tr = QtCore.QPointF(cx + r * 0.86, cy - r * 0.45)
        br = QtCore.QPointF(cx + r * 0.86, cy + r * 0.45)
        bot = QtCore.QPointF(cx, cy + r)
        bl = QtCore.QPointF(cx - r * 0.86, cy + r * 0.45)
        tl = QtCore.QPointF(cx - r * 0.86, cy - r * 0.45)
        painter.drawPolygon(QtGui.QPolygonF([top, tr, br, bot, bl, tl]))
        painter.drawLine(tl, QtCore.QPointF(cx, cy))
        painter.drawLine(tr, QtCore.QPointF(cx, cy))
        painter.drawLine(QtCore.QPointF(cx, cy), bot)

        painter.setPen(QtGui.QColor("#334155"))
        f_title = painter.font()
        f_title.setBold(True)
        painter.setFont(f_title)
        painter.drawText(
            QtCore.QRectF(0, cy + 40, self.width(), 24),
            QtCore.Qt.AlignmentFlag.AlignCenter,
            "拖放网格文件到此处，或点击左上角打开",
        )
        f_sub = painter.font()
        f_sub.setBold(False)
        painter.setFont(f_sub)
        painter.setPen(QtGui.QColor("#64748B"))
        painter.drawText(
            QtCore.QRectF(0, cy + 64, self.width(), 20),
            QtCore.Qt.AlignmentFlag.AlignCenter,
            "支持 STL / OBJ / PLY / FBX / LAS · 自动解析面拟合与 STEP 导出",
        )

    def _draw_hud(self, painter: QtGui.QPainter) -> None:
        if self._display_mode == self.MODE_HEATMAP:
            bar_x = self.width() - 34
            bar_y = 20
            bar_h = 150
            bar_w = 14
            grad = QtGui.QLinearGradient(bar_x, bar_y + bar_h, bar_x, bar_y)
            grad.setColorAt(0.0, QtGui.QColor(32, 112, 224))
            grad.setColorAt(0.5, QtGui.QColor(46, 196, 104))
            grad.setColorAt(1.0, QtGui.QColor(228, 54, 54))
            painter.setBrush(grad)
            painter.setPen(QtGui.QPen(QtGui.QColor("#64748B"), 1.0))
            painter.drawRoundedRect(bar_x, bar_y, bar_w, bar_h, 3, 3)
            painter.setPen(QtGui.QColor("#1E293B"))
            painter.drawText(bar_x - 56, bar_y + 10, f"{self._heatmap_max_mm:.3f}mm")
            painter.drawText(bar_x - 56, bar_y + bar_h // 2 + 4, f"{self._heatmap_max_mm * 0.5:.3f}mm")
            painter.drawText(bar_x - 42, bar_y + bar_h, "0.000")
        elif self._display_mode == self.MODE_PRIMITIVE:
            x, y = 14, 14
            painter.setBrush(QtGui.QColor(255, 255, 255, 225))
            painter.setPen(QtGui.QPen(QtGui.QColor("#CBD5E1"), 1.0))
            painter.drawRoundedRect(x, y, 114, 146, 6, 6)
            labels = [
                ("平面 Plane", PrimitiveType.PLANE),
                ("圆柱 Cyl", PrimitiveType.CYLINDER),
                ("圆锥 Cone", PrimitiveType.CONE),
                ("球面 Sph", PrimitiveType.SPHERE),
                ("圆环 Torus", PrimitiveType.TORUS),
                ("倒角 Fillet", PrimitiveType.FILLET),
                ("自由 Free", PrimitiveType.FREEFORM),
            ]
            for i, (txt, pt) in enumerate(labels):
                rgb = PRIMITIVE_COLORS[pt]
                ry = y + 10 + i * 19
                painter.setBrush(QtGui.QColor(*rgb))
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.drawRoundedRect(x + 8, ry + 2, 12, 12, 3, 3)
                painter.setPen(QtGui.QColor("#1E293B"))
                painter.drawText(x + 26, ry + 13, txt)

    def _pick_face_at(self, pos: QtCore.QPointF) -> int | None:
        """Vectorized NumPy barycentric hit-test returning original face index (<1 ms)."""
        if self._proj_tris is None or self._proj_face_ids is None or len(self._proj_tris) == 0:
            return None
        px, py = float(pos.x()), float(pos.y())
        t = self._proj_tris
        x1, y1 = t[:, 0, 0], t[:, 0, 1]
        x2, y2 = t[:, 1, 0], t[:, 1, 1]
        x3, y3 = t[:, 2, 0], t[:, 2, 1]
        denom = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
        valid = np.abs(denom) > 1e-8
        safe_denom = np.where(valid, denom, 1.0)
        a = ((y2 - y3) * (px - x3) + (x3 - x2) * (py - y3)) / safe_denom
        b = ((y3 - y1) * (px - x3) + (x1 - x3) * (py - y3)) / safe_denom
        c = 1.0 - a - b
        hits = np.where(valid & (a >= -1e-4) & (b >= -1e-4) & (c >= -1e-4))[0]
        if len(hits) == 0:
            centers = t.mean(axis=1)
            d2 = (centers[:, 0] - px) ** 2 + (centers[:, 1] - py) ** 2
            best = int(np.argmin(d2))
            if float(d2[best]) <= 14.0 * 14.0:
                return int(self._proj_face_ids[best])
            return None
        return int(self._proj_face_ids[hits[-1]])

    def _pick_region_at(self, pos: QtCore.QPointF) -> int | None:
        if self._face_labels is None:
            return None
        fid = self._pick_face_at(pos)
        if fid is None:
            return None
        return int(self._face_labels[fid])

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == QtCore.Qt.Key.Key_Escape and self._measure_mode is not None:
            self.set_measure_mode(None)
            self.measure_mode_changed.emit("")
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        self._drag_btn = event.button()
        self._last_pos = event.position()
        self._press_pos = event.position()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._drag_btn is None:
            if (
                self._display_mode == self.MODE_HEATMAP
                and self._vertex_errors is not None
                and self._mesh is not None
            ):
                now = time.monotonic()
                if now - self._last_hover_ts >= 0.04:
                    self._last_hover_ts = now
                    fid = self._pick_face_at(event.position())
                    if fid is not None and 0 <= fid < len(self._mesh.faces):
                        err = float(self._vertex_errors[self._mesh.faces[fid]].mean())
                        self._hover_active = True
                        self.hover_deviation.emit(f"悬停偏差: {err:.4f} mm")
                    elif self._hover_active:
                        self._hover_active = False
                        self.hover_deviation.emit("")
            return
        delta = event.position() - self._last_pos
        self._last_pos = event.position()
        if self._drag_btn == QtCore.Qt.MouseButton.LeftButton:
            self._yaw += float(delta.x()) * 0.01
            self._pitch = float(np.clip(self._pitch + float(delta.y()) * 0.01, -1.45, 1.45))
            self.update()
        elif self._drag_btn in (QtCore.Qt.MouseButton.MiddleButton, QtCore.Qt.MouseButton.RightButton):
            self._pan_x += float(delta.x())
            self._pan_y += float(delta.y())
            self.update()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._drag_btn == QtCore.Qt.MouseButton.LeftButton:
            if (event.position() - self._press_pos).manhattanLength() < 4.0:
                if self._measure_mode == "distance":
                    fid = self._pick_face_at(event.position())
                    if fid is not None and self._mesh is not None:
                        pt = self._mesh.face_centroids[fid].copy()
                        self._measure_pts.append(pt)
                        if len(self._measure_pts) == 2:
                            p1, p2 = self._measure_pts[0], self._measure_pts[1]
                            diff = p2 - p1
                            dist = float(np.linalg.norm(diff))
                            dx, dy, dz = abs(float(diff[0])), abs(float(diff[1])), abs(float(diff[2]))
                            self._measure_line_pts = (p1, p2)
                            self._measure_pts.clear()
                            self.measure_result.emit(
                                f"测距: {dist:.2f} mm (ΔX={dx:.2f}, ΔY={dy:.2f}, ΔZ={dz:.2f})"
                            )
                            self.update()
                elif self._measure_mode == "diameter":
                    fid = self._pick_face_at(event.position())
                    if fid is not None and self._face_labels is not None and self._mesh is not None:
                        rid = int(self._face_labels[fid])
                        pt = self._mesh.face_centroids[fid].copy()
                        self.measure_result.emit(
                            format_diameter_measurement(rid, self._fits.get(rid), pt)
                        )
                else:
                    rid = self._pick_region_at(event.position())
                    if rid is not None:
                        ctrl = bool(event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier)
                        self.region_clicked.emit(rid, ctrl)
        was_dragging = self._drag_btn is not None
        self._drag_btn = None
        if was_dragging:
            self.update()

    def wheelEvent(self, event: QtGui.QWheelEvent) -> None:
        delta = event.angleDelta().y()
        factor = 1.12 if delta > 0 else 1.0 / 1.12
        self._zoom = float(np.clip(self._zoom * factor, 0.2, 8.0))
        self.update()
