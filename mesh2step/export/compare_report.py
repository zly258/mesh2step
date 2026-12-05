"""Self-contained Chinese HTML quality-inspection report for Mesh-vs-STEP comparison."""

from __future__ import annotations

import datetime
import html
from pathlib import Path

import numpy as np

from ..core.types import MeshData
from ..io.step_loader import StepComparisonResult


def _fmt_mm(val: float | None, digits: int = 4) -> str:
    if val is None or not np.isfinite(val):
        return "—"
    return f"{float(val):.{digits}f} mm"


def _fmt_num(val: float | None, digits: int = 2, suffix: str = "") -> str:
    if val is None or not np.isfinite(val):
        return "—"
    return f"{float(val):,.{digits}f}{suffix}"


def _clean_errors(errors: np.ndarray | None) -> np.ndarray:
    if errors is None:
        return np.zeros(0, dtype=np.float64)
    arr = np.asarray(errors, dtype=np.float64).ravel()
    arr = arr[np.isfinite(arr)]
    return np.clip(arr, 0.0, None)


def _metric_grade(val: float | None, good: float, warn: float) -> tuple[str, str]:
    """Return (css_class, chinese_status_label) for a lower-is-better metric."""
    if val is None or not np.isfinite(val):
        return "tone-muted", "无数据"
    if val <= good:
        return "tone-pass", "优良"
    if val <= warn:
        return "tone-warn", "关注"
    return "tone-fail", "超差"


def _build_histogram_svg(
    errs: np.ndarray,
    mean_mm: float | None,
    p95_mm: float | None,
) -> tuple[str, str]:
    """Build a self-contained inline SVG deviation histogram and caption note."""
    w, h = 880, 320
    ml, mr, mt, mb = 72, 28, 36, 54
    pw = w - ml - mr
    ph = h - mt - mb

    if len(errs) == 0:
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="偏差分布直方图" style="width:100%;height:auto;display:block;">'
            f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#f8fafc" stroke="#e2e8f0"/>'
            f'<text x="{w / 2:.1f}" y="{h / 2:.1f}" text-anchor="middle" '
            f'font-size="14" fill="#64748b">暂无顶点偏差数据，无法绘制分布直方图</text>'
            f"</svg>"
        )
        return svg, "未提供逐顶点偏差数组。"

    max_e = float(np.max(errs))
    p99 = float(np.percentile(errs, 99))

    # Avoid a single extreme outlier squashing the entire distribution into one bin
    clipped_tail = False
    if max_e > 0.0 and p99 > 0.0 and max_e > p99 * 3.0 and max_e > 0.15:
        x_upper = max(0.06, p99 * 1.25)
        clipped_tail = True
    else:
        x_upper = max(0.06, max_e * 1.08)

    n_bins = min(40, max(12, int(round(np.sqrt(len(errs)) / 2.0))))
    in_range = errs[errs <= x_upper]
    overflow_cnt = int(len(errs) - len(in_range))
    counts, edges = np.histogram(in_range, bins=n_bins, range=(0.0, x_upper))
    max_cnt = int(np.max(counts)) if len(counts) > 0 else 1
    max_cnt = max(max_cnt, 1)

    def x_px(val: float) -> float:
        return ml + (val / x_upper) * pw

    def y_px(cnt: float) -> float:
        return mt + ph - (cnt / max_cnt) * ph

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'role="img" aria-label="顶点偏差分布直方图" style="width:100%;height:auto;display:block;">',
        "<defs>"
        '<linearGradient id="barGrad" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#2563eb" stop-opacity="0.95"/>'
        '<stop offset="100%" stop-color="#60a5fa" stop-opacity="0.78"/>'
        "</linearGradient>"
        "</defs>",
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#ffffff"/>',
    ]

    # Horizontal gridlines & Y ticks
    n_yticks = 5
    for i in range(n_yticks + 1):
        frac = i / n_yticks
        val_y = max_cnt * frac
        yy = y_px(val_y)
        stroke = "#cbd5e1" if i == 0 else "#e2e8f0"
        dash = "" if i == 0 else ' stroke-dasharray="3,4"'
        parts.append(
            f'<line x1="{ml}" y1="{yy:.1f}" x2="{ml + pw}" y2="{yy:.1f}" '
            f'stroke="{stroke}" stroke-width="1"{dash}/>'
        )
        parts.append(
            f'<text x="{ml - 10}" y="{yy + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="#64748b">{int(round(val_y)):,}</text>'
        )

    # Bars
    total_n = len(errs)
    bar_gap = 1.5
    for idx, cnt in enumerate(counts):
        if cnt <= 0:
            continue
        x0 = x_px(float(edges[idx]))
        x1 = x_px(float(edges[idx + 1]))
        bw = max(1.5, (x1 - x0) - bar_gap)
        bx = x0 + bar_gap * 0.5
        by = y_px(float(cnt))
        bh = (mt + ph) - by
        pct = 100.0 * cnt / total_n
        tip = (
            f"区间 [{edges[idx]:.4f}, {edges[idx + 1]:.4f}] mm："
            f"{int(cnt):,} 顶点 ({pct:.2f}%)"
        )
        parts.append(
            f'<rect x="{bx:.2f}" y="{by:.2f}" width="{bw:.2f}" height="{bh:.2f}" '
            f'rx="2" fill="url(#barGrad)"><title>{html.escape(tip)}</title></rect>'
        )

    # Reference vertical lines (thresholds & statistics)
    ref_lines: list[tuple[float, str, str, str]] = [
        (0.02, "#059669", "0.02 mm 严控线", "5,4"),
        (0.05, "#dc2626", "0.05 mm 目标线", "5,4"),
    ]
    if mean_mm is not None and np.isfinite(mean_mm):
        ref_lines.append((float(mean_mm), "#0284c7", f"Mean {mean_mm:.4f}", "2,3"))
    if p95_mm is not None and np.isfinite(p95_mm):
        ref_lines.append((float(p95_mm), "#d97706", f"P95 {p95_mm:.4f}", "6,3"))

    legend_items: list[tuple[str, str]] = []
    for val, color, label, dash in ref_lines:
        if 0.0 <= val <= x_upper:
            xx = x_px(val)
            parts.append(
                f'<line x1="{xx:.2f}" y1="{mt}" x2="{xx:.2f}" y2="{mt + ph}" '
                f'stroke="{color}" stroke-width="1.8" stroke-dasharray="{dash}"/>'
            )
            legend_items.append((color, label))

    # Axes border (L-shape)
    parts.append(
        f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" stroke="#94a3b8" stroke-width="1.2"/>'
    )
    parts.append(
        f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" stroke="#94a3b8" stroke-width="1.2"/>'
    )

    # X ticks
    n_xticks = 6
    for i in range(n_xticks + 1):
        val_x = x_upper * (i / n_xticks)
        xx = x_px(val_x)
        parts.append(
            f'<line x1="{xx:.1f}" y1="{mt + ph}" x2="{xx:.1f}" y2="{mt + ph + 5}" '
            f'stroke="#94a3b8" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{xx:.1f}" y="{mt + ph + 20}" text-anchor="middle" '
            f'font-size="11" fill="#64748b">{val_x:.3f}</text>'
        )

    # Axis titles
    parts.append(
        f'<text x="{ml + pw / 2:.1f}" y="{h - 10}" text-anchor="middle" '
        f'font-size="12" font-weight="600" fill="#334155">顶点到 STEP 表面距离偏差 (mm)</text>'
    )
    parts.append(
        f'<text x="18" y="{mt + ph / 2:.1f}" text-anchor="middle" '
        f'font-size="12" font-weight="600" fill="#334155" '
        f'transform="rotate(-90 18 {mt + ph / 2:.1f})">顶点数量</text>'
    )

    # Top-right compact legend
    if legend_items:
        lx = ml + pw - 8
        ly = 18
        for color, label in reversed(legend_items):
            text_w = max(72, len(label) * 7.2 + 20)
            lx -= text_w
            parts.append(
                f'<line x1="{lx:.1f}" y1="{ly - 4}" x2="{lx + 14:.1f}" y2="{ly - 4}" '
                f'stroke="{color}" stroke-width="2.2"/>'
            )
            parts.append(
                f'<text x="{lx + 18:.1f}" y="{ly}" font-size="11" font-weight="600" '
                f'fill="#334155">{html.escape(label)}</text>'
            )
            lx -= 10

    parts.append("</svg>")

    note = f"共统计 {total_n:,} 个原始网格顶点，直方图横轴范围 0 ~ {x_upper:.4f} mm。"
    if clipped_tail and overflow_cnt > 0:
        note += (
            f" 为避免极少数离群点压缩主分布，横轴按 P99 自适应截断；"
            f"另有 {overflow_cnt:,} 个顶点 ({100.0 * overflow_cnt / total_n:.2f}%) 位于 {x_upper:.4f} ~ {max_e:.4f} mm 尾段。"
        )
    return "".join(parts), note


def export_step_compare_html(
    cmp_result: StepComparisonResult,
    orig_mesh: MeshData,
    output_html: str | Path,
) -> Path:
    """Export a self-contained Chinese HTML QC report comparing an original mesh with a STEP model.

    The generated HTML embeds all CSS and SVG graphics directly with zero external
    CDN or network dependencies.

    Args:
        cmp_result: Quantitative comparison result from ``load_step_for_comparison``.
        orig_mesh: Original triangle ``MeshData`` used as the reference surface.
        output_html: Destination HTML file path.

    Returns:
        Resolved ``Path`` of the written HTML file.
    """
    out_path = Path(output_html)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    errs = _clean_errors(cmp_result.mesh_vertex_errors_mm)
    n_errs = len(errs)

    rms_mm = cmp_result.rms_mm
    mean_mm = cmp_result.mean_mm
    p95_mm = cmp_result.p95_mm
    max_mm = cmp_result.max_mm

    if n_errs > 0:
        if rms_mm is None:
            rms_mm = float(np.sqrt(np.mean(errs * errs)))
        if mean_mm is None:
            mean_mm = float(np.mean(errs))
        if p95_mm is None:
            p95_mm = float(np.percentile(errs, 95))
        if max_mm is None:
            max_mm = float(np.max(errs))

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    step_path_obj = Path(cmp_result.step_path)
    step_name = step_path_obj.name or cmp_result.step_path

    # Overall verdict
    topo_ok = cmp_result.is_valid and cmp_result.num_solids > 0
    rms_ok = rms_mm is not None and rms_mm <= 0.05
    p95_ok = p95_mm is not None and p95_mm <= 0.10
    if topo_ok and rms_ok and p95_ok:
        verdict_cls, verdict_txt = "badge-pass", "综合判定：合格 · PASS"
    elif cmp_result.is_valid and (rms_mm is None or rms_mm <= 0.15):
        verdict_cls, verdict_txt = "badge-warn", "综合判定：基本合格 · REVIEW"
    else:
        verdict_cls, verdict_txt = "badge-fail", "综合判定：存在超差或拓扑异常 · FAIL"

    valid_cls = "badge-pass" if cmp_result.is_valid else "badge-fail"
    valid_txt = "BRepCheck 合法 · VALID" if cmp_result.is_valid else "BRepCheck 异常 · INVALID"

    solid_cls = "badge-pass" if cmp_result.num_solids > 0 else "badge-warn"
    solid_txt = f"实体数 {cmp_result.num_solids} (闭合实体)" if cmp_result.num_solids > 0 else "无闭合实体 (开放壳体)"

    watertight_txt = "是 (闭合水密)" if orig_mesh.is_watertight else "否 (存在边界/孔洞)"

    # KPI cards
    vol_err_pct = cmp_result.volume_err_pct
    kpi_specs = [
        ("RMS 均方根偏差", _fmt_mm(rms_mm), *_metric_grade(rms_mm, 0.02, 0.05), "目标 ≤ 0.0500 mm"),
        ("Mean 平均偏差", _fmt_mm(mean_mm), *_metric_grade(mean_mm, 0.015, 0.04), "反映整体贴合度"),
        ("P95 95%分位偏差", _fmt_mm(p95_mm), *_metric_grade(p95_mm, 0.03, 0.10), "95% 顶点误差上限"),
        ("Max 最大偏差", _fmt_mm(max_mm), *_metric_grade(max_mm, 0.08, 0.25), "局部峰值偏差"),
        (
            "体积相对误差",
            f"{vol_err_pct:.3f} %" if (vol_err_pct is not None and np.isfinite(vol_err_pct)) else "—",
            *_metric_grade(vol_err_pct, 0.5, 2.0),
            "STEP vs 原始网格体积",
        ),
    ]
    kpi_cards_html = "".join(
        f'<div class="kpi-card {tone}">'
        f'<div class="kpi-head"><span class="kpi-label">{html.escape(title)}</span>'
        f'<span class="kpi-tag {tone}">{html.escape(grade)}</span></div>'
        f'<div class="kpi-val">{html.escape(val_str)}</div>'
        f'<div class="kpi-sub">{html.escape(sub)}</div>'
        f"</div>"
        for title, val_str, tone, grade, sub in kpi_specs
    )

    # Embedded SVG histogram
    hist_svg, hist_note = _build_histogram_svg(errs, mean_mm, p95_mm)

    # Quantile table
    quantile_rows_html: list[str] = []
    if n_errs > 0:
        q_defs = [
            ("Min (0%)", float(np.min(errs)), "最小顶点偏差"),
            ("P25 (25%)", float(np.percentile(errs, 25)), "下四分位数"),
            ("P50 (中位数)", float(np.percentile(errs, 50)), "半数顶点偏差上限"),
            ("Mean (均值)", float(np.mean(errs)), "算术平均偏差"),
            ("RMS (均方根)", float(np.sqrt(np.mean(errs * errs))), "平方平均根误差"),
            ("P75 (75%)", float(np.percentile(errs, 75)), "上四分位数"),
            ("P90 (90%)", float(np.percentile(errs, 90)), "90% 顶点偏差上限"),
            ("P95 (95%)", float(np.percentile(errs, 95)), "工程验收核心分位"),
            ("P99 (99%)", float(np.percentile(errs, 99)), "近尾部极端分位"),
            ("Max (100%)", float(np.max(errs)), "最大单点偏差"),
        ]
        for q_name, q_val, q_desc in q_defs:
            tone, status = _metric_grade(q_val, 0.02, 0.05)
            quantile_rows_html.append(
                "<tr>"
                f'<td class="mono">{html.escape(q_name)}</td>'
                f'<td class="num {tone}-text">{q_val:.5f}</td>'
                f'<td><span class="mini-tag {tone}">{html.escape(status)}</span></td>'
                f'<td class="muted">{html.escape(q_desc)}</td>'
                "</tr>"
            )
    else:
        quantile_rows_html.append('<tr><td colspan="4" class="muted">暂无顶点偏差数据</td></tr>')

    # Out-of-tolerance threshold table
    tol_rows_html: list[str] = []
    if n_errs > 0:
        tol_specs = [
            ("≤ 0.01 mm (高精度)", errs <= 0.01, "bar-pass"),
            ("≤ 0.02 mm (严控公差)", errs <= 0.02, "bar-pass"),
            ("≤ 0.05 mm (目标公差)", errs <= 0.05, "bar-pass"),
            ("≤ 0.10 mm (常规公差)", errs <= 0.10, "bar-info"),
            ("> 0.05 mm (超目标公差)", errs > 0.05, "bar-warn"),
            ("> 0.10 mm (明显超差)", errs > 0.10, "bar-warn"),
            ("> 0.25 mm (较大超差)", errs > 0.25, "bar-fail"),
            ("> 0.50 mm (严重超差)", errs > 0.50, "bar-fail"),
        ]
        for label, mask, bar_cls in tol_specs:
            cnt = int(np.sum(mask))
            pct = 100.0 * cnt / n_errs
            bar_w = min(100.0, max(0.0, pct))
            tol_rows_html.append(
                "<tr>"
                f"<td>{html.escape(label)}</td>"
                f'<td class="num">{cnt:,}</td>'
                f'<td class="num">{pct:.2f}%</td>'
                f'<td><div class="bar-track"><div class="bar-fill {bar_cls}" '
                f'style="width:{bar_w:.2f}%;"></div></div></td>'
                "</tr>"
            )
    else:
        tol_rows_html.append('<tr><td colspan="4" class="muted">暂无超差统计数据</td></tr>')

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Mesh2STEP STEP 对比质检报告 — {html.escape(step_name)}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px 20px 48px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      background: #f1f5f9;
      color: #0f172a;
      line-height: 1.55;
    }}
    .container {{ max-width: 1120px; margin: 0 auto; }}
    .header {{
      background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 58%, #1d4ed8 100%);
      color: #ffffff;
      border-radius: 16px;
      padding: 24px 28px;
      margin-bottom: 20px;
      box-shadow: 0 10px 28px rgba(15, 23, 42, 0.14);
    }}
    .header h1 {{ margin: 0 0 6px; font-size: 22px; font-weight: 700; letter-spacing: 0.2px; }}
    .header-sub {{ font-size: 13px; color: #cbd5e1; margin: 0; }}
    .badges {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }}
    .badge {{
      display: inline-flex; align-items: center;
      padding: 6px 14px; border-radius: 999px;
      font-size: 12.5px; font-weight: 600;
    }}
    .badge-pass {{ background: #dcfce7; color: #166534; }}
    .badge-warn {{ background: #fef3c7; color: #92400e; }}
    .badge-fail {{ background: #fee2e2; color: #991b1b; }}
    .badge-info {{ background: #e0f2fe; color: #075985; }}

    .card {{
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 14px;
      padding: 20px 24px;
      margin-bottom: 20px;
      box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
    }}
    .card h2 {{
      margin: 0 0 14px; font-size: 16px; font-weight: 700; color: #0f172a;
      border-left: 4px solid #2563eb; padding-left: 10px;
    }}

    .info-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
      gap: 12px;
    }}
    .info-item {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      padding: 12px 14px;
    }}
    .info-label {{ font-size: 12px; color: #64748b; margin-bottom: 4px; }}
    .info-value {{ font-size: 14px; font-weight: 600; color: #0f172a; word-break: break-all; }}

    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 14px;
    }}
    .kpi-card {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-top: 4px solid #94a3b8;
      border-radius: 12px;
      padding: 14px 16px;
    }}
    .kpi-card.tone-pass {{ border-top-color: #10b981; }}
    .kpi-card.tone-warn {{ border-top-color: #f59e0b; }}
    .kpi-card.tone-fail {{ border-top-color: #ef4444; }}
    .kpi-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
    .kpi-label {{ font-size: 12.5px; color: #475569; font-weight: 600; }}
    .kpi-tag, .mini-tag {{
      display: inline-block; padding: 2px 8px; border-radius: 999px;
      font-size: 11px; font-weight: 600; white-space: nowrap;
    }}
    .tone-pass {{ background: #dcfce7; color: #166534; }}
    .tone-warn {{ background: #fef3c7; color: #92400e; }}
    .tone-fail {{ background: #fee2e2; color: #991b1b; }}
    .tone-muted {{ background: #e2e8f0; color: #475569; }}
    .kpi-card.tone-pass, .kpi-card.tone-warn, .kpi-card.tone-fail, .kpi-card.tone-muted {{
      background: #f8fafc; color: #0f172a;
    }}
    .kpi-val {{
      font-size: 22px; font-weight: 700; color: #0f172a;
      margin: 8px 0 4px; font-variant-numeric: tabular-nums;
    }}
    .kpi-sub {{ font-size: 11.5px; color: #64748b; }}

    .svg-box {{
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      overflow: hidden;
      background: #ffffff;
    }}
    .chart-note {{ margin: 10px 0 0; font-size: 12.5px; color: #475569; }}

    .two-col {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
      gap: 20px;
    }}
    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th {{
      background: #f1f5f9; color: #334155; font-weight: 600;
      text-align: left; padding: 9px 12px; border-bottom: 2px solid #cbd5e1;
      white-space: nowrap;
    }}
    td {{ padding: 8px 12px; border-bottom: 1px solid #e2e8f0; vertical-align: middle; }}
    tr:hover td {{ background: #f8fafc; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 600; }}
    .muted {{ color: #64748b; font-size: 12.5px; }}
    .tone-pass-text {{ color: #059669; font-weight: 600; }}
    .tone-warn-text {{ color: #d97706; font-weight: 600; }}
    .tone-fail-text {{ color: #dc2626; font-weight: 600; }}
    .tone-muted-text {{ color: #64748b; }}

    .bar-track {{
      width: 100%; min-width: 96px; height: 9px;
      background: #e2e8f0; border-radius: 999px; overflow: hidden;
    }}
    .bar-fill {{ height: 100%; border-radius: 999px; }}
    .bar-pass {{ background: #10b981; }}
    .bar-info {{ background: #3b82f6; }}
    .bar-warn {{ background: #f59e0b; }}
    .bar-fail {{ background: #ef4444; }}

    .footer {{ text-align: center; font-size: 12px; color: #94a3b8; margin-top: 12px; }}
    @media print {{
      body {{ background: #ffffff; padding: 0; }}
      .card, .header {{ box-shadow: none; break-inside: avoid; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header class="header">
      <h1>Mesh2STEP STEP 对比质检报告</h1>
      <p class="header-sub">原始三角网格 vs STEP B-Rep 实体几何偏差与拓扑合规性分析 · 生成时间：{now_str}</p>
      <div class="badges">
        <span class="badge {verdict_cls}">{verdict_txt}</span>
        <span class="badge {valid_cls}">{valid_txt}</span>
        <span class="badge {solid_cls}">{solid_txt}</span>
        <span class="badge badge-info">对比顶点数：{n_errs:,}</span>
      </div>
    </header>

    <section class="card">
      <h2>文件信息与拓扑状态</h2>
      <div class="info-grid">
        <div class="info-item">
          <div class="info-label">STEP 文件名</div>
          <div class="info-value">{html.escape(step_name)}</div>
        </div>
        <div class="info-item">
          <div class="info-label">STEP 文件路径</div>
          <div class="info-value">{html.escape(str(step_path_obj))}</div>
        </div>
        <div class="info-item">
          <div class="info-label">STEP 拓扑统计 (Solid / Shell / Face)</div>
          <div class="info-value">{cmp_result.num_solids} 实体 / {cmp_result.num_shells} 壳体 / {cmp_result.num_faces} 面</div>
        </div>
        <div class="info-item">
          <div class="info-label">BRepCheck 合法性</div>
          <div class="info-value">{"合法 (Valid)" if cmp_result.is_valid else "异常 (Invalid)"}</div>
        </div>
        <div class="info-item">
          <div class="info-label">原始网格规模</div>
          <div class="info-value">{len(orig_mesh.vertices):,} 顶点 / {len(orig_mesh.faces):,} 三角面</div>
        </div>
        <div class="info-item">
          <div class="info-label">原始网格水密性 / 包围盒对角线</div>
          <div class="info-value">{watertight_txt} · {orig_mesh.bbox_diag:.2f} mm</div>
        </div>
        <div class="info-item">
          <div class="info-label">STEP 离散网格规模</div>
          <div class="info-value">{len(cmp_result.vertices):,} 顶点 / {len(cmp_result.faces):,} 三角面</div>
        </div>
        <div class="info-item">
          <div class="info-label">体积对比 (STEP vs 原始网格)</div>
          <div class="info-value">{_fmt_num(cmp_result.step_volume_mm3, 2, " mm³")} / {_fmt_num(cmp_result.mesh_volume_mm3, 2, " mm³")}</div>
        </div>
      </div>
    </section>

    <section class="card">
      <h2>核心精度指标</h2>
      <div class="kpi-grid">
        {kpi_cards_html}
      </div>
    </section>

    <section class="card">
      <h2>顶点偏差分布直方图 (内嵌 SVG)</h2>
      <div class="svg-box">
        {hist_svg}
      </div>
      <p class="chart-note">{html.escape(hist_note)}</p>
    </section>

    <div class="two-col">
      <section class="card">
        <h2>偏差分位统计表</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>统计分位</th>
                <th class="num">偏差值 (mm)</th>
                <th>评级</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {"".join(quantile_rows_html)}
            </tbody>
          </table>
        </div>
      </section>

      <section class="card">
        <h2>超差与公差达标统计表</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>公差区间</th>
                <th class="num">顶点数</th>
                <th class="num">占比</th>
                <th>分布占比条</th>
              </tr>
            </thead>
            <tbody>
              {"".join(tol_rows_html)}
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <footer class="footer">
      Generated by Mesh2STEP v3.0 STEP Compare Report · Self-contained Offline HTML (No External Assets)
    </footer>
  </div>
</body>
</html>
"""
    out_path.write_text(html_doc, encoding="utf-8")
    return out_path


__all__ = ["export_step_compare_html"]
