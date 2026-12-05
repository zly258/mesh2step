# Mesh2STEP v2.0 网格逆向 STEP 核心算法指南

## 1. 预处理与特征边提取 (`mesh2step/io/`)
- **统一加载**：`mesh_loader.py` 优先使用 `trimesh` 读取 `STL / OBJ / PLY / OFF`，对 `FBX` 自动优先使用内置零依赖解析器 `fbx_loader.py`（支持 Binary FBX 7.x 与 ASCII FBX），再按需回退到 `pyassimp` / `assimp` CLI / `FBX2glTF`。
- **网格清洗**：合并重复顶点、剔除面积 `< 1e-10` 的退化三角形、修复绕序与法向；对非封闭小中型网格自动执行确定性边界环修洞。
- **噪声抑制**：开启 `enable_denoising` 时，先执行基于局部中值偏差的离群尖刺剔除 (`remove_outlier_spikes`)，再执行保特征双边法向滤波 (`bilateral_denoise_mesh`)。
- **尖锐特征边**：计算共享边相邻面法向二面角，超过 `sharp_angle_deg` 的边标记为硬特征边界，禁止区域生长跨越。

## 2. 分割与共面合并 (`mesh2step/geometry/`)
- **三阶段区域生长 (`segmentation.py`)**：
  1. **Pass 1（严格平面优先）**：按面积降序选种，优先提取法向变化小于 `plane_grow_angle_deg` 的真平面；内置粗曲面小面片守卫，防止将粗网格弯头/圆环的小平面片误锁死为独立平面。
  2. **Pass 2（光滑曲面生长）**：在非尖锐边内按 `normal_grow_angle_deg` 生长完整圆柱、圆锥、球面、圆环及放样曲面。
  3. **Pass 3（$O(M)$ 碎片合并）**：使用标签索引桶将微小噪声碎片沿非尖锐边并入法向最接近的邻域，避免全表扫描瓶颈。
  4. **相切拆分 (`complex_topology.py`)**：自动检测并切分同一光滑区域内相切的平面与圆柱（如圆角切入平面）。
- **解析基元拟合 (`fitting.py`)**：
  - **平面**：面积加权质心协方差 SVD，消除边界密集小三角片对大平面法向的偏置。
  - **球面 / 圆柱 / 圆锥 / 圆环**：代数初值（Kasa 圆拟合 / 高斯球 SVD）+ Levenberg-Marquardt 非线性精修 + 面积加权法向一致性 (`normal_rms_deg`) 校验，为所有基元计算真实 `inlier_ratio`。
- **相邻共面合并 (`merge_coplanar_regions`)**：通过并查集自动合并法向夹角 ≤ `coplanar_angle_tol_deg` 且法向偏移 ≤ `coplanar_offset_tol_mm` 的相邻平面区域，重新提取边界环与邻接图，显著精简最终 STEP 面数。
- **全局几何正则化 (`regularization.py`)**：自动将近似平行/正交的平面法向与回转轴对齐至主坐标系或主方向，并将近似同轴圆柱/圆锥与近似共面平面精确吸附。

## 3. B-Rep 曲面重建与实体化 (`mesh2step/reconstructors/`)
- **边界顶点投影精修**：将位于多区域交界处的边界顶点迭代投影至相邻解析曲面的交线/交点，大幅提升缝合成功率。
- **多层级曲面重建策略**：
  1. 可信解析面：精确构建 `Geom_Plane / CylindricalSurface / ConicalSurface / SphericalSurface / ToroidalSurface` 并按外环与内孔环（支持圆弧与 2D 椭圆精确拟合）裁剪。
  2. 不可信解析面 / 自由曲面：按优先级依次尝试圆环弯头 → 旋转体 → 多截面放样 → 扫掠弯管 → 直纹带 → 拉伸棱柱 → 双线性面 → `GeomPlate` → 四边放样 → 精确三角 B-Rep 兜底。
- **防崩溃倒角重建 (`fillet_handler.py`)**：
  - 仅在非 `safe_mode` 且基础锐边实体通过 `BRepCheck_Analyzer` 时执行。
  - 严格过滤退化边、短边（`< 0.1 mm`）、缝合边与非流形边（仅保留恰好相邻 2 个面的流形锐边）。
  - 使用 `edge.IsSame()` 去重，防止同一条边被重复 `Add()` 触发 OCCT `ChFi3d_Builder` 访问冲突；批量失败时自动降级为逐边安全倒角。
- **多级自适应缝合**：依次尝试 `sewing_tolerance_mm` → `4×tol (≥0.20 mm)` → 封闭网格 `0.65 mm` 闭壳缝合，并校验体积方向与 `BRepCheck_Analyzer` 合法性；开放大装配体按连通分量组装壳体/实体，异常兜底分支完整回填 `region_faces_map` 确保零丢面。

## 4. STEP AP214 导出模式 (`mesh2step/export/`)
- `single_solid`：经 `_sanitize_shape_for_step` 清理后以标准 STEP AP214（单位 `MM`）导出单一实体/装配。
- `split_bodies`：结合 `component_analyzer.py` 推断零件语义（管段、弯头、法兰、板件等）并聚类全等实例，通过 XDE/XCAF 写入彩色命名装配树。
- `editable_regions`：将每个解析面/特征曲面拆散为独立命名与分色的 XDE 节点，便于在下游 CAD 软件中直接选取单个特征面进行偏置、替换或重建模。
