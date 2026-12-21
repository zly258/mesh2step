# mesh2step 重建算法与原理

本文档系统阐述 `mesh2step`（v3.10.0，Python + OpenCascade `OCP`（cadquery-ocp））将离散三角网格（STL / OBJ / 3MF / FBX / PLY / OFF / GLTF）逆向重建为参数化 B-Rep STEP 实体的完整算法管线、数学原理、数据结构、降级回退策略与崩溃隔离机制。

---

## 1. 总体管线与核心数据结构

`mesh2step` 的单实体主入口位于 `mesh2step/pipeline.py` 的 `convert_mesh_to_step`，多体装配入口位于 `mesh2step/reconstructors/multi_body.py` 的 `split_and_reconstruct_assembly`，生产环境由 `mesh2step/safe_worker.py` 提供三级子进程隔离。

```mermaid
flowchart TD
    A["输入网格 (STL/OBJ/3MF/FBX/PLY/OFF/GLTF)"] --> B["1. 输入预处理<br/>io/mesh_loader.py & io/denoising.py"]
    B -->|"MeshData"| C["2. 网格分割<br/>geometry/segmentation.py"]
    C -->|"list[FaceRegion], RAG"| D["3. 基元拟合<br/>geometry/fitting.py"]
    D -->|"dict[int, PrimitiveFit]"| E["3.5 复杂拓扑拆分与共面合并<br/>complex_topology.py & fitting.py"]
    E --> F["4. 几何正则化<br/>geometry/regularization.py"]
    F --> G["5. 专用重建器与解析面构建<br/>reconstructors/brep_builder.py & base.py"]
    G -->|"解析/特征重建失败或不可信"| H["6. 自由曲面与多面体回退<br/>organic_surface.py / freeform.py / faceted"]
    G -->|"有效 TopoDS_Face"| I["7. B-Rep 缝合与实体装配<br/>solid_assembler.py & multi_body.py"]
    H --> I
    I -->|"TopoDS_Shape"| J["8. STEP 导出 (AP214/AP203/AP242)<br/>export/step_exporter.py & xde_step_writer.py"]
    J -->|"*.step"| K["9. QA 与 STEP 回读评估<br/>qa_report.py / compare_report.py / step_loader.py"]
    K --> L["ReconstructionReport & HTML 报告"]
```

### 1.1 核心数据结构（`mesh2step/core/types.py`）

各阶段通过强类型 `dataclass` 传递中间状态，避免隐式字典耦合：

| 数据结构 | 产生阶段 | 消费阶段 | 核心字段与维度 |
| :--- | :--- | :--- | :--- |
| `MeshData` | 输入预处理 (`load_and_preprocess`) | 分割、拟合、重建、评估 | `vertices: (N,3)`、`faces: (M,3)`、`face_normals: (M,3)`、`face_areas: (M,)`、`face_centroids: (M,3)`、`face_adjacency: (K,2)`、`face_adjacency_angles: (K,)`、`face_adjacency_edges: (K,2)`、`sharp_edge_mask: (K,)`、`bbox_diag: float`、`is_watertight: bool` |
| `FaceRegion` | 网格分割 (`segment_mesh`) / 拆分合并 | 拟合、正则化、重建器 | `region_id: int`、`face_indices: (K,)`、`area: float`、`mean_normal: (3,)`、`boundary_loops: list[np.ndarray]`、`neighbor_ids: set[int]` |
| `PrimitiveFit` | 基元拟合 (`fit_region_primitive`) | 正则化、复杂拓扑、B-Rep 构建 | `region_id: int`、`ptype: PrimitiveType`（`PLANE`/`CYLINDER`/`CONE`/`SPHERE`/`TORUS`/`FILLET`/`FREEFORM`）、`params: dict[str, Any]`、`rms_error: float`、`max_error: float`、`inlier_ratio: float` |
| `ReconstructionReport` | 主管线结束 (`convert_mesh_to_step`) | CLI、GUI、QA 报告 | `input_path`、`output_step`、`occ_backend`、`num_vertices`、`num_faces_in`、`num_regions`、`primitive_counts`、`fit_rms_mm`、`fit_max_mm`、`brep_rms_mm`、`brep_max_mm`、`brep_valid`、`is_solid`、`volume_mm3`、`elapsed_sec`、`regularization_summary`、`fillets_rebuilt`、`freeform_faces`、`warnings` |

主要可调阈值集中在 `PipelineConfig`（`mesh2step/core/types.py`）：`sharp_angle_deg=36.0`、`plane_grow_angle_deg=0.5`、`normal_grow_angle_deg=34.0`、`rms_threshold_mm=0.05`、`plane_preference_rms_mm=0.015`、`plane_preference_margin=1.25`、`sewing_tolerance_mm=0.05`、`regularize_angle_tol_deg=3.0`、`regularize_coaxial_tol_mm=0.2`、`regularize_coplanar_tol_mm=0.15`、`fillet_max_radius_mm=8.0`、`step_schema="AP214"`。

### 1.2 管线阶段输入/输出映射

1. **输入预处理**：`Path + PipelineConfig` $\rightarrow$ `MeshData`
2. **网格分割**：`MeshData + PipelineConfig` $\rightarrow$ `(list[FaceRegion], dict[int, set[int]])`（区域列表与 RAG 邻接图）
3. **基元拟合**：`MeshData + FaceRegion` $\rightarrow$ `dict[int, PrimitiveFit]`（若 `rms_error > 1.5 * rms_threshold_mm`，标记为 `FREEFORM`）
4. **复杂拓扑拆分与共面合并**：`(MeshData, regions, fits, rag)` $\rightarrow$ 细分/合并后的 `(regions, fits, rag)`
5. **正则化**：`(regions, fits, MeshData)` $\rightarrow$ 对齐参数后的 `fits` 与 `regularization_summary`
6. **专用重建器与解析面构建**：`(MeshData, regions, fits, rag)` $\rightarrow$ 各区域 `TopoDS_Face`（或直出布尔实体）
7. **自由曲面与多面体回退**：未通过解析/特征重建的区域 $\rightarrow$ B 样条补片 / `GeomPlate` / 简化多面体 `TopoDS_Face`
8. **B-Rep 装配**：`list[TopoDS_Face]` $\rightarrow$ 缝合、实体化与校验后的 `TopoDS_Shape`
9. **STEP 导出**：`TopoDS_Shape`（或组件列表） $\rightarrow$ `.step` 文件（单实体 / 分体 / XDE 彩色装配层级）
10. **QA 评估**：`TopoDS_Shape` + `.step` + `MeshData` $\rightarrow$ `ReconstructionReport`、`StepComparisonResult` 与 HTML 报告

---

## 2. 输入预处理与去噪

### 2.1 多格式加载、FBX 四后端桥接与单位/法向处理

- **代码位置**：`mesh2step/io/mesh_loader.py`（`load_and_preprocess`、`_load_3mf_native`、`load_mesh_with_fbx_bridge`、`split_mesh_components`），`mesh2step/io/fbx_loader.py`（`load_fbx_native`）

1. **常规网格格式**：`.stl`、`.obj`、`.ply`、`.off`、`.glb`、`.gltf` 通过 `trimesh.load(force="mesh")` 直接加载。
2. **零依赖 3MF 原生解析（`_load_3mf_native`）**：直接解压 ZIP 并解析 XML 命名空间，按 `_3MF_UNIT_TO_MM`（覆盖 `micron` 到 `meter`）换算毫米尺度，解析 12 浮点仿射矩阵（4×3 转 4×4 齐次矩阵），支持递归展开 `<component>` 引用（最大深度 16）。
3. **FBX 四后端桥接 + 纯 Python 兜底（`load_mesh_with_fbx_bridge`）**：按优先级依次尝试 4 个外部转换/加载后端，全部不可用时回退至零依赖纯 Python 解析器 `load_fbx_native`（支持 Binary v7.1–7.7 32/64 位节点与 zlib 压缩数组，以及 ASCII 7.x/6.x 的 `PolygonVertexIndex` 负索引补码解码与扇形三角化）：
   - `pyassimp` Python 绑定 $\rightarrow$ `assimp` CLI 转临时 `.glb` $\rightarrow$ `fbx2gltf` / `FBX2glTF` 转 `.glb` $\rightarrow$ `open3d` $\rightarrow$ `load_fbx_native`。
4. **几何清洗与拓扑预计算**：
   - `merge_vertices()` 合并重合顶点，剔除退化三角形（面积 $\le 10^{-10}\ \text{mm}^2$）。
   - 对非水密且面数 $\le 20000$ 的网格，调用 `fill_mesh_holes` 修补边界孔洞。
   - 若网格不水密或有向体积为负，执行 `trimesh.repair.fix_winding` 与 `fix_normals` 保证外法向一致。
   - 计算 `face_adjacency`、`face_adjacency_angles`、`face_adjacency_edges`，按 `sharp_edge_mask = face_adjacency_angles >= radians(sharp_angle_deg)` 标记锐边，并计算包围盒对角线 `bbox_diag`。

### 2.2 孔洞修补、离群尖刺剔除与双边法向去噪

- **代码位置**：`mesh2step/io/denoising.py`（`fill_mesh_holes`、`remove_outlier_spikes`、`bilateral_denoise_mesh`）

1. **孔洞修补（`fill_mesh_holes`）**：统计有向半边计数，提取仅出现一次的边界半边并沿反向追踪闭合边界环；对顶点数在 $[3, 64]$ 内的每个孔环，插入边界质心顶点并扇形三角化（`max_loop_len=64`）。
2. **离群尖刺剔除（`remove_outlier_spikes`）**：针对扫描网格中局部毛刺，分四步过滤：
   - 计算每顶点到其 1-ring 邻域质心的偏移距离 $d_i$，求全局中位数与 MAD（Median Absolute Deviation），筛选 $d_i > \text{med} + 4.5 \times \text{MAD}$ 的候选点。
   - 验证外围法向突变（邻域内与周界外法向夹角 $\ge 8^\circ$ 的面占比 $\ge 65\%$）且外围面法向一致性 $\ge 0.80$。
   - 执行 1-ring 非极大值抑制（NMS），避免误删真实尖角。
   - 对确认尖刺顶点用 1-ring 外围邻点做 PCA 局部平面拟合，将顶点正交投影回局部切平面。
3. **双边法向滤波（`bilateral_denoise_mesh`）**：采用 Zheng / Sun 双边网格法向滤波。设空间核尺度 $\sigma_s = 1.5 \bar{l}_{\text{edge}}$，法向核尺度 $\sigma_r = \sin(\theta_r)$，每个面 $i$ 的新法向为：
   $$\mathbf{n}_i' = \text{normalize}\!\left(\sum_{j \in \mathcal{N}(i)} A_j \exp\!\left(-\frac{\|\mathbf{c}_i - \mathbf{c}_j\|^2}{2\sigma_s^2}\right) \exp\!\left(-\frac{\|\mathbf{n}_i - \mathbf{n}_j\|^2}{2\sigma_r^2}\right) \mathbf{n}_j\right)$$
   每轮法向更新后执行 3 次最小二乘顶点位置迭代：
   $$\mathbf{v}_k \leftarrow \mathbf{v}_k + \frac{0.5}{|\mathcal{F}(k)|} \sum_{f \in \mathcal{F}(k)} \left[(\mathbf{c}_f - \mathbf{v}_k) \cdot \mathbf{n}_f'\right] \mathbf{n}_f'$$

```python
# mesh2step/io/denoising.py (bilateral_denoise_mesh 核心权重与更新)
w_s = np.exp(-0.5 * (dist_sq / (sigma_s * sigma_s)))
w_r = np.exp(-0.5 * (ndiff_sq / (sigma_r * sigma_r)))
w = w_s * w_r * areas[f_j]
np.add.at(new_normals, f_i, w[:, None] * normals[f_j])
```

---

## 3. 网格分割

- **代码位置**：`mesh2step/geometry/segmentation.py`（`_build_face_graph`、`_is_locally_planar`、`segment_mesh`、`extract_boundary_loops`）

### 3.1 面邻接图与局部平面性判据

- **面邻接图（`_build_face_graph`）**：将 `mesh.face_adjacency` 与 `mesh.face_adjacency_angles` 构造成无向邻接表 `adj[f] = [(nb, angle), ...]`，单次遍历 $O(K)$ 完成。
- **局部平面性判据（`_is_locally_planar`）**：种子面 $f$ 被判定为“局部平面”需满足：存在至少 1 条邻边满足二面角 $\le \theta_{\text{plane}}$（默认 `0.5°`），且在所有非锐边邻接中，满足该共面条件的邻居不少于一半（防止将低多边形圆柱/圆锥的单个条带误当作平面种子）。

### 3.2 三阶段区域生长与 RAG 构建

`segment_mesh` 将所有面按面积降序排列后执行三阶段 BFS 区域生长：

1. **Pass 1（严格平面生长）**：仅从 `_is_locally_planar` 为真的种子面出发，沿二面角 $\le \theta_{\text{plane}}$ 且与种子法向点积 $\ge \cos(1.5 \theta_{\text{plane}})$ 的边生长。
   - **粗曲面条带保护**：若某平面区域面数 $\le 24$、非锐边邻接的弯曲邻居数 $\ge 2$，且自身平面内边数不足以构成独立平面片，则释放回未分配池，交由 Pass 2 整体归入曲面（避免低精度圆柱/放样面被切碎为大量小平面条带）。
2. **Pass 2（平滑曲面生长）**：对剩余未分配面，沿非锐边且二面角 $\le \theta_{\text{normal}}$（默认 `34.0°`）执行 BFS 生长，形成圆柱、圆锥、球、圆环、倒角或自由曲面区域。
3. **Pass 3（微碎片吸收）**：将面数 $< \text{min\_region\_faces}$ 或面积占比 $< \text{min\_region\_area\_ratio}$ 的极小区域合并至共享边界最长的相邻区域（优先匹配法向最接近的邻居）。
4. **向量化 RAG 构建**：通过 `r_a = labels[adj[:, 0]]`、`r_b = labels[adj[:, 1]]` 一次性找出所有跨区邻接对并建立区域邻接图。
5. **相切过渡拆分后置钩子**：若未启用去噪且区域总数 $\le 80$，自动调用 `split_tangent_plane_cylinder_regions` 分离 $G^1$ 相切平面与圆柱。

### 3.3 边界环提取（`extract_boundary_loops`）

对每个区域的三角形集合 `reg_faces` 提取半边 `(u, v)`，利用无向键 $k = \min(u, v) \cdot S + \max(u, v)$（$S = N_{\text{verts}} + 1$）统计频次，频次为 1 的半边即为区域外边界或内孔边界。构建出边映射 `out_edges[u] -> [v1, v2, ...]` 后沿链追踪闭合环：
- 若某顶点存在多条出边（捏合顶点 / pinch vertex，常见于孔洞与外轮廓共点），计算前驱方向 $\mathbf{d}_{\text{in}}$ 与各候选出边方向 $\mathbf{d}_{\text{out}}$ 的余弦值，选择**最直行（点积最大）**的延续边消歧，避免交叉自交环。

```python
# mesh2step/geometry/segmentation.py (extract_boundary_loops 边界半边键提取)
edges = np.vstack([reg_faces[:, [0, 1]], reg_faces[:, [1, 2]], reg_faces[:, [2, 0]]])
lo = np.minimum(edges[:, 0], edges[:, 1])
hi = np.maximum(edges[:, 0], edges[:, 1])
keys = lo * stride + hi
_, idx, counts = np.unique(keys, return_index=True, return_counts=True)
boundary_edges = edges[idx[counts == 1]]
```

---

## 4. 解析基元拟合与共面合并

- **代码位置**：`mesh2step/geometry/fitting.py`

### 4.1 五类解析基元拟合原理

1. **平面拟合（`_fit_plane`）**：计算区域面质心的面积加权均值 $\mathbf{p}_0$，构造面积加权中心化矩阵 $X_w = \sqrt{A_i}(\mathbf{c}_i - \mathbf{p}_0)$，调用 `_svd3_via_eigh` 求解 $3\times 3$ 协方差矩阵 $X_w^T X_w$ 的最小特征值对应特征向量作为法向 $\mathbf{n}$，并根据与区域平均法向的点积确定朝向。残差为点到平面有向距离 $d_i = (\mathbf{p}_i - \mathbf{p}_0) \cdot \mathbf{n}$。
2. **球面拟合（`_fit_sphere`）**：
   - 前置门禁：顶点数 $\ge 12$、面数 $\ge 16$，且顶点法向 SVD 的第二奇异值占比 $> 0.08$（排除平面与单曲率圆柱）。
   - **代数初值**：将 $\|\mathbf{p}_i - \mathbf{c}\|^2 = R^2$ 展开为线性方程组 $2\mathbf{p}_i \cdot \mathbf{c} + (R^2 - \|\mathbf{c}\|^2) = \|\mathbf{p}_i\|^2$，最小二乘求解 $(\mathbf{c}_0, R_0)$。
   - **LM 非线性精化**：以几何径向残差 $r_i = \|\mathbf{p}_i - \mathbf{c}\| - R$ 为目标，调用 `scipy.optimize.least_squares(..., method="lm", max_nfev=200)` 优化 4 参数 $(\mathbf{c}, R)$。
3. **圆柱拟合（`_fit_cylinder`）**：采用“多策略轴向初估计 + Kåsa 2D 圆拟合 + 5 参数 LM 精化”三步法：
   - **轴向候选**：候选 1 为面积加权面法向协方差矩阵的最小特征向量；候选 2 从最多 200 对非平行面法向的叉积 $\mathbf{n}_a \times \mathbf{n}_b$ 中聚类/取中位数方向投票（对局部柱面片远优于协方差法）。
   - **Kåsa 2D 圆拟合（`_fit_circle_2d_kasa`）**：将点投影到垂直于轴向 $\mathbf{a}$ 的局部 2D 平面 $(u, v)$，求解线性最小二乘 $2 u_i c_u + 2 v_i c_v + (R^2 - c_u^2 - c_v^2) = u_i^2 + v_i^2$，快速得到轴心 $\mathbf{o}_0$ 与半径 $R_0$。
   - **5 参数 LM 精化**：固定一个与轴向垂直的局部基 $(\mathbf{e}_1, \mathbf{e}_2)$，以轴向微小偏转 $(\delta_1, \delta_2)$、圆心偏移 $(\Delta u, \Delta v)$ 和半径 $R$ 共 5 参数最小化径向残差 $r_i = \|(\mathbf{p}_i - \mathbf{o}) - ((\mathbf{p}_i - \mathbf{o})\cdot\mathbf{a})\mathbf{a}\| - R$（`method="lm", max_nfev=300`）。

```python
# mesh2step/geometry/fitting.py (_fit_cylinder 5参数 LM 残差定义)
def res(x: np.ndarray) -> np.ndarray:
    a = _normalize(a0 + x[0] * e1 + x[1] * e2)
    o = o0 + x[2] * e1 + x[3] * e2
    r = abs(x[4])
    diff = pts - o
    proj = (diff @ a)[:, None] * a
    return np.linalg.norm(diff - proj, axis=1) - r
```

4. **圆锥拟合（`_fit_cone`）**：
   - 利用去均值法向协方差估计初始轴向 $\mathbf{a}_0$，沿轴将点集按中位高度切分为上下两半，各做一次 `_fit_circle_2d_kasa` 确定轴心连线，再对轴向高度 $h_i$ 与径向距离 $\rho_i$ 做闭式线性回归 $\rho(h) = \rho_0 + h \tan\alpha$，推算顶点 $\mathbf{v}_0$ 与半顶角 $\alpha_0$（要求 $\alpha \ge \text{cone\_min\_half\_angle\_deg}=1.5^\circ$）。
   - 使用 6 参数 TRF（Trust Region Reflective，`max_nfev=300`）最小化点到锥面的正交距离：
     $$d_i = \rho_i \cos\alpha - h_i \sin\alpha$$
5. **圆环拟合（`_fit_torus`）**：对顶点位置做 PCA，取最小方差方向作为环轴初值 $\mathbf{a}_0$，用径向均值与标准差初始化主半径 $R_0$ 与管半径 $r_0$，再通过 7 参数 TRF（`max_nfev=45`）最小化：
   $$d_i = \sqrt{(\rho_i - R)^2 + h_i^2} - r$$

### 4.2 法向 RMS 评估、模型选择与共面合并

- **法向 RMS 评估（`_normal_rms_deg`）**：在区域面质心处计算解析曲面的理论法向 $\hat{\mathbf{n}}_f$，与实际网格面法向 $\mathbf{n}_f$ 求面积加权均方根夹角（度）：
  $$\theta_{\text{RMS}} = \sqrt{\frac{\sum_f A_f \arccos^2(\text{clip}(\hat{\mathbf{n}}_f \cdot \mathbf{n}_f, -1, 1))}{\sum_f A_f}} \cdot \frac{180}{\pi}$$
- **基元选择（`fit_region_primitive`）**：
  - 快速接收通道：先试平面与圆柱，若满足 `rms <= fast_rms` 且 $\theta_{\text{RMS}} \le 3.5^\circ$，直接返回以节省算力。
  - 法向一致性门禁：过滤掉 $\theta_{\text{RMS}} > 12^\circ$ 的伪拟合（例如将高曲率自由曲面误拟合成大半径圆柱）。
  - 综合评分：`score = rms_error + 0.002 * normal_rms_deg`。按复杂度偏好顺序 `PLANE < CYLINDER < CONE < SPHERE < TORUS`，若简单基元误差满足 `plane_preference_rms_mm=0.015` 或在复杂基元误差的 `plane_preference_margin=1.25` 倍以内，优先选用更简单基元。
- **共面区域合并（`merge_coplanar_regions`）**：遍历 RAG 中相邻的平面区域对，若两平面法向夹角 $\le \text{coplanar\_angle\_tol\_deg}$（`1.5°`）且互相质心到对方平面的距离 $\le \text{coplanar\_offset\_tol\_mm}$（`0.08 mm`），使用并查集（Union-Find）合并为一个区域并重算边界环与平面拟合。

---

## 5. 几何正则化

- **代码位置**：`mesh2step/geometry/regularization.py`（`regularize_primitives`、`_reproject_fit_with_direction`）

机械零件普遍具备平行、正交、对齐坐标轴、共轴、共面等设计意图。`regularize_primitives` 仅对可信拟合（`rms_error <= max(5 * rms_threshold_mm, 0.35)`）按以下 7 步顺序执行全局对齐：

1. **方向提取**：收集所有可信平面的 `normal` 与圆柱/圆锥/圆环的 `axis`，统一规范至半球正方向。
2. **向量化平行聚类**：计算两两方向夹角矩阵，在容差 `regularize_angle_tol_deg`（默认 `3.0°`）内以面积加权平均方向合并为平行簇。
3. **正交吸附**：检查所有主方向簇对，若 $|90^\circ - \theta_{ij}| \le 3.0^\circ$，保留面积更大簇的方向，将较小簇正交投影并归一化（Gram-Schmidt）。
4. **世界轴吸附**：若主方向与 $\pm X, \pm Y, \pm Z$ 夹角 $\le 0.5^\circ$，精确吸附到世界坐标轴。
5. **参数重投影与 RMS 回滚保护（`_reproject_fit_with_direction`）**：将对齐后的新方向写回各基元并重算最优原点/半径/半顶角；若重投影后 `new_rms` 超过原 `rms` 的保护阈值（如严重劣化几何贴合度），自动回滚该区域至原始参数。
6. **共轴吸附**：对平行圆柱/圆锥对，若两轴线垂直距离 $\le \text{regularize\_coaxial\_tol\_mm}$（默认 `0.2 mm`），将面积较小者的轴心投影到较大者的轴线上。
7. **共面吸附**：对同向平面簇，计算沿公共法向的截距 $d_i = \mathbf{o}_i \cdot \mathbf{n}$，在 `regularize_coplanar_tol_mm`（默认 `0.15 mm`）内按面积加权平均对齐截距。

```python
# mesh2step/geometry/regularization.py (_reproject_fit_with_direction 平面截距重投影)
origin = np.average(centroids, axis=0, weights=areas)
dists = (pts - origin) @ new_dir
new_rms = float(np.sqrt(np.mean(dists * dists)))
if new_rms > max(fit.rms_error * 2.5, cfg.rms_threshold_mm * 2.0):
    return False
```

---

## 6. 复杂拓扑处理与曲面求交

- **代码位置**：`mesh2step/geometry/complex_topology.py`

当三角网格存在 $G^1$ 相切过渡（平面与圆柱无缝相切）、同轴台阶带（圆柱+圆锥/球带连成一片）或相交管件时，常规二面角分割会将多个解析面合并为一个复合区域。本模块提供区域拆分与精确交线构建两类能力：

### 6.1 复合区域拆分

1. **相切平面/圆柱拆分（`split_tangent_plane_cylinder_regions`）**：针对法向连续的 $G^1$ 区域，先识别内部共面种子簇（二面角 $\le 0.5^\circ$）生长出平面子区，再检验剩余子区是否能高质量拟合为圆柱，从而无损分离相切平面与圆柱。
2. **共轴带拆分（`split_compound_curved_regions` $\rightarrow$ `_try_split_coaxial_bands`）**：
   - 先用网格顶点估计主对称轴 $\mathbf{a}$，计算每个三角形法向在轴上的投影 $n_z = \mathbf{n}_f \cdot \mathbf{a}$。
   - 在 $n_z$ 空间以容差 `nz_tol = 0.032` 做连通生长，将圆柱带（$n_z \approx 0$）、圆锥带（$n_z \approx \text{const} \ne 0$）、球带分离为独立子区域。
3. **相交圆柱拆分（`_try_split_intersecting_cylinders`）**：当区域无法通过共轴带拆分时，采样面法向对叉积做 RANSAC 轴向投票，并结合 Kåsa 圆拟合逐支剥离相交圆柱子区。
4. **拆分验收门禁**：拆分结果必须同时满足：至少产出 2 个有效解析子区（`n_analytic >= 2`）、解析子区总面积占比 $\ge 85\%$、加权新 RMS $< 0.25 \times \text{orig\_rms}$，否则丢弃拆分保持原状。

### 6.2 平面椭圆检验与 3D 曲面求交线

1. **平面椭圆检验（`fit_2d_ellipse_check` & `build_plane_ellipse_wire`）**：
   - 对平面区域内孔或外环的 2D 投影点，采用 **Halir-Flusser (1998) 数值稳定分块直接椭圆拟合**，求解广义特征值问题 $S_1 - S_2 S_3^{-1} S_2^T$ 得到椭圆二次型系数，提取中心、长短半轴 $(a, b)$ 与倾角。
   - 对每个点执行 6 次牛顿迭代计算精确正交距离，并检查角度覆盖满足 $360^\circ$（最大角度间隙 $\le 60^\circ$）；通过检验后用 OCCT `gp_Elips` 构造解析椭圆线框。
2. **双曲面同步高斯-牛顿求交（`build_surface_intersection_wire_points`）**：对两个相邻解析曲面 $S_1, S_2$ 的共享边界点，迭代求解两曲面隐式函数 $f_1(\mathbf{p})=0, f_2(\mathbf{p})=0$ 的最小范数步长（2×3 雅可比矩阵求伪逆）；当两曲面近相切导致病态时，自动退化为交替投影。
3. **解析求交与平滑 3D 交线（`_try_intss_intersection_edge` & `build_smooth_3d_intersection_edge`）**：
   - 优先调用 OCCT `GeomAPI_IntSS(surf1, surf2, tol)` 获取原生解析交线曲线，并按共享边界段起止参数裁剪为 `TopoDS_Edge`。
   - 若 `GeomAPI_IntSS` 无解或跨度不匹配，则基于上述高斯-牛顿精化后的 3D 点列调用 `GeomAPI_PointsToBSpline` 生成 $C^2$/$C^1$ 光滑 3D B 样条交线边。

```python
# mesh2step/geometry/complex_topology.py (_try_intss_intersection_edge 核心调用)
inter = GeomAPI_IntSS(s1, s2, float(tol))
if not inter.IsDone() or inter.NbLines() == 0:
    return None
for li in range(1, inter.NbLines() + 1):
    crv = inter.Line(li)
    # 按端点投影参数裁剪并验证与边界采样点最大偏差
```

---

## 7. 专用特征重建器

针对单一解析面无法表达的高级机械特征（回转体、螺旋管、弯头、三通/交叉管、圆角、直纹/放样/拉伸/扫掠面），`mesh2step` 提供了一组专用重建器，由 `ReconstructorPipeline`（`mesh2step/reconstructors/base.py`）按优先级编排并统一执行几何门禁校验。

### 7.1 旋转体（`mesh2step/reconstructors/revolved.py`）

- **入口函数**：`try_build_revolved_faces`
- **原理**：
  1. 检测区域是否具有 2 个共轴圆形边界环，以两环心连线确立回转轴 $\mathbf{a}$。
  2. 将区域所有顶点转换至柱坐标 $(h, r, \theta)$，调用 `_group_height_rings` 按高度间隙（1.5% 总高）聚类为一系列等高环。
  3. 验证轴对称性（每环半径变异系数 $\text{std}/\text{mean} \le 0.035$ 且周向覆盖接近 $360^\circ$）。
  4. 提取母线轮廓点 $(h_k, \bar{r}_k)$，用 `GeomAPI_PointsToBSpline(2, 5)` 拟合光滑母线，调用 `BRepPrimAPI_MakeRevol(..., 2\pi)` 绕轴旋转 $360^\circ$ 生成解析回转面。

### 7.2 螺旋管（`mesh2step/reconstructors/helical_pipe.py`）

- **入口函数**：`try_build_helical_pipe_faces`
- **原理**：
  1. 验证区域存在 2 个等半径圆形端环（半径偏差 $\le 15\%$）。
  2. **BFS 拓扑脊线提取（`_extract_bfs_spine`）**：从一端环顶点集出发，在区域网格边图上做广度优先遍历，按拓扑层（wavefront rings）计算每层顶点质心序列作为初始中心脊线。要求脊线总长 $L \ge 5r$ 且 $L > 1.02 \times d_{\text{end}}$（排除短直管）。
  3. **长段细分与 Taubin 平滑（`_prepare_spine_points` & `_taubin_smooth_polyline`）**：对过长折线段插值细分后，执行无收缩 Taubin 双向拉普拉斯平滑（收缩系数 $\lambda = 0.33$，膨胀系数 $\mu = -0.34$），在消除网格锯齿的同时保持螺旋半径不萎缩。
  4. **扫掠管面构建**：用三级容差阶梯调用 `GeomAPI_PointsToBSpline` 构造 $C^2$ 中心路径，再通过 `BRepOffsetAPI_MakePipeShell` 开启 `SetMode(True)`（校正 Frenet 标架防止扭转）扫掠圆形截面，最后以 **6% 表面积偏差门禁** 验收。

```python
# mesh2step/reconstructors/helical_pipe.py (_taubin_smooth_polyline 无收缩平滑)
for _ in range(iterations):
    for factor in (lam, mu):  # lam=0.33, mu=-0.34
        lap = 0.5 * (pts[:-2] + pts[2:]) - pts[1:-1]
        pts[1:-1] = pts[1:-1] + factor * lap
```

### 7.3 弯头（`mesh2step/reconstructors/torus_elbow.py`）

- **入口函数**：`try_build_torus_elbow_faces`
- **原理**：
  1. 检测 2 个等半径圆形端环（偏差 $\le 12\%$），确定沿管路流动方向一致的端面法向 $\mathbf{n}_0, \mathbf{n}_1$，要求弯曲角 $\beta \in [15^\circ, 175^\circ]$。
  2. 环轴为 $\mathbf{z} = \text{normalize}(\mathbf{n}_0 \times \mathbf{n}_1)$，求解两端口径向线交点得到圆环中心 $\mathbf{c}$ 与主弯曲半径 $R$。
  3. 计算网格顶点到理论圆环面的 RMS 误差验证贴合度后，直接构造 `Geom_ToroidalSurface` 并按 $[0, \beta] \times [0, 2\pi]$ 参数域裁剪为精确弯头面。

### 7.4 相交圆柱（三通 / 交叉管）

- **代码位置**：`mesh2step/reconstructors/intersecting_cylinders.py`（`analyze_intersecting_cylinders`、`try_build_intersecting_cylinder_faces`）与 `mesh2step/reconstructors/brep_builder.py`（`_try_build_intersecting_cylinder_solid`）
- **单区域曲面重建（`intersecting_cylinders.py`）**：
  1. 针对含 $\ge 3$ 个边界环的复合管件区域，利用面法向对叉积聚类识别 2–3 条正交/斜交轴线。
  2. 对每条轴线执行两轮 Kåsa 圆拟合确定精确半径与轴向跨度。
  3. 用 `BRepPrimAPI_MakeCylinder` 构造各分支实心圆柱，经 `BRepAlgoAPI_Fuse`（`SetFuzzyValue(1e-4)`）求布尔并，提取并集上的 `GeomAbs_Cylinder` 柱面壁，通过 8% 面积门禁与包围盒验证后返回。
- **整实体布尔捷径（`brep_builder._try_build_intersecting_cylinder_solid`）**：
  - 在 B-Rep 实体装配前，若检测到全模型由 2–6 支非共轴圆柱及其垂直端盖平面构成（无杂项曲面），直接将未封口的内交端沿轴线延伸至另一分支轴线的最近交点 $t_{\text{cross}}$（避免相切布尔退化），构造完整圆柱实体并用 `BRepAlgoAPI_Fuse` 逐支融合，经 `BRepCheck_Analyzer`、实体拓扑检查与 8% 总表面积门禁后直接输出水密实体。

### 7.5 倒角/圆角条带（`mesh2step/reconstructors/fillet_handler.py`）

- **入口函数**：`detect_fillet_strips`、`apply_fillets_to_solid`
- **原理**：
  1. **圆角条带识别（`detect_fillet_strips`）**：筛选满足 $0.2\ \text{mm} \le R \le \text{fillet\_max\_radius\_mm}$（默认 `8.0 mm`）、周向张角 $\in [25^\circ, 135^\circ]$ 且在 RAG 中与 2 个相切平面相邻的圆柱区域作为倒圆候选。
  2. **去圆角—尖锐实体重建—真倒圆**：在 `reconstruct_brep` 中先跳过圆角区域，调用 `_snap_vertices_for_fillet_strip` 将边界顶点吸附回两相邻平面的理论交线，构建锐边母体 `sharp_solid`；随后 `apply_fillets_to_solid` 遍历流形双面边，使用 `BRepExtrema_DistShapeShape` 将每条候选圆角匹配到对应的锐边，调用 `BRepFilletAPI_MakeFillet` 优先批量倒圆，失败时回退至逐边顺序倒圆。若任意环节校验失败，安全回退到直接解析面重建。

### 7.6 特征面重建器集合（`mesh2step/reconstructors/feature_surfaces.py`）

针对无法归类为标准五大解析基元的规则过渡面，按几何复杂度依次尝试 6 类解析/参数特征面构建器：

| 函数名 | 适用几何特征 | 核心 OCCT 构造方式 |
| :--- | :--- | :--- |
| `_try_build_bilinear_quad_face` | 2 个三角形组成的空间四边形片 | 提取 4 顶点对边直线，调用 `BRepFill.Face` 生成双线性直纹面 |
| `_try_build_ruled_ribbon_faces` | 4 角点窄长直纹条带 | 将两条长侧边拟合为 `GeomAPI_PointsToBSpline`，调用 `BRepFill.Face` 连结 |
| `_try_build_4sided_loft_face` | 4 角点双曲/扭曲四边补片 | 优先 `BRepFill.Face`，或按 3 截面调用 `BRepOffsetAPI_ThruSections` 放样 |
| `_try_build_multi_section_loft_faces` | 异形/变截面闭合壳体 | 沿主轴切分 7 个等距截面，周向等角度重采样为闭合 B 样条线框，调用 `BRepOffsetAPI_ThruSections` |
| `_try_build_extrusion_faces` | 沿定方向拉伸的棱柱/异形侧壁 | 检测所有面法向与拉伸轴正交，提取底轮廓并调用 `BRepPrimAPI_MakePrism` 拉伸 |
| `_try_build_swept_pipe_faces` | 倒角环、多边形管或变径弯曲管 | 基于 BFS 环提取脊线：2 环短倒角与多边形截面走 `ThruSections`；长定径管走 `BRepOffsetAPI_MakePipe`；变径管走多截面 `ThruSections` |

当上述所有特征面与自由曲面均不适用时，`_build_faceted_brep_faces` 提供最终多面体面片构建：若区域三角面过多，先调用 `_simplify_region_tris_vertex_cluster` 做空间网格顶点聚类降面，再用 `BRepBuilderAPI_MakePolygon` 构造平面三角面。

---

## 8. 自由曲面回退

### 8.1 有机曲面多片 B 样条重建（`mesh2step/reconstructors/organic_surface.py`）

- **入口函数**：`try_build_organic_bspline_faces`
- **原理**：针对雕塑、铸件、生物曲面等大跨度高曲率自由曲面，单张参数面易产生 UV 折叠或自交，算法采用“6D 聚类分片 + 共享接缝网络 + 边界加权 MLS 高度场 + 双三次 B 样条 + 面修复”五步流水线：

1. **6D Lloyd 聚类分片（`_lloyd_cluster_6d` & `_partition_organic_region`）**：
   - 将每个三角形映射至 6 维特征空间 $[\tilde{\mathbf{c}}_f,\ 1.85\,\mathbf{n}_f]$（归一化质心 + 加权法向），运行 Lloyd k-means 聚类。
   - **法向锥拆分**：若某子片内部存在法向点积 $< 0.34$（张角过大，无法无折返投影到单一高度场基准面），递归细分该子片。
   - **2 轮多数投票边界平滑**：对子片边界三角形执行 2 轮邻域标签多数投票，消除锯齿状锯切边界。
2. **共享 $C^2$ 接缝网络（`_build_shared_seam_network`）**：提取子片之间的共享边界链，对每条内部接缝拟合统一的 $C^2$ 3D B 样条曲线；为避免 OCCT 在同一曲线上共享底层 `TopoDS_Edge` 引发跨面 p-curve 污染，为相邻两补片分别包装独立的 `TopoDS_Edge` 实例。
3. **边界加权 MLS 高度场拟合（`_fit_mls_height_grid`）**：
   - 为每个子片构建局部 PCA 坐标系 $(u, v, w)$ 与外扩 UV 规则采样网格。
   - 在每个网格节点 $(u_q, v_q)$ 上采用高斯核移动最小二乘（MLS）拟合高度 $w(u, v)$：对内部区域采用二阶多项式 + Tikhonov 正则化以保持曲率光滑；对紧邻接缝边界的采样点赋予 **6 倍权重** 并采用局部线性回归，确保补片边缘紧贴共享接缝。
4. **双三次 B 样条补片与裁剪（`_fit_patch_bspline_face`）**：将 MLS 高度网格传给 `GeomAPI_PointsToBSplineSurface(3, 3, GeomAbs_C2)` 构造光滑双三次 B 样条曲面，并以子片外环线框裁剪成 `TopoDS_Face`。
5. **多级修复与验收（`_heal_and_validate_face`）**：执行 `ShapeFix_Face`（方向、线框、接缝、缺失 3D/2D 曲线修复）与 `BRepCheck_Analyzer` 校验；所有有效子片覆盖面积之和需达到原区域面积的 **$\ge 70\%$** 方可整体接收。

### 8.2 薄板样条自由曲面（`mesh2step/reconstructors/freeform.py`）

- **入口函数**：`build_freeform_plate_face`
- **原理**：面向中小规模、单值或浅凹陷的局部自由曲面，基于 OpenCascade 的薄板能量最小化曲面 `GeomPlate_BuildPlateSurface(Degree=2, NbPtsOnCur=10, NbIter=2)`：
  1. **几何退化前置守卫**：对区域顶点做 SVD，若最小奇异值与最大奇异值之比 $s_2 / s_0 > 0.35$（深度 3D 包裹形，非浅曲面）或接近共线，直接拒绝以免 `GeomPlate` 发散。
  2. **空间去重约束采样**：在边界线框与内部点上经空间网格去重后抽取不超过 48 个 $G^0$ 点/曲线约束，加入 `GeomPlate_BuildPlateSurface` 求解。
  3. **B 样条逼近与修复**：调用 `GeomPlate_MakeApprox` 将隐式板面逼近为标准 `Geom_BSplineSurface`，用边界线框裁剪后经 `ShapeFix_Face` 与 `ShapeFix_Shape` 修复返回。

---

## 9. 装配、组件实例化与注册器管线

### 9.1 重建器注册与门禁管线（`mesh2step/reconstructors/base.py`）

`FeatureReconstructor` 定义统一协议，`ReconstructorRegistry` 维护有序重建器列表，`ReconstructorPipeline` 依次调度各重建器并对产出的每个面执行 `_gate_faces` 统一门禁：
- **包围盒膨胀拦截**：检查面的 `Bnd_Box` 是否严重超出源区域点云包围盒。
- **拓扑修复与有效性验证**：运行 `ShapeFix_Face` 与 `BRepCheck_Analyzer`。
- **闭合圆柱接缝守卫**：确保全圆周圆柱面至少包含 3 条边（含 seam edge），防止退化单边面在下游 CAD 中报错。

### 9.2 实体缝合与并行装配（`mesh2step/reconstructors/solid_assembler.py`）

- **单组件缝合（`_assemble_single_component`）**：
  1. `_build_tolerance_ladder` 依据模型尺度与 `sewing_tolerance_mm` 生成自适应缝合容差阶梯。
  2. 调用 `BRepBuilderAPI_Sewing` 缝合面片；当面数 $\le 80$ 且开启 `unify_same_domain` 时，运行 `ShapeUpgrade_UnifySameDomain` 合并冗余同域邻面。
  3. 通过 `_promote_shell_to_solid` 将闭合 `TopoDS_Shell` 升级为 `TopoDS_Solid`，调用 `BRepLib.OrientClosedSolid_s` 与 `ShapeFix_Solid` 保证实体外法向与拓扑合法。
- **多组件并行装配（`assemble_components_detailed` / `assemble_components_parallel`）**：对拆分后的多体组件逐一或多线程组装，汇总每个组件的语义名、类别与有效状态。

### 9.3 多体拆分与同构组件实例化

- **多体装配管线（`mesh2step/reconstructors/multi_body.py`）**：
  - `split_and_reconstruct_assembly` 先用 `trimesh.split` 将非连通网格拆分为独立实体子网格；当启用实例化去重时，调用 `find_mesh_component_instances` 识别几何完全一致的重复件（如螺栓、支架、叶片），仅对每个原型重建一次 B-Rep，其余实例直接通过 `BRepBuilderAPI_Transform` 复制变换，显著缩短耗时并保持 STEP 装配树中的共享实例结构。
  - 同时提供向量化加速评估函数 `fast_brep_deviation_kdtree`：对 B-Rep 离散三角化后，利用 `cKDTree` 与向量化 Voronoi 点到三角形精确距离 `_point_to_triangles_dist_vec` 计算整体偏差。
- **网格级刚体实例匹配（`mesh2step/reconstructors/mesh_instancer.py`）**：
  1. **三角化无关的表面二阶矩 PCA（`_compute_surface_pca`）**：基于三角形面积与精确积分惯性张量计算质心与主轴（不依赖网格细分密度），对特征值退化平面辅以 2D 最小面积外接矩形（OBB）定轴。
  2. **候选刚体变换生成（`_generate_candidate_transforms`）**：根据主轴特征值重数，分别生成 4 种右手符号组合、24 种八面体排列（三轴简并）或轴对称滚转角候选。
  3. **Kabsch SVD ICP 精配准（`_kabsch_refine`）**：迭代最近点匹配并用 Kabsch SVD 求解最优旋转 $R \in SO(3)$ 与平移 $\mathbf{t}$。
  4. **双向 Hausdorff 误差校验（`_verify_bidirectional_error`）**：用 `cKDTree` 验证 $A \to B$ 与 $B \to A$ 双向偏差均满足容差，确保严格几何同构。
- **组件语义命名与 B-Rep 级分组（`mesh2step/reconstructors/component_analyzer.py`）**：
  - `infer_component_semantics` 根据组件基元构成、长宽比与特征给出中文语义类别与名称（如圆柱轴、法兰盘、板件等）。
  - `group_identical_components` 利用 `_principal_frame`、`_candidate_transforms` 与 `cKDTree` 在 B-Rep/网格层面对齐并归组同构零件，供 XDE STEP 装配导出复用原型。

---

## 10. B-Rep 构建与偏差评估

### 10.1 主重建器调度（`mesh2step/reconstructors/brep_builder.py`）

`reconstruct_brep` 执行完整的区域到实体重建流程：

1. **边界顶点精化**：调用 `_refine_boundary_vertices` 将共享边界顶点向相邻解析曲面的交线/交点收敛（最大位移受 `vertex_snap_max_mm=0.5` 限制）。
2. **圆角剥离优先通道**：当 `enable_fillet_stripping=True`、`not safe_mode` 且存在 `rag` 时，先尝试 `detect_fillet_strips` $\rightarrow$ 锐边母体 $\rightarrow$ `apply_fillets_to_solid`；有效则直接返回。
3. **标准逐区构建（`_build_solid_from_regions`）**：
   - 先检测是否可走 `_try_build_intersecting_cylinder_solid` 布尔并捷径。
   - 否则遍历每个区域：对通过 `_is_analytic_fit_trustworthy` 校验的解析基元调用 `analytic_faces.py` 构建解析面；对 `FREEFORM` 或解析构建失败的区域，依次触发专用特征重建器、有机 B 样条、`GeomPlate`，最终兜底至 `_build_faceted_brep_faces`。
   - 所有面片经 `BRepBuilderAPI_Sewing` 缝合并尝试封装为 `TopoDS_Solid`。
4. **偏差评估自适应路由**：当 `len(regions) > 40` 或 `len(mesh.vertices) > 3000` 时，自动调用 `fast_brep_deviation_kdtree`；否则调用 `evaluate_brep_deviation`。

### 10.2 解析面构建与 UV 裁剪（`mesh2step/reconstructors/analytic_faces.py`）

- **平面（`_build_plane_face`）**：将外环与内孔环投影到平面 2D 坐标系，优先检测精确圆环与 Halir-Flusser 椭圆（`fit_2d_ellipse_check`），用 `gp_Circ` / `gp_Elips` / 直线段构建 3D 线框并生成裁剪平面。
- **圆柱与圆锥（`_build_cylinder_face`、`_build_cone_face`、`_build_uv_trimmed_face`）**：
  - 全圆周直切端面直接按参数范围 $[0, 2\pi] \times [v_{\min}, v_{\max}]$ 构造；若存在斜切、开槽或局部柱/锥片，进入 `_build_uv_trimmed_face`：
  - 将边界顶点映射至 $(u, v)$ 参数域，其中 $u = \text{unwrap}(\operatorname{atan2}(\mathbf{r}\cdot\mathbf{y}, \mathbf{r}\cdot\mathbf{x}))$，$v = (\mathbf{r}\cdot\mathbf{z}) / \cos\alpha$（圆柱 $\cos\alpha=1$）。
  - 剔除转角 $\le 5^\circ$ 的共线冗余 UV 点（使轴向母线与圆弧简化为单段 2D 直线 `Geom2d_Line`），以 `Geom2d_TrimmedCurve` 构造 p-curve 边并调用 `build_curves_3d` 生成对应 3D 边，最后经 `ShapeFix_Face` 修正朝向。
- **球面（`_build_sphere_face`）**：无边界环时直接生成完整球面；有边界环时将极轴对齐至球冠对称轴，若周向存在 $\ge 45^\circ$ 缺口（非 $360^\circ$ 局部球片）则主动抛错交由边界精确回退，避免膨胀成整球；双波浪边界时调用 `_build_full_rev_wavy_face` 裁剪。
- **圆环（`_build_torus_face`）**：无边界环时生成完整圆环面；有边界环时通过排序 $u$ 角并定位最大角度间隙，计算连续的主圆弧跨度 $[u_{\text{start}}, u_{\text{start}} + u_{\text{span}}]$ 裁剪。
- **偏差评估（`evaluate_brep_deviation`）**：对小面数解析体（面数 $\le 18$ 且 B 样条面 $< 4$）使用精确 OCCT `BRepExtrema_DistShapeShape` 逐采样点求距；超过阈值时自动切换为 `fast_brep_deviation_kdtree`（速度提升 10–100 倍，误差 $< 0.01\ \text{mm}$）。

---

## 11. STEP 导出（单实体与 XDE 彩色装配）

### 11.1 形状清洗与导出分发（`mesh2step/export/step_exporter.py`）

- **入口函数**：`export_step`（支持 `AP214` / `AP203` / `AP242DIS` 与三种导出风格：`single_solid`、`split_bodies`、`editable_regions`）。
- **导出前清洗（`_sanitize_shape_for_step`）**：
  - 面数 $> 400$ 时启用快速通道（跳过耗时的全局 `BRepCheck_Analyzer`，避免超大装配卡死）。
  - 常规规模下逐体/逐面检查有效性，对异常面尝试 `ShapeFix_Shape` 修复，剔除不可修复的退化几何。
- **可编辑区域 XDE 分解（`_decompose_shape_to_editable_xde_specs`）**：在 `editable_regions` 模式下，将单体按面类型拆分为可单独编辑的 XDE 子节点（上限 160 个独立面 + 40 个平面组）。
- **Windows Unicode 路径安全**：所有 STEP 读写均通过 `ascii_temp_write_path` / `ascii_temp_read_path` 经临时 ASCII 路径中转后再原子移动，彻底规避 OCCT C++ 层在中文路径下的文件打开失败问题。

### 11.2 XDE/XCAF 装配、名称与颜色写入（`mesh2step/export/xde_step_writer.py`）

- **入口函数**：`export_xde_step`
- **原理**：
  1. 初始化 `XCAFApp_Application` 并创建 `TDocStd_Document("MDTV-XCAF")` 文档，获取 `ShapeTool` 与 `ColorTool`。
  2. 为装配根节点与每个零件节点通过 `TDataStd_Name` 写入 UTF-8 / ASCII 零件名称，并依据组件语义类别从 `CATEGORY_COLORS` 映射 RGB 颜色（`XCAFDoc_ColorSurf` / `XCAFDoc_ColorGen`）。
  3. **共享原型实例化**：对具有相同 `prototype_id` 的同构零件，仅注册一次原型形状，其余实例通过 `ShapeTool.AddComponent(root_label, proto_label, TopLoc_Location(trsf))` 挂载变换矩阵，使下游 CAD（SolidWorks / Inventor / FreeCAD）打开时直接呈现轻量化装配层级。
  4. 调用 `STEPCAFControl_Writer` 开启名称与颜色模式（`SetNameMode(True)`、`SetColorMode(True)`）输出标准 STEP 文件。

---

## 12. 质量评估与 STEP 回读对比

### 12.1 重建 QA 报告（`mesh2step/export/qa_report.py`）

- **入口函数**：`export_qa_report_html`
- 生成自包含单文件 HTML 质量报告，包含：重建汇总 KPI（有效状态、实体标志、体积、RMS/Max/P50/P95/P99 偏差）、误差直方图与累积分布函数（CDF）图（优先使用 `matplotlib` Agg 后端渲染 Base64 PNG；无 `matplotlib` 时无缝降级至纯 Python 标准库零依赖 PNG 渲染器），以及逐区域基元类型、面积与拟合误差明细表。

### 12.2 STEP 回读 tessellate 对比与 SVG 直方图

- **STEP 回读与对比（`mesh2step/io/step_loader.py` `load_step_for_comparison`）**：
  1. 使用 `STEPControl_Reader` 真实回读已落盘的 `.step` 文件，统计 `SOLID` / `SHELL` / `FACE` 数量与体积（面数 $> 400$ 跳过全量 `BRepCheck_Analyzer`，面数 $> 1500$ 跳过体积积分以防卡顿）。
  2. **自适应三角化（`_tessellate_shape`）**：按模型对角线 `diag` 与面数动态缩放 `BRepMesh_IncrementalMesh` 的线性偏转（面数 $> 500$ 时 `max(0.25, diag * 0.0025)`，否则 `max(0.02, diag * 0.0006)`），防止十米级大装配在离散化阶段冻结内存。
  3. **精确点到三角面偏差**：将回读网格每个三角形的质心与 3 个顶点（共 $4 M_{\text{tri}}$ 个点）建入 `cKDTree`（防止超大平面板件角点漏检），查询原始网格顶点最近的 $k$ 个候选三角形并用 `_point_to_triangles_dist_vec` 计算精确欧氏距离，输出 `rms_mm`、`mean_mm`、`p95_mm`、`max_mm` 及体积相对误差 `volume_err_pct`。
- **对比报告与直方图 SVG（`mesh2step/export/compare_report.py`）**：
  - `export_step_compare_html` 生成带偏差等级 KPI、分位数表、公差达标率表与内联矢量误差直方图的 HTML 报告。
  - `_build_histogram_svg` 对极端长尾误差执行 P99 截断分箱，直接输出纯文本内联 `<svg>` 直方图，无需任何外部前端依赖。

---

## 13. 崩溃韧性：三级降级子进程隔离

- **代码位置**：`mesh2step/safe_worker.py`（`_run_with_3tier_fallback`、`_spawn_worker_once`、`safe_reconstruct_from_state`、`safe_reconstruct_to_step`、`safe_reconstruct_assembly_to_step`）

OpenCascade 底层 C++ 内核在处理极端退化、自交或非流形网格时可能触发原生段错误（`SIGSEGV` / Windows `0xC0000005`），无法被 Python `try/except` 捕获。`safe_worker.py` 将所有重度 OCCT 几何运算隔离到独立子进程（`python -m mesh2step.safe_worker`）中运行，并在父进程中实现三级自动降级：

```mermaid
flowchart LR
    S["父进程请求重建"] --> T1["Tier 1: normal 模式<br/>完整解析/特征/倒圆/自由曲面"]
    T1 -->|"成功且 STEP 有效"| OK["返回结果"]
    T1 -->|"C++ 崩溃 / 超时 / 异常"| T2["Tier 2: safe 模式<br/>safe_mode=True, 关闭自由曲面与倒圆"]
    T2 -->|"成功且 STEP 有效"| OK
    T2 -->|"C++ 崩溃 / 超时 / 异常"| T3["Tier 3: ultra_safe 模式<br/>零缝合纯三角面 Compound (≤3000面)"]
    T3 -->|"成功"| OK
    T3 -->|"全部失败"| ERR["写入 mesh2step_crash.log 并上抛诊断"]
```

- **实时进度与取消/超时控制（`_spawn_worker_once`）**：子进程通过标准输出按行回传 `__M2S_PROG__:<pct>:<msg>` 协议帧驱动前端进度条；父进程监控 `cancel_event` 与单级超时，触发时强制终止整个进程树（Windows 使用 `taskkill /F /T`，POSIX 使用进程组信号），并将崩溃退出码与 stderr 堆栈持久化至 `mesh2step_crash.log`。

---

## 14. 已知限制与回退路径

### 14.1 解析拟合不可信判据与逐级降级链

在 `mesh2step/reconstructors/analytic_faces.py` 的 `_is_analytic_fit_trustworthy` 中，每个解析拟合在构建曲面之前必须通过严格可信度校验：
- **圆环（`TORUS`）**：允许低多边形管道的弦高误差（8–12 边形截面约 3–4%），要求 $r_{\min} > 10^{-3}\ \text{mm}$ 且 $\text{RMS} \le \max(8 \cdot \text{rms\_threshold\_mm},\ \min(1.0,\ 0.045\, r_{\min}))$。
- **其他解析基元**：要求 $\text{RMS} \le \max(5 \cdot \text{rms\_threshold\_mm},\ 0.35\ \text{mm})$；对圆柱和球面额外要求 $R > 10^{-3}\ \text{mm}$ 且 $\text{RMS} \le 0.03 R$。
- **空间包围盒守卫（`_face_within_region_bbox`）**：任何生成的 OCCT 面若其 `Bnd_Box` 超出源区域点云包围盒允许外扩裕度，立即判定退化并丢弃。

当某区域解析拟合不可信或解析面构建/校验失败时，触发如下逐级降级链：

```mermaid
flowchart TD
    R["区域待构建"] --> A{"解析基元可信且<br/>面构建/包围盒校验通过?"}
    A -->|"是"| DONE["加入解析 TopoDS_Face"]
    A -->|"否"| B["尝试专用特征重建器<br/>旋转体 / 螺旋管 / 弯头 / 交叉柱 / 直纹 / 放样 / 拉伸 / 扫掠"]
    B -->|"通过 _gate_faces"| DONE
    B -->|"失败且非 safe_mode"| C["自由曲面回退<br/>organic_surface (6D+MLS+B样条) / freeform (GeomPlate)"]
    C -->|"通过校验与面积门禁"| DONE
    C -->|"失败或处于 safe_mode"| D["多面体兜底<br/>_build_faceted_brep_faces (顶点聚类简化 + 平面三角面)"]
    D -->|"缝合失败或子进程 C++ 崩溃"| E["Tier 3 超安全模式<br/>build_ultra_safe_faceted_shape (零缝合 ≤3000 三角面 Compound)"]
```

### 14.2 工程边界与已知限制

1. **Faceted 兜底与非水密降级**：当局部网格存在严重自交、非流形边或开放边界导致无法缝合为闭合壳体时，`reconstruct_brep` 会保留有效 `TopoDS_Shell` / `TopoDS_Compound` 并标记 `is_solid=False`，不强行产出非法实体。
2. **超安全模式（Tier 3 `build_ultra_safe_faceted_shape`）**：仅执行纯顶点聚类简化（默认上限 `max_tris=3000`）与 `BRepBuilderAPI_MakePolygon` 逐面装入 `TopoDS_Compound`，**零缝合、零 `ShapeFix`**，确保任何极端破损网格均可导出可打开的 STEP，代价是输出为离散三角曲面而非参数化解析实体。
3. **大规模网格的性能保护阈值**：
   - 孔洞修补仅对 `faces <= 20000` 且单孔环顶点数 `<= 64` 生效。
   - 相切平面/圆柱拆分在 `len(regions) <= 80` 且未开启去噪时触发；复合曲面拆分在 `len(regions) <= 150` 时触发。
   - `ShapeUpgrade_UnifySameDomain` 仅在面数 `<= 80` 时运行；STEP 导出清洗与回读对比在面数 `> 400` 时跳过全量 `BRepCheck_Analyzer`，在面数 `> 1500` 时跳过体积积分。
4. **倒圆重建模限制**：`detect_fillet_strips` 仅处理半径在 $[0.2, 8.0]\ \text{mm}$、张角 $[25^\circ, 135^\circ]$ 且夹在两个相切平面之间的定半径圆柱圆角；变半径圆角与曲面间复杂倒圆直接走解析/特征/自由曲面通道。

---

## 15. 算法总表（算法 × 代码位置 × 处理几何情况）

| 算法 / 模块 | 代码位置（文件 + 核心函数） | 处理的几何与工程情况 |
| :--- | :--- | :--- |
| 多格式加载与 3MF/FBX 桥接 | `mesh2step/io/mesh_loader.py` (`load_and_preprocess`, `_load_3mf_native`, `load_mesh_with_fbx_bridge`), `mesh2step/io/fbx_loader.py` (`load_fbx_native`) | STL/OBJ/PLY/OFF/GLTF、带单位与组件引用的 3MF、Binary/ASCII FBX 网格标准化与法向/绕序修复 |
| 孔洞修补、去尖刺与双边去噪 | `mesh2step/io/denoising.py` (`fill_mesh_holes`, `remove_outlier_spikes`, `bilateral_denoise_mesh`) | 开放网格小孔封口（≤64 边）、扫描毛刺尖刺剔除、保锐边双边法向滤波与顶点平滑 |
| 三阶段区域生长与边界提取 | `mesh2step/geometry/segmentation.py` (`_build_face_graph`, `_is_locally_planar`, `segment_mesh`, `extract_boundary_loops`) | 锐边/平滑边分离、严格平面与平滑曲面聚类、微碎片吸收、含捏合顶点的内外边界环提取 |
| 五类解析基元拟合与共面合并 | `mesh2step/geometry/fitting.py` (`_fit_plane`, `_fit_sphere`, `_fit_cylinder`, `_fit_cone`, `_fit_torus`, `_normal_rms_deg`, `fit_region_primitive`, `merge_coplanar_regions`) | 平面/球/圆柱/圆锥/圆环参数估计（SVD、Kåsa 圆、LM/TRF）、法向 RMS 筛选与相邻共面合并 |
| 全局几何正则化 | `mesh2step/geometry/regularization.py` (`regularize_primitives`, `_reproject_fit_with_direction`) | 平行、正交、世界轴、共轴与共面设计意图对齐及 RMS 劣化自动回滚 |
| 复合拓扑拆分与曲面求交 | `mesh2step/geometry/complex_topology.py` (`split_tangent_plane_cylinder_regions`, `split_compound_curved_regions`, `fit_2d_ellipse_check`, `_try_intss_intersection_edge`, `build_smooth_3d_intersection_edge`) | $G^1$ 相切平面/圆柱拆分、共轴多段带拆分、相交柱拆分、平面椭圆孔拟合、解析与光滑 3D 交线 |
| 旋转体特征重建 | `mesh2step/reconstructors/revolved.py` (`try_build_revolved_faces`, `_group_height_rings`) | 同轴双圆环边界的任意轮廓 $360^\circ$ 回转体（如瓶身、轴套、阶梯回转件） |
| 螺旋管特征重建 | `mesh2step/reconstructors/helical_pipe.py` (`try_build_helical_pipe_faces`, `_extract_bfs_spine`, `_taubin_smooth_polyline`) | 弹簧、盘管与长弯曲等径圆管（BFS 脊线 + Taubin 无收缩平滑 + 校正 Frenet 扫掠） |
| 弯头特征重建 | `mesh2step/reconstructors/torus_elbow.py` (`try_build_torus_elbow_faces`) | 弯曲角 $15^\circ\text{--}175^\circ$ 的圆管弯头，直接构建精确圆环面 |
| 相交圆柱（三通/交叉管）重建 | `mesh2step/reconstructors/intersecting_cylinders.py` (`analyze_intersecting_cylinders`, `try_build_intersecting_cylinder_faces`), `mesh2step/reconstructors/brep_builder.py` (`_try_build_intersecting_cylinder_solid`) | 2–6 支非共轴相交圆柱与端盖组成的管件/三通，经 `BRepAlgoAPI_Fuse` 生成精确相贯实体 |
| 圆角条带剥离与真倒圆 | `mesh2step/reconstructors/fillet_handler.py` (`detect_fillet_strips`, `apply_fillets_to_solid`) | 夹在两平面间的定半径圆柱圆角（$0.2\text{--}8.0\ \text{mm}$），先建锐边实体再 `BRepFilletAPI_MakeFillet` |
| 通用特征面重建器 | `mesh2step/reconstructors/feature_surfaces.py` (`_try_build_bilinear_quad_face`, `_try_build_ruled_ribbon_faces`, `_try_build_4sided_loft_face`, `_try_build_multi_section_loft_faces`, `_try_build_extrusion_faces`, `_try_build_swept_pipe_faces`, `_build_faceted_brep_faces`) | 双线性四边形、直纹条带、4 边/多截面放样、定方向拉伸、变径/异形扫掠管及降面多面体兜底 |
| 有机曲面多片 B 样条重建 | `mesh2step/reconstructors/organic_surface.py` (`try_build_organic_bspline_faces`, `_lloyd_cluster_6d`, `_fit_mls_height_grid`, `_build_shared_seam_network`, `_fit_patch_bspline_face`, `_heal_and_validate_face`) | 大跨度高曲率有机/铸件自由曲面（6D 聚类分片 + 共享 $C^2$ 接缝 + MLS 高度场 + 双三次 B 样条） |
| 薄板自由曲面重建 | `mesh2step/reconstructors/freeform.py` (`build_freeform_plate_face`) | 浅凹陷/局部变形自由曲面（`GeomPlate_BuildPlateSurface` + `GeomPlate_MakeApprox`） |
| 解析面与 UV 裁剪构建 | `mesh2step/reconstructors/analytic_faces.py` (`_refine_boundary_vertices`, `_build_plane_face`, `_build_cylinder_face`, `_build_cone_face`, `_build_sphere_face`, `_build_torus_face`, `_build_uv_trimmed_face`, `evaluate_brep_deviation`) | 五类解析面生成、斜切/局部柱锥 UV 裁剪、边界顶点精化及混合精度偏差评估 |
| B-Rep 总控与实体缝合装配 | `mesh2step/reconstructors/brep_builder.py` (`reconstruct_brep`, `build_ultra_safe_faceted_shape`), `mesh2step/reconstructors/solid_assembler.py` (`_assemble_single_component`, `assemble_components_parallel`), `mesh2step/reconstructors/base.py` (`ReconstructorPipeline`) | 统一注册器调度、几何门禁、多级容差缝合、实体封装与 Tier-3 零缝合极简兜底 |
| 多体拆分与同构组件实例化 | `mesh2step/reconstructors/multi_body.py` (`split_and_reconstruct_assembly`, `fast_brep_deviation_kdtree`), `mesh2step/reconstructors/mesh_instancer.py` (`find_mesh_component_instances`, `_compute_surface_pca`, `_kabsch_refine`), `mesh2step/reconstructors/component_analyzer.py` (`infer_component_semantics`, `group_identical_components`, `_candidate_transforms`) | 非连通多体装配拆分、面积积分 PCA + Kabsch ICP 同构件去重实例化与语义命名分组 |
| STEP / XDE 装配导出 | `mesh2step/export/step_exporter.py` (`export_step`, `_sanitize_shape_for_step`, `_decompose_shape_to_editable_xde_specs`), `mesh2step/export/xde_step_writer.py` (`export_xde_step`) | AP214/AP203/AP242 导出、超大规模快速清洗、XCAF 颜色/名称/共享原型装配树写入与中文路径中转 |
| QA 评估与 STEP 回读对比 | `mesh2step/export/qa_report.py` (`export_qa_report_html`), `mesh2step/export/compare_report.py` (`export_step_compare_html`, `_build_histogram_svg`), `mesh2step/io/step_loader.py` (`load_step_for_comparison`) | 重建误差统计与分布图、STEP 实盘回读自适应离散化与原始网格 KDTree 逐面偏差对比 |
| 三级降级子进程崩溃隔离 | `mesh2step/safe_worker.py` (`_run_with_3tier_fallback`, `_spawn_worker_once`, `safe_reconstruct_to_step`, `safe_reconstruct_assembly_to_step`) | 隔离 OCCT C++ 原生段错误/超时，按 `normal -> safe -> ultra_safe` 自动降级确保可用交付 |

---

## 16. v3.10.0 性能与并行架构原理

本节补充 v3.10.0 引入的冷启动优化、纯 NumPy STL 解析、解析雅可比拟合、稠密网格加速、平面边界线批量化、偏差评估复用与常驻隔离进程池的设计原理。相关实现位于 `mesh2step/io/mesh_loader.py`、`mesh2step/geometry/fitting.py`、`mesh2step/geometry/segmentation.py`、`mesh2step/reconstructors/analytic_faces.py`、`mesh2step/export/__init__.py`、`mesh2step/io/__init__.py`、`mesh2step/geometry/__init__.py`、`mesh2step/reconstructors/__init__.py`、`mesh2step/pipeline.py`、`mesh2step/cli.py` 与 `mesh2step/safe_worker.py`。

### 16.1 惰性导入与冷启动（PEP 562）

传统包 `__init__.py` 在导入父包时立即导入所有子模块，形成重依赖链：

```text
pipeline -> export.__init__ -> compare_report -> io.__init__ -> denoising -> trimesh -> scipy
```

结果是小文件转换的冷启动中，Python 进程与依赖导入（约 2.2 s）远大于实际几何计算（数十毫秒）。

v3.10.0 采用两层解耦：

1. 四个包（`export`、`io`、`geometry`、`reconstructors`）在 `__init__.py` 中用 `_LAZY_EXPORTS: dict[name -> (submodule, attr)]` + PEP 562 `__getattr__` 惰性解析导出属性，并保留 `__all__` 与 `__dir__` 兼容静态检查与 `from pkg import name` 语法。
2. `mesh2step.pipeline.convert_mesh_to_step` 内部才导入 `occ_compat`、`step_exporter`、`fitting`、`regularization`、`segmentation`、`mesh_loader` 与 `brep_builder`；`fitting.py` 中 `scipy.optimize.least_squares`、`mesh_loader.py` 中 `trimesh` 与去噪模块均在调用点延迟导入。

PyInstaller 静态分析无法发现函数体内的惰性导入，因此 `packaging/mesh2step.spec` 的 `hiddenimports` 显式列出全部惰性子模块，确保冻结版不丢模块。

### 16.2 纯 NumPy STL 解析与拓扑重建

`mesh2step/io/mesh_loader.py::_parse_stl_triangles_fast` 与 `_build_meshdata_from_triangles_fast` 在不导入 `trimesh` 的前提下完成 STL 到 `MeshData` 的转换：

1. **格式识别**：文件前 5 字节为 `solid` 且前 1 KB 同时出现 `facet`/`vertex` 视为 ASCII；否则按 Binary STL 结构解析：80 字节头 + 小端 `uint32` 三角形数 $N$ + $N \times 50$ 字节记录，字节数必须严格满足 $84 + 50N$，否则回退。
2. **ASCII 解析**：正则匹配全部 `vertex x y z` 三元组，数量须为 3 的倍数并校验有限值。
3. **顶点焊接**：将顶点坐标按 $10^{-7}$ 量化取整得到格点，以结构化字节视图配合 `np.unique(..., return_index=True, return_inverse=True)` 合并重合顶点，并保持首次出现顺序，使结果与 `trimesh.merge_vertices()` 确定性一致。
4. **退化剔除**：叉积模长 $\|\mathbf{e}_1 \times \mathbf{e}_2\|/2 > 10^{-10}$ 才保留；随后压缩未被引用的顶点。
5. **半边拓扑与流形校验**：为每个有向半边 $(a,b)$ 计算无向键 $(min(a,b), max(a,b))$，按字典序排序后分组；每组计数 $>2$ 为非流形，直接回退 `trimesh`；计数为 1 表示边界边。
6. **绕序与法向**：若共享边的两个三角形方向标记相同，说明绕序不一致，回退 `trimesh.repair.fix_winding`；对水密网格计算有向体积
   $$V = \frac{1}{6}\sum_{f} \mathbf{v}_{f,0}\cdot(\mathbf{v}_{f,1}\times\mathbf{v}_{f,2}),$$
   当 $V<0$ 时交换面片两个顶点并翻转叉积，与 `trimesh.repair.fix_normals` 等价。
7. **回退条件**：非 STL 格式、去噪模式、开放网格且启用补洞、非流形/绕序冲突、解析异常或任何非有限值均返回 `None`，由 `load_and_preprocess` 回退到 `trimesh` 路径，保证行为兼容。

```mermaid
flowchart TD
    A["STL 字节流"] --> B{"ASCII?<br/>solid + facet/vertex"}
    B -->|"是"| C["正则提取 vertex 三元组"]
    B -->|"否"| D["Binary: 84 + 50N 字节校验"]
    D -->|"失败"| FB["回退 trimesh"]
    C -->|"非 3 倍数/非有限"| FB
    C --> E["量化 1e-7 焊接顶点 (首次出现顺序)"]
    D --> E
    E --> F["剔除退化面 + 压缩顶点"]
    F --> G["半边排序分组"]
    G -->|"非流形/绕序冲突"| FB
    G --> H["面邻接/二面角/锐边掩码"]
    H --> I["有向体积判断外法向"]
    I --> J["MeshData"]
```

### 16.3 解析雅可比最小二乘拟合

`mesh2step/geometry/fitting.py` 对球、圆柱、圆锥与圆环的 `least_squares` 数值差分提供解析雅可比 $J_{ij} = \partial r_i / \partial \theta_j$，避免每次迭代为 $p$ 个参数额外执行 $p$ 次残差采样。残差均基于点到基元表面的有符号/无符号距离：

- **球**：$r_i = \|\mathbf{p}_i - \mathbf{c}\| - R$，参数 $\theta=(\mathbf{c}, R)$：
  $$\frac{\partial r}{\partial \mathbf{c}}=-\frac{\mathbf{p}_i-\mathbf{c}}{\|\mathbf{p}_i-\mathbf{c}\|},\qquad \frac{\partial r}{\partial R}=-1.$$
- **圆柱**：设轴向单位向量 $\mathbf{a}$、轴上点 $\mathbf{o}$，令 $\mathbf{q}_i=\mathbf{p}_i-\mathbf{o}$，$\mathbf{q}_\perp=\mathbf{q}_i-(\mathbf{q}_i\cdot\mathbf{a})\mathbf{a}$，$r_i=\|\mathbf{q}_\perp\|-R$；$\partial r/\partial R=-1$，对中心与轴向采用链式法则解析求导。
- **圆锥**：$\mathbf{q}_h=\mathbf{q}_i\cdot\mathbf{a}$，$\rho=\|\mathbf{q}_i-\mathbf{q}_h\mathbf{a}\|$，有符号距离 $r_i=(\rho-(r_{\text{ref}}+h\tan\alpha))\cos\alpha$，分别对 $\mathbf{o}$、$\mathbf{a}$、$r_{\text{ref}}$、$\alpha$ 求导。
- **圆环**：设主半径 $R$、管半径 $r$，$\mathbf{q}=\mathbf{p}_i-\mathbf{c}$，$h=\mathbf{q}\cdot\mathbf{a}$，$r_r=\|\mathbf{q}-h\mathbf{a}\|$，$r_i=\sqrt{(r_r-R)^2+h^2}-r$，针对中心、轴向、$R$、$r$ 解析求导。

雅可比在开发期与数值差分对照验证：球 `1.52e-10`、圆柱 `5.68e-10`、圆锥 `1.72e-9`、圆环 `2.30e-9`，保证收敛路径与精度一致。

### 16.4 稠密网格分割与边界环加速

`mesh2step/geometry/segmentation.py` 的两项数值化优化：

1. **局部平面性预计算**：将面邻接与平滑/锐边属性向量化，预先计算每个面是否局部共面（存在平滑邻边且二面角小于平面阈值），减少 Pass-1 种子筛选的 Python 属性访问。
2. **稀疏图连通分量快路径**：对 $M\ge 500$ 的稠密网格，在确定候选区域后使用 `scipy.sparse.csr_matrix` 构造面邻接图并调用 `scipy.sparse.csgraph.connected_components`，以 C 实现批量求连通分量，替代大规模 Python BFS 队列，同时保持区域按面积排序的确定性。
3. **无捏点边界环快速追踪**：`extract_boundary_loops` 以排序后的无向半边键唯一性提取边界半边；当边界顶点出度均为 1 时走线性链路快路径，无需在每步反复构造 Python `set`/字典候选判断；仅出现捏合顶点（出度 $>1$）时回退到“最直前进方向”选择逻辑。

### 16.5 平面边界线批量化构造

`mesh2step/reconstructors/analytic_faces.py::_build_plane_wire` 在保留圆、椭圆、圆弧与 B-Spline 分支的前提下，对一般多边形边界做三项优化：

1. 用 NumPy 一次性计算相邻边向量、转角 $\theta_i=\arccos(\hat{\mathbf v}_{i-1}\cdot\hat{\mathbf v}_i)$，向量化识别转角 $>28^\circ$ 或相邻区域数 $\ge 3$ 的角点，替代逐点 Python 向量范数与点积循环。
2. 对全部线段均为折线的闭合多边形，直接使用 `BRepBuilderAPI_MakePolygon` 一次批量装入顶点并 `Close()` 生成闭合 `TopoDS_Wire`，避免逐段 `BRepBuilderAPI_MakeEdge` 与 `MakeWire.Add` 的对象与总线构建开销。
3. 仅当某段不共线或需要圆弧/B-Spline 拟合时回退原有逐段构造路径；圆弧拟合要求 $\ge 5$ 点且最大内部转角 $<28^\circ$，B-Spline 要求 $\ge 8$ 点且 $<20^\circ$，保持几何语义不变。

### 16.6 偏差评估的形状复用

`evaluate_brep_deviation` 对多面实体（$\ge 8$ 个面）在计算离散采样点到 B-Rep 的距离前只调用一次 `BRepExtrema_DistShapeShape.LoadS2(shape)` 缓存第二形状的拓扑结构，随后多次仅替换点顶点并复用已加载的 BVH/极值数据，避免每个采样点重复解析整个 `TopoDS_Shape` 拓扑树。

### 16.7 常驻隔离批处理进程池与线程安全模型

v3.10.0 将批处理从“每文件启动一个新 Python 子进程”改为“每 worker 一个常驻子进程 + JSONL 协议”：

```mermaid
flowchart LR
    CLI["cli._cmd_batch"] --> Pool["BatchWorkerPool"]
    Pool --> Q["可用 worker 队列"]
    Q --> W1["子进程 Worker 1<br/>单线程: OCCT 会话独立<br/>一次导入, 多任务复用"]
    Q --> W2["子进程 Worker 2<br/>单线程: OCCT 会话独立"]
    W1 -->|"stdout: __M2S_WORKER_READY__ / __M2S_DONE__:id"| Pool
    W1 -->|"report_<id>.json"| Pool
    Pool -->|"父线程仅做管道 IPC<br/>JSONL 发送任务"| W1
```

- **子进程侧（`_run_batch_worker_loop`）**：启动时预加载 `convert_mesh_to_step`、`export_step`、`load_and_preprocess`、`build_ultra_safe_faceted_shape`，输出 `__M2S_WORKER_READY__`；随后在主线程逐行读取 stdin 的 JSON 任务，单线程执行 `normal/safe/ultra_safe` 三档重建，完成后写 `report_<id>.json` 并输出 `__M2S_DONE__:<id>`。
- **父进程侧（`_PersistentWorker` / `BatchWorkerPool`）**：为每个 worker 维持独立的 stdout/stderr 读取线程（仅操作队列/字符串，不接触 OCCT）；`run_once` 写入任务并等待 `DONE` 或进程退出；崩溃/超时立即终止整个进程树并自动拉起新进程；`run_with_fallback` 在父进程按 `normal -> safe -> ultra_safe` 重试，超时则不重复等待两轮兜底（避免批次被单个坏文件阻塞），抛 `TimeoutError` 让该任务记为失败而继续后续任务。
- **线程安全硬约束**：
  1. OpenCASCADE 的 `TopoDS_Shape`、`BRepBuilderAPI_*`、`BRepAlgoAPI_*`、`STEPControl_*` 与 `Interface_Static` 全局状态不属于线程安全对象，因此**所有 OCCT 运算只在子进程的主线程**执行，绝不在 Python 线程间共享。
  2. 父进程的 `ThreadPoolExecutor` 只用于将任务分发到彼此独立的 OS worker 进程并通过管道收结果（每个 worker 同一时刻只被一个父线程占用），等价于多进程并行。
  3. Qt GUI 主线程约束保持不变：UI 线程不直接调用重建，仍通过 `safe_worker` 子进程隔离与进度/取消协议交互。
  4. 每个 worker 进程拥有独立的 OCCT 会话与 `Interface_Static`，因此可在同一批次内安全并发多个文件。
