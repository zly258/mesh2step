# Changelog

## Unreleased

- Reconstruct dense closed freeform bodies from measured source height charts, exact source topology and supported ruled trims; preserve multiply connected source loops. Select bounded dense candidates only after independent native STEP readback passes strict A/B gates. Use per-face sequential tessellation for costly native spline trim networks to avoid parallel audit memory spikes. A real 277,742-triangle HVAC duct body now reaches grade B with 15 native CAD faces, one valid closed solid and 0.00959 mm maximum sampled deviation. The full assembly remains unaccepted.

- Recover exact incomplete coaxial and source-supported crossed-bore partitions, including foreign sliver triangles without deletion; reconstruct dense whole-source axial linear profiles with measured planar caps and all triangle interior witnesses. Recover polygon-rim tangent cylinders from precise neighboring planes. Extend precision meridian sewing to independently matched negative cavity shells only, retaining all native faces. Real pneumatic FBX and water tank now reach grade A; MGN15 slide reaches grade B with its source cavity intact.

- Recover dense tangent interfaces from independently measured complete circular boundaries and repeated meridian rings; preserve precise source partitions during regularization. Split a bounded cylinder–torus–cylinder bend only at complete measured tangent rings. Recover partial coaxial cylindrical/conical regions under exact source geometry and complete coverage gates. Real dense PVC elbow and stamped DN15 flange move from reference-budget failure to grade A; a real piston rod moves from exact faceted C reference to A.

- Rebuild complete measured annular meridian profiles as source-verified native revolutions, including dense 407,440-triangle bellows (35 faces, closed A). Recover measured circular intersections in medium-density meshes (real PVC tee C to A). Preserve uniquely matched unmeshed native analytic trims after precision sewing, without deleting conflicting faces or falsely promoting open references.

- Preserve strictly positive source sliver triangles when deleting them would open an originally closed component; retain normal cleanup for open inputs and true degenerates. Real CAD-derived NIST two-object screwdriver FBX improves from C to A without filling holes or changing source placement.
- Recover complete fragmented blind-hole source side bands using exact loop membership and source-supported periodic B-splines; reuse an adjacent verified planar wire only when its complete original source loop uniquely matches. Split large genuinely planar strips hidden by dense cylindrical blends, and preserve independently verified native trims as open C references when closure fails.

- Preserve explicit FBX object hierarchy, transforms, units and real rigid instances. For a positively oriented, independently closed STL multi-component source, reconstruct its original components separately and verify each native STEP occurrence, placement and volume.
- Strengthen source-supported coaxial segmentation: precise cylindrical anchors recover ill-conditioned small fragments; independent measured meridian profiles recover cone/torus interfaces, including conical side holes and ordered periodic trims. Preserve every source triangle and avoid invented closures.
- Add bounded measured radial and local NURBS alternatives before exact source facets, planar material-domain checks that preserve holes and source triangle multiplicity, and a bounded topology retry for small watertight open references. Strict A/B acceptance still depends on final native STEP readback; C references and F failures remain distinct.
- Real-source validation: NIST scanner lens housing derived STL (79,434 triangles) now reconstructs into 38 native faces, 1 closed solid, 0 free edges, grade B, max sampled deviation 0.00739 mm. NIST complete scanner STL assembly (116,742 triangles) now has 98 native faces, five independently verified closed solids and zero free edges, grade B, max 0.01026 mm. See [real conversion validation](docs/VALIDATION_REPORT.md) for measured results, sources and actual comparison images.

## [4.1.0] - 2026-12-25

### Added
- **解析面闭式 NumPy 向量化距离评估引擎 (`mesh2step/geometry/analytic_distance.py`)**：新增 `evaluate_analytic_brep_distances`，覆盖 `Plane` / `Cylinder` / `Cone` / `Sphere` / `Torus` 五类解析面，结合 3D AABB 下界剪枝、规则 UV 矩形快路径、缓存 `BRepTopAdaptor_TopolTool` 裁剪判定、按面缓存 `BRepExtrema_DistShapeShape` 边界回退与顶层 `TopoDS_Solid` 内部语义一致校验；与精确 `BRepExtrema_DistShapeShape` 逐点偏差 `<= 1e-5 mm`。
- **偏差评估回归测试 (`tests/test_v410_deviation_eval.py`)**：新增 11 项回归测试，覆盖五类解析面（含孔洞裁剪、棱边/顶点外点、实体内点、轴线/球心退化点）与 `BRepExtrema` 逐点等价性、B-Spline/有机曲面两阶段混合评估的严格确定性（无墙钟截断、跨次调用逐点完全一致）与零低报性（`hybrid >= exact - 1e-4`），以及非解析/超限/空输入回退路径。

### Changed & Improved
- **纯解析多面体评估提速 (`analytic_faces.py`)**：`evaluate_brep_deviation` 对纯解析模型（`8 <= n_faces <= 18` 或 `strict=True`）优先走闭式向量化距离引擎，异常自动回退既有路径。Linux 48 模型基准中 `36_high_genus_block` 整件耗时由 `0.836s` 降至 `0.378s`（`-54.8%`），`05_chamfered_filleted_box` 由 `0.581s` 降至 `0.455s`（`-21.7%`），`27_flange_bolt_circle` 由 `0.244s` 降至 `0.159s`（`-34.8%`），`32_three_intersecting_cyls` 由 `0.445s` 降至 `0.396s`（`-11.0%`）。
- **自由曲面/高面数严格确定性两阶段混合偏差评估 (`multi_body.py`, `analytic_faces.py`, `brep_builder.py`)**：`fast_brep_deviation_kdtree` 新增向后兼容的 `refine_tail` / `refine_top_k` 参数（保持 `(rms, max, dists)` 签名不变，无任何墙钟时间截断）；阶段 1 保留现有 KDTree 与大平面回退；阶段 2a 对所有曲面采样点执行局部 UV Newton 投影（`Extrema_GenLocateExtPS` + `BRepTopAdaptor_TopolTool` 裁剪校验 + 邻面拼接补检），以三角化顶点距离保底确保每点 `dists[i] >= d_exact[i]`（杜绝凹面弦切导致的低报）；阶段 2b 对 Top-K 与 P99/P95 代表点执行确定性 `BRepExtrema_DistShapeShape.LoadS2(shape)` 复核消除离散弦高虚报。48 模型重复运行指标 0 差异，`46_wavy_ripple_pad` 由 `0.02003 / 0.08014 mm` 收敛至 `0.00342 / 0.02224 mm`，`15_organic_noise_sphere` 由 `0.09670 / 0.32685 mm` 收敛至 `0.04223 / 0.24417 mm`（无低报），总耗时由 `11.793s` 降至 `10.770s`（`-8.7%`），`48/48` 成功、`48/48` Solid、零回归。

## [4.0.0] - 2026-12-22

### Added
- 右侧「模型单位」：自动（FBX 文件头）、毫米、厘米、米。显式选项覆盖文件头，避免单位标错时把管子压成线。命令行对应 `--length-unit`。
- 一键重建状态栏显示已用时间和预计剩余时间。

### Changed
- 桌面端使用 Qt Fusion，不附加自定义样式表。
- 关于对话框去掉「相关项目」，加大行距，图标改为 512 像素并减少留白。
- 大型装配转换：307 体设备由约 8.5 秒降到约 2.2 秒。直管、弯头和有机曲面的偏差评估更真实。

### Fixed & Improved
- Windows 安装包不再打入 conda 的整套 Intel MKL。NumPy/SciPy 继续使用自带 OpenBLAS。`package.ps1` 若发现 `mkl_*.dll`，或 7z 超过 140 MB，会直接失败。
- Round-3 accuracy/speed: torus parameter frame rotated to the trim start so the periodic seam no longer produces a Windows-only 2.59 mm outlier on `07_elbow_90deg` (max 2.594 → 0.041 mm, RMS 0.186 → 0.022). Organic shared seams use tangential Laplacian smoothing (15/48 RMS about −25%). Twisted-bar loft sections are phase-aligned (RMS 0.094 → 0.068, max 0.254 → 0.204). Segmentation and helical spine extraction were vectorized. New `scripts/benchmark_large_mesh_stress.py`: local 100k faces 0.60 s, 300k faces 1.87 s, both valid solids.
- `multi_body.py`: Added exact fallback check against huge planar-like triangles (`> max(40*lin_defl, 0.10*bbox_diag)`) inside `fast_brep_deviation_kdtree` for points exceeding `linear_deflection`, preventing dense curved-edge samples from starving large planar faces out of `cKDTree` top-`k`. Fixed `46_wavy_ripple_pad` reported error from `brep_rms=0.09969 mm / max=1.51087 mm` to `0.02003 mm / 0.08014 mm` (-80% RMS / -95% max), matching exact `BRepExtrema_DistShapeShape`. Also switched `_extract_brep_triangulation` to bound `Coord()` calls.
- `segmentation.py`: Vectorized Pass 1 seed-component pre-filtering (`np.logical_or.at`) and direct NumPy slice label assignment (`fl_arr_p1[cf] = current_label`) to cut Python `.tolist()` overhead on dense meshes.
- `feature_surfaces.py`: Vectorized duplicate-point filtering in `_try_build_multi_section_loft_faces::_make_closed_wire`.
- `feature_recognizer.py`: Added coaxial dual-radius inner hole recognition as `"counterbore"` (e.g. `22_counterbore_plate`) while preserving all existing feature types (`coaxial_group`, `bolt_circle`, `linear_hole_array`).
- `tests/test_v311_features.py`: Added regression tests for `counterbore` recognition and `fast_brep_deviation_kdtree` large planar face accuracy.

## [3.11.0] - 2026-12-21

### Added
- **偏差评估热点重采样与稳健指标**：新增 `geometry/eval_sampling.py` 两阶段采样器（分层均匀覆盖 + 拟合残差 Top-K 热点注入），修复旧版等距抽样漏检局部尖刺的问题；`ReconstructionReport` 新增 `brep_p95_mm` / `brep_p99_mm` / `eval_mode`；`evaluate_brep_deviation` 支持 `strict` 全量模式。
- **规则特征识别与 features.json sidecar**：新增 `reconstructors/feature_recognizer.py`，自动识别同轴阶梯组、圆周螺栓圆（PCD）与线性/网格孔阵；转换成功后输出 `<name>.features.json`，JSON 报告新增 `recognized_features_summary`。基准验收：22/23/26/27 四类典型件识别成功，01/17 零误报。
- **CLI `--config`（JSON/TOML）与 `watch` 子命令**：`convert`/`batch`/`watch` 支持配置文件覆盖（CLI 参数优先，未知字段快速失败）；`watch` 提供文件夹无人值守自动转换（轮询 + `--skip-existing` + 断点续转）。
- **桌面端参数预设菜单**：工具栏新增「预设」下拉（应用内置预设含此前隐藏的 `noisy_scan`、保存当前参数为用户预设、导入预设 JSON）；`presets.py` 新增 `get_user_presets_dir` / `list_user_presets` / `save_user_preset`。
- **基准回归门禁脚本**：新增 `scripts/ci_benchmark_gate.py`（success/solid/rms/耗时阈值校验，`--check-max` 严格模式；GitHub Actions 矩阵因 cadquery-ocp PyPI 版本号不符与 7.7.2 兼容差异暂缓，门禁以本地/云端手动执行为准）。

### Fixed
- **基准门禁抖动加固**：`ci_benchmark_gate.py` 对 <100ms 的微小模型增加 0.10s 绝对耗时容差，避免 Windows 调度抖动误报回归（相对阈值 25% 仍保留）。
- **元数据漂移修复**：`pyproject.toml` description 更新为全格式/全 schema 描述；`vtk>=9.2` 从核心依赖移至 `[ui]` extra；`requirements.txt` 版本注释更新并拆分核心/UI/QA 分组；`packaging/build_nuitka.bat` 修正指向不存在 `mesh2step/ui/assets` 的失效数据路径。
- **崩溃日志脱敏与轮转**：`mesh2step_crash.log` 写入前对用户主目录/用户名路径脱敏（`MESH2STEP_LOG_FULL_PATHS=1` 可临时关闭），并新增 2 MB 自动轮转（保留 1 个 `.1` 备份）。

### Changed
- **基准基线刷新**：`docs/benchmarks_extended.csv` 按热点采样口径重新生成（48/48 成功、48/48 Solid、平均解析面覆盖率 92.0% 不变；`brep_max_mm` 数值因漏检修复普遍更真实）；`docs/MODEL_TESTING.md` 新增第 8 章口径说明。

## [3.10.0] - 2026-12-21

### Added
- **算法原理文档扩展 (`docs/ALGORITHMS.md` 第 16 章)**：新增 v3.10 性能与并行架构原理，覆盖 PEP 562 惰性导入、纯 NumPy Binary/ASCII STL 解析与半边拓扑/有向体积校验、球/圆柱/圆锥/圆环解析雅可比推导、稠密网格稀疏连通分量分割、平面边界线批量化构造、`LoadS2` 偏差评估复用，以及常驻隔离批处理进程池的线程安全模型。
- **模型测试文档 (`docs/MODEL_TESTING.md`)**：系统说明 48 个离线确定性模型的覆盖矩阵、成功/实体/解析率/BRep 偏差/耗时/冷启动/批处理等指标定义、复现命令、回归测试分层与验收门禁。
- **README 文档导航**：补充算法原理、模型测试与 48 模型基准报告入口。

### Performance (P0 Cold Start, Batch Throughput & Algorithm Hotspots) (P0 Cold Start, Batch Throughput & Algorithm Hotspots)
- **Lazy Package & Pipeline Imports**: Converted `mesh2step.export`, `mesh2step.io`, `mesh2step.geometry`, and `mesh2step.reconstructors` `__init__.py` modules to PEP 562 `__getattr__` lazy exports, deferred heavy imports inside `mesh2step.pipeline.convert_mesh_to_step`, `mesh2step.io.mesh_loader`, and `mesh2step.geometry.fitting` (`scipy.optimize`), and synchronized `packaging/mesh2step.spec` `hiddenimports` for frozen PyInstaller builds.
- **Pure-NumPy Binary & ASCII STL Fast Path**: Added a lightweight pure-NumPy STL reader in `mesh2step.io.mesh_loader` preserving first-occurrence vertex welding, degenerate-face removal, manifold/winding validation, and outward normal orientation parity with `trimesh`, with automatic fallback to `trimesh` for non-STL formats, open meshes requiring hole filling, non-manifold/inconsistent-winding meshes, or denoising mode.
- **Persistent Crash-Isolated Batch Worker Pool**: Refactored `mesh2step.cli._cmd_batch` and added `BatchWorkerPool` / `--batch-worker` JSONL protocol in `mesh2step.safe_worker` so each isolated worker OS process imports OCCT/pipeline dependencies once and processes multiple files sequentially (preserving single-threaded OCCT process isolation, `--workers 1..4`, `--skip-existing`, `batch_report.json` schema, 3-tier crash fallback, timeout termination, and automatic worker respawn).
- **Algorithm Hotspot Optimizations**:
  - `mesh2step/geometry/fitting.py`: Added exact analytic Jacobians for sphere, cylinder, cone, and torus `scipy.optimize.least_squares` refinement.
  - `mesh2step/geometry/segmentation.py`: Vectorized locally-planar face precomputation, added `scipy.sparse.csgraph.connected_components` fast paths for dense meshes (>=500 faces), and added a zero-pinch fast path in `extract_boundary_loops`.
  - `mesh2step/reconstructors/analytic_faces.py`: Vectorized corner turning-angle detection and batched pure-polygon / polyline wire construction via `BRepBuilderAPI_MakePolygon` in `_build_plane_wire`; reused `BRepExtrema_DistShapeShape.LoadS2(shape)` across sample points for multi-face solids (>=8 faces) in `evaluate_brep_deviation`.
- **Regression Tests**: Added `tests/test_v310_performance.py` covering lazy import isolation, binary/ASCII STL fast path parity & fallback, persistent batch worker crash/timeout recovery, and fitting/segmentation equivalence.

## [3.9.0] - 2026-12-20

### Added
- **48-Model Offline Benchmark Suite (`scripts/run_extended_benchmark.py`, `docs/benchmarks.md`, `docs/benchmarks_extended.csv`)**：在原 15 模型基线上扩充至 48 个确定性离线模型，覆盖解析基元、机械 CAD 特征、多体装配、内腔/高亏格/缺面/非流形/退化网格、56.4k 高密度网格、非 ASCII 路径、3MF inch / OBJ 单位与自由曲面；支持 `--models` 子集、`--timeout`、`--reuse-cache`、峰值 RSS 与 CSV/Markdown/JSON 汇总。基准总耗时 **21.007s → 11.794s（1.78x）**，有效实体 **45/48 → 48/48**，平均解析面覆盖率 **91.5% → 92.0%**。
- **算法技术文档 (`docs/ALGORITHMS.md`)**：系统梳理全管线数学原理、数据结构、降级回退与崩溃隔离机制（521 行，含流程图与符号索引）。
- **回归测试 (`tests/test_large_scale_benchmark_fixes.py`)**：新增 8 项覆盖高密度网格分割、尖刺鲁棒拟合、扭曲杆放样、波浪板高度场 B-Spline 与严格 `BRepCheck_Analyzer` 有效性的测试。

### Performance
- **偏差评估与大规模网格加速 (`analytic_faces.py` / `brep_builder.py` / `multi_body.py` / `segmentation.py`)**：任意非解析面即切换 `fast_brep_deviation_kdtree`（消除螺旋管 94.4% 的 BRepExtrema 耗时，**4.557s → 0.323s，14.1x**）；按相邻区域元组分组实现 NumPy 向量化 `_refine_boundary_vertices`；`MeshData` 缓存 `_build_face_graph`；大网格 KDTree 评估按 ≤2000 顶点采样并自适应平面重心采样。
- **高密度网格快路径**：`42_dense_mesh_60k`（56,400 三角面）**3.303s / 833 面 / 非实体 → 0.665s / 10 面 / 实体（5.0x 提速）**。

### Fixed
- **分割与拟合鲁棒性 (`segmentation.py` / `fitting.py` / `analytic_faces.py`)**：Pass-1 细分曲面条带放行（≤32 面且面积 <3%）与 Pass-3 孤立单三角尖刺吸收；平面/圆柱抗离群点稳健拟合、中位数端面高度与 2D 鲁棒圆拟合，`41_noisy_spiked_cylinder` 达 3 面 100% 解析实体（RMS 2.776 → 0.177 mm）。
- **多截面放样修复 (`feature_surfaces.py`)**：修复 `as_face` 缺失导入与 OCP `IsNull()` 异常，改用向量化平面-三角形精确切片，`47_twisted_bar` 升级为 3 面实体（RMS 0.993 → 0.094 mm）。
- **自由曲面高度场 B-Spline (`freeform.py`)**：新增 PCA-UV 薄板样条 RBF 高度场拟合，并使用精确 2D p-curve 边界与 `BRepLib.BuildCurves3d_s` 构造裁剪边，通过 OCCT 7.x / 8.0 严格 `BRepCheck_Analyzer`；`46_wavy_ripple_pad` RMS 0.435 → **0.095 mm（4.6x）**。
- **AP242 导出 schema 生效**：在设置 `write.step.schema` 前调用 `STEPControl_Controller.Init_s()`，修复 schema 静默回退 AP214 的问题 (`step_exporter.py` / `xde_step_writer.py`)。
- **基准脚本 Windows 非 ASCII 路径生成**：改用 trimesh 导出 STL，规避 OCCT `StlAPI_Writer` 在 Windows 无法打开非 ASCII 路径的问题。

### Changed
- **纯 OCP 单绑定**：移除 `pythonocc-core` 双绑定分支（23 个文件，净删约 450 行），`cadquery-ocp` 提升为硬依赖；`occ_compat.py` 重写为纯 OCP。
- **文档/依赖清理**：`CONTRIBUTING.md` 移除失效的 `[ocp]` extra；新增 48 模型基准文档与 `docs/benchmarks_extended.csv`。

## [3.8.0] - 2026-12-18

### Fixed
- **P0 Sewing hang guard**: Clamped OCCT `BRepBuilderAPI_Sewing` tolerance proportionally to part scale (`bbox_diag` / min extent) and added a bounded `TopoDS_Compound` fast path for dense/small-scale face sets (`len(faces) > 800`, or `bbox_diag < 2.0 and len(faces) > 400`). Resolves infinite hangs on meter-scaled models (`octagonal_pocket.stl`: >7 min -> 2.20s, `ADIS16480.STL`: >45s -> 1.54s).
- **P0 Large-mesh faceted fast path**: Optimized `_simplify_region_tris_vertex_cluster` with 1D packed grid keys, fast squared-norm area calculation, and bounded deterministic stride fallback when clustering collapses area; vectorized degenerate-triangle pre-filtering in `_build_faceted_brep_faces` and skipped per-triangle `BRepCheck_Analyzer` when >32 triangles; prevented large-assembly retry from overriding `max_tris` back to raw region size. Resolves timeout on `counter.unitsmm.STL` (83,750 tris: >60s -> 35.83s).
- **P1 Unicode path robustness**: Added `get_ascii_temp_dir`, `ascii_temp_read_path`, and `ascii_temp_write_path` in `mesh2step/core/occ_compat.py` and routed `STEPControl_Reader` / `STEPControl_Writer` / `StlAPI_Writer` calls in `step_loader.py`, `benchmark.py`, `scripts/verify_all.py`, and `tests/test_v7_full_suite.py` through pure-ASCII temp files to avoid narrow-char path corruption on Chinese Windows.

### Added
- `tests/test_v38_upgrades.py` covering Unicode OCCT path roundtrips, bounded triangle simplification, vectorized faceted B-Rep fallback, and small-scale sewing guard.

### Changed
- **Release 附件规范收敛（发布流程）**：每个 GitHub Release **只保留一个附件 —— 打包 EXE 的 `.7z`**（`Mesh2STEP_v<version>_win64.7z`）；`changes.zip` / `source.zip` / `SHA256SUMS.txt` 等冗余附件一律删除，SHA256 改为写入 Release 说明文本。新增 `release.ps1`（上传 → 清理多余附件 → 复核附件数为 1）与 `docs/RELEASE_PROCESS.md`（规范正文 + 历史 Release 整改台账 + 发布自检清单）；历史版本 `v3.6.0` / `v3.7.0` / `v3.8.0` 已按规范统一为「仅 7z」附件。
- **打包脚本健壮性 (`package.ps1`)**：保留调用方 `PYTHONPATH`、并在 PyInstaller 分析前预检 `setuptools` 发行元数据（缺失时自动回退到本地 `.tmp\pylibs`，否则给出可执行修复指引），避免精简 conda 环境因 `hook-setuptools.py` 崩溃导致打包中断。

## [3.7.0] - 2026-12-16
### P0 崩溃缺陷修复、有机面 8x 提速、多体实例化与格式扩展
- **修复 6 处运行时缺陷**：
  - `mesh2step/ui/main_window.py`：补齐缺失的 `Signal` 导入（修复桌面端 import 期 `NameError`）；解耦旧 `viewport_3d.py` 依赖，拆分公共色板至 `ui/viewport_common.py`。
  - `mesh2step/io/mesh_loader.py`：补齐 `importlib.util` 导入（修复 `.fbx` 加载崩溃）与 `SUPPORTED_MESH_EXTS` 引用错误。
  - `mesh2step/io/denoising.py`：补齐顶层 `collections.defaultdict` 导入（修复 `remove_outlier_spikes` 噪点清理崩溃）。
  - `mesh2step/session.py`：修正 `compute_error_heatmap` 对 `fast_brep_deviation_kdtree` 的旧导入路径。
  - `mesh2step/export/qa_report.py`：恢复 `matplotlib` 延迟导入并新增零外部依赖标准库 PNG 图表兜底，精简打包版亦可正常导出含图表的 HTML 质检报告。
- **有机曲面评估提速 ~8x 与局部二次 MLS 升级 (`analytic_faces.py` / `organic_surface.py`)**：
  - `evaluate_brep_deviation` 对含 B-Spline 或 >18 面的模型自动切换向量化 KDTree 偏差计算，闭合有机模型端到端耗时由 **4.36s 降至 ~0.53s（提速 8.2x）**。
  - `_fit_mls_height_grid` 对片区内部查询升级为带 Tikhonov 正则化的 2 阶局部二次 MLS（6 参数），边界外推保留单调一阶线性 MLS。
- **多体装配体原型实例化与单件故障隔离 (`reconstructors/multi_body.py`)**：
  - `split_and_reconstruct_assembly` 接入 `mesh_instancer` 刚体全等去重（相同零件只重建一次，实例通过 `BRepBuilderAPI_Transform` 复用）及单件异常 `safe_mode` 隔离兜底，返回 `unique_prototypes` 与 `reuse_ratio`。
- **生态格式与 STEP 协议扩展 (`mesh_loader.py` / `step_exporter.py` / `xde_step_writer.py` / `cli.py`)**：
  - 新增 **`.glb` / `.gltf`** 直接加载与零依赖原生 **`.3mf`**（ZIP+XML，支持单位自动换算至 mm 与组件变换）加载。
  - 全链路新增可选 **`step_schema`**（`AP214` / `AP203` / `AP242`，CLI 支持 `--step-schema`）。
- **验收套件加固 (`scripts/verify_all.py` & `tests/test_v37_upgrades.py`)**：
  - `verify_all.py` 新增离屏真实 `MainWindow` 实例化、去噪、热力图与 QA 报告端到端冒烟项（15/15），彻底堵死 AST 静态检查盲区。

## [3.6.0] - 2026-12-05
### 算法精度、速度与稳定性全面打磨
- **有机曲面多片 NURBS 升级 (`organic_surface.py` / `freeform.py`)**：消除跨分片 `ShapeFix_Shape` 共享边污染，开放有机壳体由 125 面（`valid=False`）升级为 22 面 100% 纯双三次 B-Spline（`valid=True`，RMS 0.2395 mm）；闭合人物/动物模型提速 ~35–40% 且保持 100% 纯 B-Spline 闭合实体；加固非流形、带孔、高噪点及 `NaN/Inf` 容错。
- **相交三通柱面解析布尔成体 & 2 处底层缺陷修复 (`brep_builder.py` / `analytic_faces.py` / `multi_body.py`)**：修复 `analytic_faces.py` 双环圆柱 `p_bot/p_top` 未定义缺陷与 `multi_body.py` 缺失导入；新增多分支相交柱面解析布尔并集快路径，三通柱面由 218 面开放壳直接升级为 **5 个精确解析面闭合实体（`RMS = 0.0000 mm`）**。
- **分割拟合提速 3–7.5x 与沙箱加固 (`segmentation.py` / `fitting.py` / `solid_assembler.py` / `safe_worker.py`)**：3.7 万面大网格边界环提取提速 **7.48x**、共面合并提速 **4.54x**、区域分割提速 **3.02x**；新增尺度自适应缝合容差阶梯、单面球/环成体与大面数超时保护；加固 Windows 打包沙箱进程组终止（0.17s 取消响应、0 临时目录泄漏）。
- **原生 UI 与 VTK 9.6 渲染深度打磨 (`mesh2step/ui/*`)**：修复工具栏视角下拉菜单信号参数缺陷、补全主窗口文件拖放与 `FILLET` 树分类、升级 VTK `SetData` 消除 9.6 弃用警告、强化 Layer-1 XYZ 坐标轴共线同步与剖切/STEP 叠加拾取隔离、实现幂等 `cleanup()` 释放与高 DPI 原生适配。
- **全量自动化验收套件 (`scripts/verify_all.py`)**：覆盖编译规范、8 类三维几何端到端、极端网格与沙箱自愈、VTK 渲染管线与 UI AST 完整性、GPL-3.0 开源规范 5 大维度共 14 项检查，**14/14 全部通过**。

## [3.5.0] - 2026-12-05
### 原生界面全面简化与开源工程化（GPL-3.0）
- **全部恢复系统默认原生样式**：`mesh2step/ui/fluent_theme.py` 移除强制 Fusion 风格与自定义调色板覆盖，完全遵循操作系统原生 Qt 控件外观。
- **工具栏简化优化**：精简为「打开 | 一键重建 | 导出 STP | 批量转换 | STP 对比 | 显示 + 剖切 + 视角下拉菜单」，将原本 8 个分散视角按钮收敛为单个原生下拉菜单。
- **右侧面板简化优化**：移除冗余的单标签 `QTabWidget` 外壳，改为紧凑原生 `QGroupBox("逆向参数")` + `QFormLayout`；剖切面控制面板默认隐藏，点击工具栏「剖切」按需展开，大幅增加「属性与验收」可视面积。
- **底部状态栏简化优化**：移除自定义 `StatusPill` 与 `FluentSpinner`，保留纯原生左下角进度条 + 百分比 + 取消按钮 + 状态文本，右侧精简为偏差读数与引擎标签。
- **开源规范对齐**：参考 `zly258/SteelStructureSuite` 全面对齐 `README.md`、关于对话框、`.gitignore`、`pyproject.toml` 与官方 `GNU GPL v3.0 (LICENSE)` 协议，并初始化规范 Git 仓库（`main` 分支）。

## [3.4.0] - 2026-12-05
### 有机 / 非机械自由曲面多片 B-Spline (NURBS) 兜底重建
- **新增 `mesh2step/reconstructors/organic_surface.py`**：针对人物、动物、雕像、人体工学壳体等无尖锐棱边或高曲率复杂曲面 STL，替代原本的纯平面三角面片兜底：
  - **法向一致 6D 紧凑分片**：基于面积加权位置+法向 Lloyd K-Means 聚类、连通分量拆分、法向锥过弯自动细分与边界平滑，将复杂曲面自动拆分为单值可投影的流形曲面片。
  - **共享 C2 3D B-Spline 缝合边网络**：相邻分片共享同一 `TopoDS_Edge` 与角点 `TopoDS_Vertex`（区分内部共享缝与开放外边界自适应平滑），保证缝合无裂纹。
  - **边界加权 MLS 高度场 + 双三次 NURBS 拟合**：每片拟合高光顺双三次 `Geom_BSplineSurface` 并经 `ShapeFix_Shape` 拓扑修复与面积/有效性校验，闭合有机模型可直接缝合为有效闭合实体 (`Solid`)，面数压缩 98%+，机械解析零件零回归。

## [3.3.0] - 2026-12-04
### 极限打包瘦身（纯几何桌面版）
- **轻量 XYZ 坐标轴替代**：`mesh2step/ui/vtk_viewport.py` 使用独立 Layer-1 `vtkRenderer` + 3 条红绿蓝 `vtkLineSource` 同步主相机角度，彻底移除 `vtkInteractionWidgets`、`vtkRenderingAnnotation` 与 `vtkRenderingVolume` 依赖。
- **剔除所有冗余大依赖**：`packaging/mesh2step.spec` 剔除 Conda 环境意外卷入的 `tensorflow`/`grpc`/`OCC`/`skimage`/`cryptography`/`lxml`（~1.23 GB）、未使用的 `scipy` 子包（`stats`/`signal`/`ndimage`/`io`/`interpolate`/`integrate`/`odr`/`cluster`）、`PySide6/opengl32sw.dll` 以及 `onnxruntime`（~38 MB）。
- **无 ONNX 优雅回退**：`mesh2step/ai/onnx_segmenter.py` 改为可选导入 `onnxruntime`，瘦身版中即使误选 AI 模式也会自动无感回退到纯几何引擎。

## [3.2.0] - 2026-12-03
### 打包瘦身 (PyInstaller / .7z)
- **VTK 按需精简导入**：`mesh2step/ui/vtk_viewport.py` 移除全量 `import vtk`（避免拖入 `vtkmodules.all` 150+ 个 DLL），改为精准按需导入实际使用的 `vtkmodules.*` 渲染与交互模块。
- **打包配置深度裁剪**：`packaging/mesh2step.spec` 移除 `collect_submodules("vtkmodules")` / `collect_dynamic_libs("vtkmodules")`，仅保留 30 个白名单 VTK 模块；剔除 `vtkmodules.all`、`matplotlib`、`PIL`、`torch`、`onnx` 及未使用的 PySide6 模块/插件/非中英文翻译/测试目录与 OCCT Draw 调试库（同时完整保留 `OCP.pyd` 直接依赖的 52 个核心 OCCT DLL，确保启动零缺库报错）。

### GUI 批量自动转换升级
- **输入目录 → 输出目录工作流**：`mesh2step/ui/batch_dialog.py` 明确区分 **输入目录 / 输出目录**，支持弹窗选择、直接粘贴路径回车自动扫描、文件夹/多文件拖拽入队。
- **并发隔离执行**：新增 **并发任务数 (1–4)** 设置，基于 `ThreadPoolExecutor` + 子进程崩溃隔离（`safe_reconstruct_to_step`）并行批量转换，支持递归扫描保持子目录结构、跳过已存在 `.stp` 断点续转、彩色状态回显，并将 `batch_report.json` 汇总写入顶层输出目录。

## [3.1.0] - 2026-12-03

### 通用几何鲁棒性与大面数性能加固
- **正则化 RMS 守恒回滚门禁 (`geometry/regularization.py`)**：所有方向/轴向吸附操作在重投影后若导致区域 RMS 超出容差上限则自动回滚，彻底防止斜角钢板、H 型钢翼缘与径向盘梯构件被误拉正并退化为对角三角面（`球罐盘梯平台.stl` 失效平面 989→0，闭合实体 186→258/265）。
- **平面边界环防假圆弧与钣金圆角平衡 (`reconstructors/analytic_faces.py`)**：2D 拐角阈值收敛至 `28°`（兼顾型钢倒角与钣金折弯圆弧），圆弧拟合强制要求 ≥5 个光滑连续点（转角 `<28°`）且径向偏差 `≤ min(0.15 mm, r * 0.005)`，彻底消除矩形踏步板假圆弧。
- **螺旋扫掠端点极点锚定 (`reconstructors/helical_pipe.py`)**：将 B-Spline 脊线首尾控制极点严格锚定至端环精确圆心，提升弹簧/空间管路端面贴合度。
- **超大单连通曲面合法性快路径 (`reconstructors/brep_builder.py`)**：对 >800 面的超大单连通自由曲面（如 4.7 万面轴流叶轮）跳过未缝合壳体全检，直接封装为有效曲面复合体，126 件基准集达成 **100.0% (126/126) 合法、0 崩溃、0 超时**。

## [3.0.0] - 2026-12-03

### 四阶段全量升级（相贯线解析 + 螺旋扫掠 + 大装配实例化 + 交互质检闭环）
- **Phase 1 · 相贯线精确解析重建 (`reconstructors/intersecting_cylinders.py`)**：正交主轴聚类 + 两阶段 Kasa 圆拟合 + OCCT `BRepAlgoAPI_Fuse` 精确解析相贯线，三通/四通（`045/046/047`）从 535–756 个碎三角面降至 **7–12 个纯解析面**，面积吻合度 ≥99.93%。
- **Phase 2 · 螺旋扫掠体专用重建 (`reconstructors/helical_pipe.py`)**：BFS 拓扑圈层中心脊线提取 + Taubin 保体积平滑 + `GeomAPI_PointsToBSpline` $C^2$ 脊线 + 修正 Frenet `BRepOffsetAPI_MakePipeShell` 扫掠，螺旋压缩弹簧（`078/079/19_`）与 3D 空间液压管（`24_`）单件提速 **10–40 倍**并升级为精确闭合 Solid。
- **Phase 3 · 大装配体网格级全等实例化 (`reconstructors/mesh_instancer.py`)**：重建前置连通分量指纹聚类 + Kabsch SVD 刚体配准（`tol=0.5 mm`），`球罐盘梯平台.stl` 265 个零件去重至 82 个唯一原型（复用率 **69.1%**），大幅加快重建并借助 XDE 共享原型大幅缩减 STEP 体积。
- **Phase 4 · VTK 自由边高亮与 HTML 对比质检报告 (`io/free_edges.py`, `export/compare_report.py`, `ui/`)**：支持一键红色粗线高亮未缝合自由边，并在「STEP 对比视图」新增一键导出无外链自包含 HTML 偏差质检报告（含内嵌 SVG 直方图与分位统计）。

## [2.6.0] - 2026-12-03

### 网格逆向 STEP 圆柱/圆锥台阶端面环精确重建优化
- **精确圆弧 + 台阶式 UV 端面环追踪 (`reconstructors/analytic_faces.py`)**：
  - 修复全周 360° 圆柱/圆锥/球面存在“一端平齐圆孔 + 另一端被加强筋/斜切面截断”时，平齐端也被离散成 48 段 BSpline 导致无法与相邻平面 `GeomAbs_Circle` 缝合闭壳的长期缺陷。
  - 平齐端严格输出单条水平 `Geom2d_Line`（映射为精确 3D `Geom_Circle`），台阶/加强筋截断端按实测 UV 顶点追踪并合并等高平直段，实现与相邻平面/加强筋的零偏差缝合。
  - 实测 `023_L形带加强筋直角支架_80`、`024_重型L形泵座支架_120`、`041_单联液压叠加阀块`、`04_多级液压阀块` 全部升级为 **100% 闭合有效 Solid**（体积误差 `0.00%–0.09%`）；`007_带四加强筋重载法兰` 体积误差由 `4.22%` 降至 `0.93%`；126 件真实工业零件基准集闭合实体率提升至 **86.5% (109/126)**。
- **OCP 8.0 兼容加固 (`core/occ_compat.py`)**：统一封装 `bbox_bounds()` 替代 `Bnd_Box.Get()`，彻底兼容 `cadquery-ocp 7.7.2 ~ 8.0.x`。

## [2.4.0] - 2026-12-03

### 大装配体零丢面修复、STEP 秒开优化与精简界面
- **修复大装配体（如球罐盘梯平台 6.5 万面/2500+ 区域）外形严重丢失与 RMS 飙升**：
  - 为 `_simplify_region_tris_vertex_cluster` 增加面积守恒门禁（简化后面积损失 >20% 自动保留原三角面，彻底杜绝薄板/栏杆/踏步被聚类坍缩消失）。
  - 放宽 `_build_faceted_brep_faces` 退化边/面积过滤阈值（`1e-3 → 1e-5`、`1e-4 → 1e-8`），提升大装配体兜底预算，并在解析面校验失败时保证全量三角兜底回退（零跳过、零丢面）。
  - 对 >300 区域的超大型装配体自动走物理连通分壳装配路径，避免对数千面全局缝合卡死。
- **修复打开大型 STEP 卡死 (`io/step_loader.py` & `export/step_exporter.py`)**：
  - 按模型包围盒对角线与面数自适应缩放 OCCT 离散弦高（不再在 10 米级大装配体上锁死 `0.08 mm` 导致生成数百万三角面卡死）；对 >400 面大装配跳过耗时的全量 `BRepCheck_Analyzer`，并对 >6 万顶点的偏差计算采用 2.5 万点精确采样 + 1-NN 极速热力图。
- **精简界面**：移除主面板与批量转换弹窗中冗余的「场景预设」和「导出风格」下拉选项，默认直接输出规范 STEP AP214。

## [2.3.0] - 2026-12-03

### 强制 VTK 渲染、STEP 对比与左下角进度条
- **VTK 升级为必选核心依赖**：将 `vtk>=9.2` 移入 `pyproject.toml` 核心依赖；桌面工作台启动强制使用 `VtkMeshViewport3D` GPU 硬件渲染（未安装时直接提示安装命令，不再静默回退 CPU 预览）。
- **新增打开 STEP 与原始网格对比功能**：
  - 新增 `mesh2step/io/step_loader.py`（`load_step_for_comparison`），支持读取 `.stp/.step` 并离散化渲染，同时基于 KDTree 向量化计算原始网格到 STEP 曲面的 RMS / Mean / P95 / Max 偏差与体积差百分比。
  - 工具栏新增「STP 对比」按钮（`Ctrl+Shift+O`），支持在 VTK 视口中切换「透明叠加 / 偏差热力图 / 仅显示 STEP / 仅显示原始网格」、实时调节 STEP 透明度、同步三维剖切面，并在右侧属性检查器展示定量对比指标。
- **状态栏进度条移至左下角**：重构 `_init_status_bar`，将进度条、百分比与取消按钮通过 `addWidget` 固定在状态栏左下角紧邻状态说明文本。

## [2.2.0] - 2026-12-03

### 乱码修复、批量自动转换与关于弹窗优化
- **修复 Windows 子进程进度回传中文乱码 (`safe_worker.py`)**：在子进程环境中强制注入 `PYTHONIOENCODING=utf-8` 与 `PYTHONUTF8=1`，并在子进程入口显式 `reconfigure(encoding="utf-8")`，彻底解决中文 Windows 下 GBK 字节被误按 UTF-8 解码导致的状态栏 `` 乱码问题。
- **新增完整批量自动转换能力（桌面端 + 命令行）**：
  - 桌面主工具栏新增「批量转换」快捷按钮（`Ctrl+B`），重构 `ui/batch_dialog.py` 支持文件夹递归扫描、多文件添加/拖拽、预设与 STEP 导出风格选择、断点续转（跳过已存在 `.stp`）、实时进度条、一键打开输出目录并自动生成 `batch_report.json`。
  - 命令行新增 `python -m mesh2step batch <input_dir> -o <output_dir> [--recursive] [--skip-existing] [--workers N]` 子命令。
- **优化「关于」弹窗 (`ui/main_window.py`)**：采用左图标（使用 Mesh2STEP 自有 `logo.png`）+ 右侧结构化富文本介绍与可点击开发者主页/邮箱链接的清爽布局。

## [2.1.0] - 2026-12-03

### 实测驱动的网格逆向 STEP 算法优化（基于 126 件真实工业 STL/STP 基准测试）
- **新增复合曲面自动拆分引擎 (`geometry/complex_topology.py:split_compound_curved_regions`)**：
  - 共轴柱面+圆锥带拆分：基于面法向叉积 SVD 估算回转轴并按轴向倾角分带，自动切分无尖锐棱边的“圆柱-圆锥-圆柱”复合过渡面（如 `019_锥度连接心轴` 体积误差由 4.50% 降至 **0.00%**，`050_变径液压过渡套管` 由 9.06% 降至 **0.00%**）。
  - 相交圆柱 RANSAC 剥离与弯头保护：针对非 2-环复合高误差曲面按法向对 RANSAC 剥离相交圆柱，同时严格保护 2-环弯头/扫掠管体免被误切。
- **修复多体装配实体统计与合法性兜底 (`reconstructors/brep_builder.py`, `solid_assembler.py`)**：
  - 修复 >80 面多体装配分支硬编码返回 `is_solid=False, volume=0.0` 的缺陷，现准确统计闭合 Solid 数量与体积（如 `091_对焊法兰密封配对装配` 体积误差由 100% 降至 **0.00%**）。
  - 加固 `solid_assembler.py` 兜底壳体 `BRepCheck_Analyzer` / `ShapeFix_Face` 过滤，使 `23_多配色行星齿轮减速器装配` 变为 100% 有效闭合实体。
- **消除大自由曲面缝合超时并提升缝合闭壳率**：
  - 为非大装配体的高三角数自由曲面兜底引入总面数预算上限与缝合最大容差 (`SetMaxTolerance`) 控制，`14_变截面放样过渡接头` 耗时由 >45s 超时降至 **3.21s**。
- **修复圆锥内点率参数键名与 KDTree 偏差评估导入缺失**：彻底消除 126 件工业零件测试中的全部崩溃（30 → **0**）与超时（1 → **0**），126 件实测合法率达 **100.0% (126/126)**。

## [2.0.0] - 2026-12-03

### 架构重构
- 重构项目为清晰的六大功能子包：`core/`、`io/`、`geometry/`、`reconstructors/`、`export/`、`ai/`、`ui/`，清理根目录 22 个平铺文件。
- 拆分 3,273 行 `brep_reconstruct.py` 巨型文件为职责单一的 4 个模块：`reconstructors/analytic_faces.py`、`reconstructors/feature_surfaces.py`、`reconstructors/brep_builder.py` 与 `export/step_exporter.py`。
- 统一 OCCT 几何转换与句柄空值辅助函数至 `core/occ_compat.py`；将 `remove_outlier_spikes` 从质检报告模块移至 `io/denoising.py`。
- 统一全库版本号至 `2.0.0`，修复 `packaging/mesh2step.spec` 资源路径错误、移除 `start.ps1` 硬编码本机路径、清理遗留崩溃日志与 UTF-8 乱码。

### 删除点云逆向模块
- 彻底移除 `las_loader.py`、`las_industrial.py`、`tests/test_las_loader.py` 及 `cli.py` 中的 `las2mesh` 子命令。
- 清理 `session.py`、`io/mesh_loader.py`、`ui/main_window.py`、`ui/batch_dialog.py`、`ui/viewport_3d.py`、`ui/vtk_viewport.py` 与 `core/presets.py` 中全部 LAS/LAZ 点云状态、工具箱与渲染分支，聚焦纯三角网格逆向 STEP。

### 网格逆向 STEP 重点优化
- **修复倒角重建底层崩溃（Access Violation）**：加固 `reconstructors/fillet_handler.py`，增加实体有效性前置校验、退化边/缝合边/非流形边过滤、`IsSame()` 边去重、半径尺度校验及单边回退机制；`safe_mode` 下彻底跳过倒角剥离。
- **修复并接入相邻共面合并**：修复 `geometry/fitting.py:merge_coplanar_regions` 中缺失函数导入与 `FaceRegion` 字段缺失 Bug，并接入 `pipeline.py`（可通过 `merge_coplanar_planes` / `--no-coplanar-merge` 控制），显著减少碎平面数量并提升 STEP 可编辑性。
- **优化分割与拟合精度**：将 `geometry/segmentation.py` Pass 3 碎片合并由 $O(R \cdot M)$ 优化为 $O(M)$ 索引桶；改进平面拟合为面积加权 SVD；为全部解析基元计算精确 `inlier_ratio`。
- **修复开放装配体异常兜底丢面**：补齐 `reconstructors/brep_builder.py` 异常兜底分支中缺失的 `region_faces_map` 映射，确保零丢面；默认将 `solid_assembler.py` 缝合线程数调整为线程安全单线程（`max_workers=1`）。
- **优化 CLI 体验**：消除 `--qa-report` 重复运行整条流水线的性能浪费；同时支持位置输出参数与 `-o/--output`；新增 `gui` 别名与 `--preset` 选项。
