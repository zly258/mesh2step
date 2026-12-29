"""Self-contained HTML quality assurance (QA) inspection report generator."""

from __future__ import annotations

import base64
import datetime
import html
import io
from pathlib import Path
from typing import Any

import numpy as np

from ..core.types import FaceRegion, PrimitiveFit, PrimitiveType, ReconstructionReport
from ..io.denoising import remove_outlier_spikes


def _format_vec(vec: Any) -> str:
    arr = np.asarray(vec, dtype=np.float64).ravel()
    if len(arr) == 3:
        return f"({arr[0]:.3f}, {arr[1]:.3f}, {arr[2]:.3f})"
    return ", ".join(f"{x:.3f}" for x in arr)


def _format_primitive_params(fit: PrimitiveFit) -> str:
    """Format key geometric parameters of a PrimitiveFit for the QA table."""
    p = fit.params or {}
    parts: list[str] = []
    if fit.ptype == PrimitiveType.PLANE:
        if "normal" in p:
            parts.append(f"法向 n={_format_vec(p['normal'])}")
        if "origin" in p:
            parts.append(f"原点 o={_format_vec(p['origin'])}")
    elif fit.ptype == PrimitiveType.CYLINDER:
        if "radius" in p:
            parts.append(f"半径 R={float(p['radius']):.3f} mm")
        if "axis" in p:
            parts.append(f"轴向 a={_format_vec(p['axis'])}")
        if "outward" in p:
            parts.append("外柱面" if p["outward"] else "内孔面")
    elif fit.ptype == PrimitiveType.CONE:
        if "half_angle" in p:
            parts.append(f"半顶角 α={float(np.rad2deg(p['half_angle'])):.2f}°")
        if "ref_radius" in p:
            parts.append(f"参考半径 R₀={float(p['ref_radius']):.3f} mm")
        if "axis" in p:
            parts.append(f"轴向 a={_format_vec(p['axis'])}")
    elif fit.ptype == PrimitiveType.SPHERE:
        if "radius" in p:
            parts.append(f"半径 R={float(p['radius']):.3f} mm")
        if "center" in p:
            parts.append(f"球心 c={_format_vec(p['center'])}")
    elif fit.ptype == PrimitiveType.TORUS:
        if "major_radius" in p:
            parts.append(f"主半径 R={float(p['major_radius']):.3f} mm")
        if "minor_radius" in p:
            parts.append(f"管半径 r={float(p['minor_radius']):.3f} mm")
        if "axis" in p:
            parts.append(f"轴向 a={_format_vec(p['axis'])}")
    elif fit.ptype == PrimitiveType.FILLET:
        if "radius" in p:
            parts.append(f"圆角半径 R={float(p['radius']):.3f} mm")
        else:
            parts.append("圆角过渡面")
    else:
        parts.append("自由曲面 (B-Spline)")

    if "normal_rms_deg" in p:
        parts.append(f"法向偏差 {float(p['normal_rms_deg']):.2f}°")
    return " · ".join(parts) if parts else "—"


def _encode_rgb_png(rgb: np.ndarray) -> bytes:
    """Encode an (H, W, 3) uint8 RGB array to a standard PNG byte string using stdlib only."""
    import struct
    import zlib

    h, w, _ = rgb.shape
    raw = b"".join(bytes([0]) + rgb[y].tobytes() for y in range(h))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        bytes([137, 80, 78, 71, 13, 10, 26, 10])
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )


def _render_error_chart_png_fallback(
    errs: np.ndarray, p50: float, p95: float, p99: float, max_e: float
) -> bytes:
    """Zero-dependency dual-panel (histogram + CDF) PNG renderer when matplotlib is absent."""
    W, H = 960, 360
    img = np.full((H, W, 3), 255, dtype=np.uint8)
    x_upper = max(0.065, p99 * 1.25, max_e * 1.05)

    def _hline(y: int, x0: int, x1: int, color: tuple[int, int, int]) -> None:
        if 0 <= y < H:
            img[y, max(0, x0) : min(W, x1)] = color

    def _vline(x: int, y0: int, y1: int, color: tuple[int, int, int]) -> None:
        if 0 <= x < W:
            img[max(0, y0) : min(H, y1), x] = color

    # Left panel: Histogram [50..450, 35..310]
    lx0, lx1, ly0, ly1 = 50, 450, 35, 310
    _hline(ly1, lx0, lx1, (100, 116, 139))
    _vline(lx0, ly0, ly1, (100, 116, 139))
    bins = min(32, max(12, int(np.sqrt(len(errs)))))
    counts, _ = np.histogram(errs, bins=bins, range=(0.0, x_upper))
    max_c = max(1, int(counts.max()))
    bar_w = max(2, (lx1 - lx0) // bins)
    for i, c in enumerate(counts):
        bh = int((ly1 - ly0 - 8) * (float(c) / max_c))
        bx0 = lx0 + 1 + i * bar_w
        bx1 = min(lx1, bx0 + max(1, bar_w - 2))
        if bh > 0:
            img[ly1 - bh : ly1, bx0:bx1] = (37, 99, 235)
    for thresh, col in ((0.02, (5, 150, 105)), (0.05, (220, 38, 38))):
        tx = lx0 + int((thresh / x_upper) * (lx1 - lx0))
        if lx0 < tx < lx1:
            for y in range(ly0, ly1, 6):
                _vline(tx, y, min(ly1, y + 3), col)

    # Right panel: CDF [520..920, 35..310]
    rx0, rx1, ry0, ry1 = 520, 920, 35, 310
    _hline(ry1, rx0, rx1, (100, 116, 139))
    _vline(rx0, ry0, ry1, (100, 116, 139))
    sorted_e = np.sort(errs)
    n_pts = len(sorted_e)
    for px in range(rx0, rx1):
        val = ((px - rx0) / max(1, rx1 - rx0)) * x_upper
        frac = float(np.searchsorted(sorted_e, val, side="right")) / max(1, n_pts)
        py = ry1 - int(frac * (ry1 - ry0 - 6))
        img[max(ry0, py) : ry1, px] = (219, 234, 254)
        img[max(ry0, py - 1) : min(ry1, py + 2), px] = (29, 78, 216)
    for q_val, q_frac, col in ((p50, 0.50, (2, 132, 199)), (p95, 0.95, (217, 119, 6)), (p99, 0.99, (220, 38, 38))):
        qx = rx0 + int(min(1.0, q_val / x_upper) * (rx1 - rx0))
        qy = ry1 - int(q_frac * (ry1 - ry0 - 6))
        img[max(0, qy - 3) : min(H, qy + 4), max(0, qx - 3) : min(W, qx + 4)] = col

    return _encode_rgb_png(img)


def _render_error_chart_base64(vertex_errors_mm: np.ndarray) -> tuple[str, dict[str, float]]:
    """Render a dual-subplot PNG (histogram + CDF with P50/P95/P99) using headless Agg or stdlib fallback."""
    errs = np.asarray(vertex_errors_mm, dtype=np.float64).ravel()
    errs = errs[np.isfinite(errs)]
    errs = np.clip(errs, 0.0, None)
    if len(errs) == 0:
        errs = np.array([0.0], dtype=np.float64)

    p50, p95, p99 = [float(x) for x in np.percentile(errs, [50, 95, 99])]
    max_e = float(np.max(errs))
    mean_e = float(np.mean(errs))
    stats = {"p50": p50, "p95": p95, "p99": p99, "max": max_e, "mean": mean_e}

    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
    except Exception:
        png_bytes = _render_error_chart_png_fallback(errs, p50, p95, p99, max_e)
        return base64.b64encode(png_bytes).decode("ascii"), stats

    fig = Figure(figsize=(11.2, 4.3), dpi=160, facecolor="#ffffff")
    FigureCanvasAgg(fig)
    ax_hist, ax_cdf = fig.subplots(1, 2)

    x_upper = max(0.065, p99 * 1.25, max_e * 1.05)
    bins = min(48, max(12, int(np.sqrt(len(errs)))))

    # Left subplot: Histogram + 0.02 / 0.05 mm acceptance thresholds
    ax_hist.hist(
        errs,
        bins=bins,
        range=(0.0, x_upper),
        color="#2563eb",
        alpha=0.82,
        edgecolor="#ffffff",
        linewidth=0.6,
    )
    ax_hist.axvline(0.02, color="#059669", linestyle="--", linewidth=1.6, label="0.02 mm (Strict)")
    ax_hist.axvline(0.05, color="#dc2626", linestyle="--", linewidth=1.6, label="0.05 mm (Target)")
    ax_hist.set_title("Vertex Deviation Distribution", fontsize=11, fontweight="bold", color="#0f172a", pad=10)
    ax_hist.set_xlabel("Deviation (mm)", fontsize=9.5, color="#334155")
    ax_hist.set_ylabel("Vertex Count", fontsize=9.5, color="#334155")
    ax_hist.grid(True, linestyle=":", alpha=0.5, color="#cbd5e1")
    ax_hist.spines["top"].set_visible(False)
    ax_hist.spines["right"].set_visible(False)
    ax_hist.legend(frameon=True, facecolor="#f8fafc", edgecolor="#e2e8f0", fontsize=8.5, loc="upper right")

    # Right subplot: Cumulative Error Distribution (CDF) + P50 / P95 / P99 markers
    sorted_e = np.sort(errs)
    cdf_pct = np.linspace(0.0, 100.0, len(sorted_e))
    ax_cdf.plot(sorted_e, cdf_pct, color="#1d4ed8", linewidth=2.2, label="Empirical CDF")
    ax_cdf.fill_between(sorted_e, cdf_pct, color="#3b82f6", alpha=0.10)

    ax_cdf.axvline(0.02, color="#059669", linestyle=":", linewidth=1.3, alpha=0.8)
    ax_cdf.axvline(0.05, color="#dc2626", linestyle=":", linewidth=1.3, alpha=0.8)

    markers = [
        ("P50", p50, 50.0, "#0284c7"),
        ("P95", p95, 95.0, "#d97706"),
        ("P99", p99, 99.0, "#dc2626"),
    ]
    for label, val, pct, color in markers:
        ax_cdf.scatter([val], [pct], color=color, s=36, zorder=5, edgecolor="#ffffff", linewidth=0.8)
        ax_cdf.axhline(pct, color=color, linestyle="--", linewidth=0.8, alpha=0.45)
        ax_cdf.annotate(
            f"{label}: {val:.4f} mm",
            xy=(val, pct),
            xytext=(8, -10 if pct > 90 else -6),
            textcoords="offset points",
            fontsize=8.2,
            fontweight="bold",
            color=color,
            bbox=dict(boxstyle="round,pad=0.22", facecolor="#ffffff", edgecolor=color, alpha=0.9),
        )

    ax_cdf.set_xlim(0.0, x_upper)
    ax_cdf.set_ylim(0.0, 104.0)
    ax_cdf.set_title("Cumulative Error Quantile Curve (CDF)", fontsize=11, fontweight="bold", color="#0f172a", pad=10)
    ax_cdf.set_xlabel("Deviation (mm)", fontsize=9.5, color="#334155")
    ax_cdf.set_ylabel("Cumulative Percentage (%)", fontsize=9.5, color="#334155")
    ax_cdf.grid(True, linestyle=":", alpha=0.5, color="#cbd5e1")
    ax_cdf.spines["top"].set_visible(False)
    ax_cdf.spines["right"].set_visible(False)
    ax_cdf.legend(frameon=True, facecolor="#f8fafc", edgecolor="#e2e8f0", fontsize=8.5, loc="lower right")

    fig.tight_layout(pad=1.6)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return b64, stats


_PTYPE_META: dict[str, tuple[str, str, str]] = {
    "plane": ("平面 Plane", "#dbeafe", "#1e40af"),
    "cylinder": ("圆柱 Cylinder", "#dcfce7", "#166534"),
    "cone": ("圆锥 Cone", "#fef3c7", "#92400e"),
    "sphere": ("球面 Sphere", "#f3e8ff", "#6b21a8"),
    "torus": ("环面 Torus", "#ffe4e6", "#9f1239"),
    "fillet": ("圆角 Fillet", "#e0f2fe", "#075985"),
    "freeform": ("自由曲面 Freeform", "#f1f5f9", "#334155"),
}


def export_qa_report_html(
    report: ReconstructionReport,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    vertex_errors_mm: np.ndarray | Sequence[float] | None,
    output_html: str | Path,
) -> Path:
    """Export a self-contained HTML reverse-engineering QA report with embedded Base64 charts."""
    out_path = Path(output_html)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if vertex_errors_mm is None or len(vertex_errors_mm) == 0:
        fallback_errs = [fits[r.region_id].rms_error for r in regions if r.region_id in fits]
        errs_arr = np.asarray(fallback_errs if fallback_errs else [report.brep_rms_mm], dtype=np.float64)
    else:
        errs_arr = np.asarray(vertex_errors_mm, dtype=np.float64)

    chart_b64, err_stats = _render_error_chart_base64(errs_arr)
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Top acceptance badges
    delivery = report.delivery_audit
    grade = report.quality_grade
    grade_cls = "badge-pass" if grade in ("A", "B") else "badge-warn" if grade == "C" else "badge-fail"
    measurements = delivery.get("deviation", {})
    delivery_summary = html.escape(str({k: delivery.get(k) for k in ("num_solids", "num_shells", "free_edges", "faces_outside_solids", "standalone_faces", "invalid_faces")}))
    reasons = html.escape("; ".join(delivery.get("quality_reasons", [])))
    deviation_summary = html.escape(str({k: measurements.get(k) for k in ("mesh_to_step", "step_to_mesh", "bbox_max_difference_mm", "volume_relative_difference")}))
    brep_badge_cls = "badge-pass" if report.brep_valid else "badge-fail"
    brep_badge_txt = "BRepCheck 合法 · PASS" if report.brep_valid else "BRepCheck 异常 · FAIL"

    solid_badge_cls = "badge-pass" if report.is_solid else "badge-warn"
    solid_badge_txt = "闭合 Solid · YES" if report.is_solid else "非闭合 Solid · NO"

    fit_rms_cls = "badge-pass" if report.fit_rms_mm <= 0.05 else "badge-warn"
    brep_rms_cls = "badge-pass" if report.brep_rms_mm <= 0.05 else "badge-warn"

    # Primitive composition cards
    total_regs = max(1, report.num_regions or len(regions))
    prim_cards_html: list[str] = []
    for pkey, count in sorted(report.primitive_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        label, bg, fg = _PTYPE_META.get(pkey, (pkey, "#f1f5f9", "#334155"))
        pct = 100.0 * count / total_regs
        prim_cards_html.append(
            f'<div class="stat-card">'
            f'<div class="stat-pill" style="background:{bg};color:{fg};">{html.escape(label)}</div>'
            f'<div class="stat-value">{count}</div>'
            f'<div class="stat-sub">占比 {pct:.1f}%</div>'
            f"</div>"
        )
    if not prim_cards_html:
        prim_cards_html.append('<div class="stat-card"><div class="stat-sub">无基元记录</div></div>')

    # Per-region detail table rows
    region_rows_html: list[str] = []
    for reg in sorted(regions, key=lambda r: r.region_id):
        fit = fits.get(reg.region_id)
        if fit is None:
            ptype_val = "unknown"
            rms_str = "—"
            max_str = "—"
            params_str = "—"
            rms_cls = ""
        else:
            ptype_val = fit.ptype.value
            rms_str = f"{fit.rms_error:.5f}"
            max_str = f"{fit.max_error:.5f}"
            params_str = _format_primitive_params(fit)
            rms_cls = "num-ok" if fit.rms_error <= 0.05 else "num-warn"

        label, bg, fg = _PTYPE_META.get(ptype_val, (ptype_val, "#f1f5f9", "#334155"))
        region_rows_html.append(
            "<tr>"
            f'<td class="mono">R{reg.region_id}</td>'
            f'<td><span class="type-tag" style="background:{bg};color:{fg};">{html.escape(label)}</span></td>'
            f'<td class="num">{len(reg.face_indices)}</td>'
            f'<td class="num">{reg.area:.2f}</td>'
            f'<td class="num {rms_cls}">{rms_str}</td>'
            f'<td class="num">{max_str}</td>'
            f'<td class="params">{html.escape(params_str)}</td>'
            "</tr>"
        )

    warnings_html = ""
    if report.warnings:
        items = "".join(f"<li>{html.escape(str(w))}</li>" for w in report.warnings)
        warnings_html = (
            '<section class="card warn-card">'
            "<h2>重建告警与降级日志</h2>"
            f"<ul>{items}</ul>"
            "</section>"
        )

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Mesh2STEP 逆向质检报告 — {html.escape(Path(report.input_path).name)}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px 20px 48px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      background: #f8fafc;
      color: #0f172a;
      line-height: 1.55;
    }}
    .container {{ max-width: 1140px; margin: 0 auto; }}
    .header {{
      background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
      color: #ffffff;
      border-radius: 14px;
      padding: 24px 28px;
      margin-bottom: 20px;
      box-shadow: 0 8px 24px rgba(15, 23, 42, 0.12);
    }}
    .header h1 {{ margin: 0 0 6px; font-size: 22px; font-weight: 700; letter-spacing: 0.2px; }}
    .meta-row {{
      display: flex; flex-wrap: wrap; gap: 16px;
      font-size: 13px; color: #cbd5e1; margin-top: 8px;
    }}
    .badges {{
      display: flex; flex-wrap: wrap; gap: 10px; margin-top: 18px;
    }}
    .badge {{
      display: inline-flex; align-items: center; gap: 6px;
      padding: 7px 14px; border-radius: 999px;
      font-size: 13px; font-weight: 600;
    }}
    .badge-pass {{ background: #dcfce7; color: #166534; }}
    .badge-fail {{ background: #fee2e2; color: #991b1b; }}
    .badge-warn {{ background: #fef3c7; color: #92400e; }}
    .badge-info {{ background: #e0f2fe; color: #075985; }}

    .card {{
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 20px 24px;
      margin-bottom: 20px;
      box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
    }}
    .card h2 {{
      margin: 0 0 14px; font-size: 16px; font-weight: 700; color: #0f172a;
      border-left: 4px solid #2563eb; padding-left: 10px;
    }}
    .stats-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
      gap: 12px;
    }}
    .stat-card {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      padding: 14px 16px;
    }}
    .stat-pill {{
      display: inline-block; padding: 2px 9px; border-radius: 999px;
      font-size: 12px; font-weight: 600; margin-bottom: 8px;
    }}
    .stat-value {{ font-size: 24px; font-weight: 700; color: #0f172a; }}
    .stat-sub {{ font-size: 12px; color: #64748b; margin-top: 2px; }}

    .kpi-strip {{
      display: flex; flex-wrap: wrap; gap: 18px;
      margin-top: 12px; padding-top: 12px;
      border-top: 1px dashed #e2e8f0; font-size: 13px; color: #475569;
    }}
    .kpi-strip strong {{ color: #0f172a; }}

    .chart-wrap {{ text-align: center; }}
    .chart-wrap img {{
      max-width: 100%; height: auto; border-radius: 8px;
      border: 1px solid #e2e8f0;
    }}
    .quantile-bar {{
      display: flex; flex-wrap: wrap; justify-content: center; gap: 14px;
      margin-top: 12px;
    }}
    .q-pill {{
      background: #f1f5f9; border-radius: 8px; padding: 6px 12px;
      font-size: 13px; color: #334155;
    }}
    .q-pill strong {{ color: #0f172a; }}

    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th {{
      background: #f1f5f9; color: #334155; font-weight: 600;
      text-align: left; padding: 10px 12px; border-bottom: 2px solid #cbd5e1;
      white-space: nowrap;
    }}
    td {{
      padding: 9px 12px; border-bottom: 1px solid #e2e8f0; vertical-align: middle;
    }}
    tr:hover td {{ background: #f8fafc; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 600; }}
    .num-ok {{ color: #059669; font-weight: 600; }}
    .num-warn {{ color: #d97706; font-weight: 600; }}
    .type-tag {{
      display: inline-block; padding: 2px 8px; border-radius: 6px;
      font-size: 12px; font-weight: 600; white-space: nowrap;
    }}
    .params {{ color: #334155; font-size: 12.5px; }}
    .warn-card {{ border-color: #fde68a; background: #fffbeb; }}
    .warn-card ul {{ margin: 0; padding-left: 20px; color: #92400e; font-size: 13px; }}
    .footer {{ text-align: center; font-size: 12px; color: #94a3b8; margin-top: 16px; }}
  </style>
</head>
<body>
  <div class="container">
    <header class="header">
      <h1>Mesh2STEP 逆向工程质检报告</h1>
      <div class="meta-row">
        <span>输入网格: <strong>{html.escape(Path(report.input_path).name)}</strong></span>
        <span>输出 STEP: <strong>{html.escape(Path(report.output_step).name)}</strong></span>
        <span>几何内核: <strong>{html.escape(report.occ_backend)}</strong></span>
        <span>生成时间: <strong>{now_str}</strong></span>
      </div>
      <div class="badges">
        <span class="badge {grade_cls}">STEP 交付等级: {html.escape(grade)}</span>
        <span class="badge {brep_badge_cls}">{brep_badge_txt}</span>
        <span class="badge {solid_badge_cls}">{solid_badge_txt}</span>
        <span class="badge {fit_rms_cls}">解析区域拟合 RMS: {report.fit_rms_mm:.4f} mm （面积覆盖 {report.analytic_fit_area_ratio:.1%}）</span>
        <span class="badge {brep_rms_cls}">重建过程 RMS: {report.brep_rms_mm:.4f} mm</span>
        <span class="badge badge-info">耗时: {report.elapsed_sec:.2f} s</span>
      </div>
    </header>

    <section class="card">
      <h2>基元组成与模型概览</h2>
      <div class="stats-grid">
        {"".join(prim_cards_html)}
      </div>
      <div class="kpi-strip">
        <span>顶点数: <strong>{report.num_vertices:,}</strong></span>
        <span>输入面片数: <strong>{report.num_faces_in:,}</strong></span>
        <span>分割区域数: <strong>{report.num_regions}</strong></span>
        <span>实体体积: <strong>{report.volume_mm3:,.2f} mm³</strong></span>
        <span>最大拟合偏差: <strong>{report.fit_max_mm:.4f} mm</strong></span>
        <span>重建过程最大偏差: <strong>{report.brep_max_mm:.4f} mm</strong></span>
        <span>重建圆角: <strong>{report.fillets_rebuilt}</strong></span>
        <span>自由曲面: <strong>{report.freeform_faces}</strong></span>
      </div>
    </section>

    <section class="card">
      <h2>最终 STEP 独立回读</h2>
      <p>{delivery_summary}</p><p>{reasons}</p>
      <p>双向抽样偏差（非连续 Hausdorff 或制造认证）：{deviation_summary}</p>
      <h2>拟合顶点偏差分布与累计误差分位曲线</h2>
      <div class="chart-wrap">
        <img src="data:image/png;base64,{chart_b64}" alt="Vertex Deviation Histogram and CDF" />
      </div>
      <div class="quantile-bar">
        <div class="q-pill">Mean: <strong>{err_stats["mean"]:.5f} mm</strong></div>
        <div class="q-pill">P50: <strong>{err_stats["p50"]:.5f} mm</strong></div>
        <div class="q-pill">P95: <strong>{err_stats["p95"]:.5f} mm</strong></div>
        <div class="q-pill">P99: <strong>{err_stats["p99"]:.5f} mm</strong></div>
        <div class="q-pill">Max: <strong>{err_stats["max"]:.5f} mm</strong></div>
      </div>
    </section>

    <section class="card">
      <h2>逐区域解析拟合明细表（共 {len(regions)} 个区域）</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>区域 ID</th>
              <th>基元类型</th>
              <th class="num">面片数</th>
              <th class="num">面积 (mm²)</th>
              <th class="num">RMS 误差 (mm)</th>
              <th class="num">Max 误差 (mm)</th>
              <th>关键几何参数</th>
            </tr>
          </thead>
          <tbody>
            {"".join(region_rows_html)}
          </tbody>
        </table>
      </div>
    </section>

    {warnings_html}

    <footer class="footer">
      Generated by Mesh2STEP V2.0 QA Report Module · Self-contained HTML Report
    </footer>
  </div>
</body>
</html>
"""
    out_path.write_text(html_doc, encoding="utf-8")
    return out_path
