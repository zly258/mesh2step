# Mesh2STEP 模型测试与基准验证文档

本文档说明 `mesh2step` 的模型测试体系、48 个离线确定性测试模型的覆盖矩阵、评价指标定义、复现命令、回归门禁与性能验证结果。完整逐模型数据见 [`docs/benchmarks.md`](./benchmarks.md) 与 [`docs/benchmarks_extended.csv`](./benchmarks_extended.csv)，算法实现原理见 [`docs/ALGORITHMS.md`](./ALGORITHMS.md)。

---

## 1. 测试目标与设计原则

模型测试围绕四个工程目标构建：

1. **正确性（Correctness）**：输出 STEP 能被 `STEPControl_Reader` 真实回读，拓扑通过 `BRepCheck_Analyzer`，闭合模型为有效 `Solid`。
2. **精度（Accuracy）**：解析面拟合误差与重建 B-Rep 对原始网格的偏差（RMS / Max）受控，不能以牺牲精度换速度。
3. **鲁棒性（Robustness）**：覆盖开放网格、非流形边、退化三角形、重复顶点、极薄壁、尖刺噪声、多体、高亏格、非 ASCII 路径与多种文件格式。
4. **性能（Performance）**：同时度量转换内部耗时、CLI/EXE 冷启动墙钟、批处理吞吐与大网格热点，防止回退。

所有模型均由 `scripts/run_extended_benchmark.py` **离线确定性生成**（固定参数与固定随机种子），不依赖外网下载，可在 Windows / Linux CI 与本地重复执行。

---

## 2. 测试模型矩阵（48 个确定性模型）

### 2.1 分类总览

| 类别 | 数量 | 模型编号 | 覆盖能力 |
| :--- | ---: | :--- | :--- |
| 基础解析体 | 12 | `01`、`02`、`03`、`04`、`06`、`11`、`14`、`16`、`17`、`18`、`19`、`20` | 长方体、圆环、胶囊、六角棱柱、球、圆锥台、半球、棱锥、薄壁盒、球+平面组合 |
| 机械 / CAD 特征 | 18 | `05`、`07`、`08`、`09`、`10`、`21`–`33` | 倒角/圆角块、90° 弯头、螺旋管、相交圆柱、旋转体、台阶轴、通孔/沉孔/阵列孔板、凹槽、凸台、法兰螺栓圆、U/L 支架、齿轮近似、三通、三相交圆柱、弹簧 |
| 拓扑与边界压力 | 13 | `12`、`34`–`40`、`43`–`45` | 多体 3 件 / 5 件装配、内部空腔、高亏格（6 通孔）、缺面开放网格、非流形边、退化/重复顶点、极薄壁、非 ASCII 路径、3MF（inch 单位）、OBJ（mm 单位） |
| 高密度网格 | 1 | `42_dense_mesh_60k` | 56,400 三角面（法兰 + 凸台 + 通孔），性能与分割稳定性 |
| 自由曲面 | 3 | `15`、`46`、`47`、`48` | 噪声球、波浪起伏板、扭曲杆、光滑有机块 |

> 说明：`01`–`15` 为 v3.8 起沿用的 15 模型基线（`15` 归入自由曲面），`16`–`48` 为 v3.9 新增的 33 个模型。

### 2.2 模型覆盖点示例

| 场景 | 代表模型 | 关注点 |
| :--- | :--- | :--- |
| 解析基元识别 | `16_cylinder_plain`、`17_sphere_plain`、`18_hemisphere`、`14_frustum_cone` | 面数最少化、解析覆盖率 100%、BRep RMS = 0 |
| 机械特征 | `22_counterbore_plate`、`23_hole_array_plate`、`27_flange_bolt_circle`、`30_spur_gear_approx` | 多孔阵列、回转特征、齿形近似、闭合实体与面数一致性 |
| 特征重建器 | `08_helical_pipe`、`31_three_way_tee`、`32_three_intersecting_cyls`、`33_coil_spring` | 螺旋扫掠、相交柱布尔、三通代数实体化 |
| 拓扑压力 | `35_hollow_internal_cavity`、`36_high_genus_block`、`37_open_missing_faces`、`38_non_manifold_edge`、`39_degenerate_dup_verts`、`40_ultra_thin_wall` | 内腔双实体、高亏格、开放壳、非流形、退化输入清洗 |
| 大网格 | `42_dense_mesh_60k`（56,400 tris） | 分割合并、边界环提取、偏差评估采样、耗时/内存 |
| 噪声/尖刺 | `41_noisy_spiked_cylinder` | 离群尖刺吸收、稳健平面/圆柱拟合、中位数端面高度 |
| 自由曲面 | `15_organic_noise_sphere`、`46_wavy_ripple_pad`、`47_twisted_bar`、`48_smooth_organic_blob` | 高度场 RBF B-Spline、多截面放样、有机多片 NURBS |

---

## 3. 指标定义

对每个模型，`scripts/run_extended_benchmark.py` 通过 CLI 子进程执行：

```bash
python -m mesh2step convert <input> <output.step> --json
```

并记录以下指标：

| 指标 | 定义 |
| :--- | :--- |
| `success` | CLI 退出码 0、STEP 回读成功且 `brep_valid=True` |
| `is_solid` | 输出包含有效闭合 `Solid` |
| `step_faces` / `analytic_faces` / `analytic_ratio` | 回读 STEP 后按 `BRepAdaptor_Surface` 统计总面数与解析面（平面/圆柱/圆锥/球/圆环）数量和占比 |
| `fit_rms_mm` | 管线内部拟合残差加权 RMS |
| `brep_rms_mm` / `brep_max_mm` | 重建 B-Rep 离散化后与原始网格的偏差 RMS / 最大值 |
| `elapsed_sec` | 转换管线内部耗时（不含 Python 进程启动） |
| `peak_rss_mb` | 子进程峰值常驻内存（支持 `os.wait4` 的平台精确采样） |
| `cold_start_wall_sec` | 外部测得的 CLI/EXE 端到端墙钟（含解释器/依赖导入） |
| `batch_throughput` | `batch --workers N` 处理 N 个文件的端到端墙钟与成功率 |

验收门禁：

- **硬性**：`success` 48/48、`is_solid` 48/48、解析率均值 ≥ 92.0%、关键模型误差不超过基线。
- **回归**：所有单元/回归测试通过；`git apply --check` 通过；Windows EXE 打包后 CLI 冒烟通过。
- **退化判定**：任一模型出现 `ok=False`、`solid=False`、`ERR=*` 或关键误差显著增大即视为回退。

---

## 4. 复现命令

在仓库根目录执行：

```bash
# 全量 48 模型（离线生成模型 + CLI 实测，输出 CSV/MD/JSON）
python scripts/run_extended_benchmark.py --out-dir benchmark_extended_out --timeout 90 --sort-worst

# 只跑子集（名称前缀或完整名称）并复用已生成 STL
python scripts/run_extended_benchmark.py --out-dir benchmark_extended_out \
  --reuse-cache --models 42_dense_mesh_60k 46_wavy_ripple_pad 47_twisted_bar --timeout 90

# 算法与回归测试
python -m pytest -q tests/test_large_scale_benchmark_fixes.py
python -m pytest -q tests/test_v310_performance.py
python -m pytest -q -m "not industrial_benchmark" \
  --ignore=tests/test_dir3_ui_v2.py --ignore=tests/test_phase3_ui.py
```

输出文件：

- `benchmark_results.csv` / `benchmark_results.json`：逐模型指标（归档版本见 `docs/benchmarks_extended.csv`）
- `benchmark_results.md`：按最差案例排序的 Markdown 报告
- `step/<model>.step` 与 `models/<model>.stl`：可复查输入输出

---

## 5. 性能与精度验证结果（v3.9.0 → v3.10.0）

### 5.1 48 模型基准汇总

| 指标 | v3.9.0 基线 | v3.10.0 | 说明 |
| :--- | ---: | ---: | :--- |
| 模型成功 | 48 / 48 (100%) | **48 / 48 (100%)** | 无退化 |
| 有效实体 (`Solid`) | 48 / 48 (100%) | **48 / 48 (100%)** | 无退化 |
| 平均解析面覆盖率 | 92.0% | **92.0%** | 保持一致 |
| 最大 BRep RMS | 0.17745 mm | **≤ 0.17745 mm** | 关键模型数值一致 |
| 最大 BRep Max | 2.43247 mm | **≤ 2.43247 mm** | 无精度回退 |

### 5.2 热点模型（内部转换耗时，Linux 云端实测）

| 模型 | 优化前 | 优化后 | 变化 | BRep RMS |
| :--- | ---: | ---: | ---: | ---: |
| `36_high_genus_block` | 1.681 s | **0.980 s** | -41.7% | 0.0 mm |
| `32_three_intersecting_cyls` | 0.782 s | **0.549 s** | -29.8% | 0.0 mm |
| `42_dense_mesh_60k` | 0.758 s | **0.534 s** | -29.6% | 0.00711 mm |
| `23_hole_array_plate` | 0.295 s | **0.219 s** | -25.8% | 0.0 mm |
| `27_flange_bolt_circle` | 0.331 s | **0.254 s** | -23.3% | 0.0 mm |

### 5.3 冷启动与批处理（Windows 本地实测，中位数）

| 指标 | v3.9.0 基线 | v3.10.0 | 变化 |
| :--- | ---: | ---: | ---: |
| `import mesh2step.pipeline` | 2.200 s | **0.149 s** | 约 14.8x 提速，且不加载 `trimesh` |
| CLI `convert box.stl` 端到端 | 2.739 s | **1.755 s** | -35.9% |
| CLI `batch` 6 文件 `--workers 2` | 11.968 s | **2.680 s** | 约 4.5x 提速 |
| 打包 EXE `convert box.stl` | 2.715 s | **2.377 s** | -12.4% |
| 稠密网格 42 进程内转换 | 1.052 s | **0.688 s** | -34.6% |

> 说明：内部转换耗时（`elapsed_sec`）与端到端墙钟分别度量；惰性导入将重依赖加载推迟到实际需要的路径，故端到端与 `import` 指标改善最显著，部分非 STL 模型首次导入耗时被计入内部计时。

---

## 6. 回归测试分层

| 层级 | 测试文件 / 脚本 | 覆盖内容 |
| :--- | :--- | :--- |
| 基准核心 | `tests/test_large_scale_benchmark_fixes.py`（8 项） | 高密度网格、尖刺稳健拟合、扭曲杆放样、波浪板高度场 B-Spline 与严格 `BRepCheck_Analyzer` |
| P0 性能与并发 | `tests/test_v310_performance.py`（9 项） | 惰性导入隔离、STL binary/ASCII 快路径一致性与回退、常驻批处理 worker 崩溃/超时恢复、解析雅可比与稠密分割等价性 |
| 全量套件 | `pytest -m "not industrial_benchmark" ...`（86 项） | 拓扑、拟合、重建器、导出、多体、缓存与安全隔离全链路 |
| 模型基准 | `scripts/run_extended_benchmark.py`（48 项） | 逐模型端到端 CLI 转换、STEP 回读、解析率、BRep 偏差与耗时 |
| 打包验收 | `package.ps1` + EXE `convert` 冒烟 | PyInstaller 精简包隐藏导入完整性、EXE 可运行性 |

---

## 7. 已知限制与后续扩展

1. 当前 48 模型以**合成/规则网格**为主，尚未纳入大规模真实扫描点云/含噪工业件与跨版本 OCCT 对照集。
2. 当前 BRep 偏差评估对大网格可能采用顶点采样（`≤2000` 顶点），后续可增加分层自适应采样与真值体积/Hausdorff 对比。
3. `peak_rss_mb` 在 Windows 上可能为空（缺少 `os.wait4`），大规模内存回归建议在 Linux 上采样。
4. 后续可增加：真实工业件准入集、fuzz 退化输入集、UI 端到端耗时、跨 OCCT 7.x / 8.x 兼容矩阵与自动性能基线门槛。

---

## 8. v3.11.0 测量口径变更说明（重要）

自 v3.11.0 起，BRep 偏差评估采用**两阶段热点采样**（分层均匀覆盖 + 按拟合残差 Top-K 注入热点顶点），修复了旧版 `np.linspace` 等距抽样（≤2000 点）系统性漏检局部尖刺的问题。因此：

1. **`brep_max_mm` 语义更真实**：旧基线中的 max 值存在漏检（如 `07_elbow_90deg` 旧报 1.29 mm，实际存在 2.59 mm 的局部误差顶点）；新数值普遍更保守。对比精度请以 `brep_p95_mm` / `brep_p99_mm` 为准（它们不受个别尖刺主导）。
2. `ReconstructionReport` 新增 `brep_p95_mm` / `brep_p99_mm` / `eval_mode` 字段；`scripts/run_extended_benchmark.py` 输出的 CSV 已刷新为本口径基线。
3. **特征识别 sidecar**：转换成功后会自动在同目录写出 `<name>.features.json`（孔阵/螺栓圆/同轴阶梯分组），JSON 报告同步新增 `recognized_features_summary` 字段。
4. `pyproject.toml` 中 `vtk` 移入 `[ui]` extra：纯 CLI/服务端安装不再强制下载 VTK（`pip install -e .` 即可）。

---

## 9. 偏差评估子系统优化说明（v4.1.0）

在保持 `48/48` 成功、`48/48` Solid、平均解析覆盖率 `92.0%` 与既有公开 API 签名完全兼容的前提下，对 B-Rep 偏差评估实施两项无损优化：

1. **解析面闭式向量化距离（`mesh2step/geometry/analytic_distance.py`）**：对纯解析模型（`Plane` / `Cylinder` / `Cone` / `Sphere` / `Torus`）批量计算闭式距离与 `(u, v)` 投影，结合 3D AABB 下界剪枝与 `BRepTopAdaptor_TopolTool` 裁剪判定，棱边/顶点外点回退单面 `BRepExtrema`，与精确 `BRepExtrema_DistShapeShape` 逐点误差 `<= 1e-5 mm`。
2. **自由曲面严格确定性两阶段混合评估（`fast_brep_deviation_kdtree(..., refine_tail=True)`）**：全程不含任何基于墙钟时间/性能计数的截断逻辑。阶段 1 保持向量化 KDTree 粗筛与大平面回退；阶段 2a 对所有曲面采样点执行 `Extrema_GenLocateExtPS` 局部 UV 投影与 `TopolTool` 裁剪验证，并以最近三角化顶点距离保底，数学上保证不低于精确距离（杜绝凹面弦切低报）；阶段 2b 对稳定排序后的 Top-K 与 P99/P95 尾部代表点执行确定性 `BRepExtrema_DistShapeShape.LoadS2(shape)` 复核，消除离散弦高污染。
3. **Linux 云端 48 模型实测对比（基线 `5c647a0` vs 优化后）**：连续两次运行全 48 模型所有几何指标 0 差异；总耗时 `11.793 s -> 10.770 s`（`-8.7%`），`36_high_genus_block` `0.836 s -> 0.378 s`（`-54.8%`），`46_wavy_ripple_pad` `0.02003 / 0.08014 mm -> 0.00342 / 0.02224 mm`，`15_organic_noise_sphere` `0.09670 / 0.32685 mm -> 0.04223 / 0.24417 mm`（零低报），`08_helical_pipe` `0.03897 / 0.12657 mm -> 0.01839 / 0.04853 mm`，`ci_benchmark_gate.py` 含 `--check-max` 零回归。
