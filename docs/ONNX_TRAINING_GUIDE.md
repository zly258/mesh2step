# Mesh2STEP 离线 AI 模型训练与数据集获取指南

本文档面向希望提升复杂工业网格（管件、盘梯、法兰、压铸件、非标设备等）基元识别精度的工程师，完整说明**公开 CAD 数据集选型**、**企业私有 STEP 标注数据集构建**、**命令行离线训练导出 ONNX** 以及**在 Mesh2STEP 中热加载部署**的全流程。

> **说明**：为保持桌面工作台简洁高效，模型训练入口已从 GUI 菜单中移除，统一通过命令行 `python -m mesh2step train-ai` 执行；训练生成的 `.onnx` 模型可通过桌面端「工具 → 加载自定义 ONNX...」一键热加载使用。

---

## 一、推荐公开 CAD 数据集（按实用优先级排序）

训练 Mesh2STEP 的 7 类基元分类网络（`平面 / 圆柱 / 圆锥 / 球面 / 圆环 / 倒角 / 自由曲面`）最关键的是拥有**精确 B-Rep 解析面标签**（即带 `.step` / `.stp` 源文件的 CAD 数据集）。

| 数据集 | 规模与格式 | 核心优势 | 推荐用途 | 官方入口 |
| :--- | :--- | :--- | :--- | :--- |
| **ABC Dataset** | 100 万个真实 CAD 零件，提供原生 STEP / Parasolid + OBJ 网格 | 规模最大、涵盖海量机械零件与精确解析面类型真值 | **首选主力训练集**（先下载 Chunk 0000 即可获得数千零件） | [ABC 官网](https://deep-geometry.github.io/abc-dataset/) · [GitHub](https://github.com/deep-geometry/abc-dataset) · [NYU Chunk 0000](https://archive.nyu.edu/handle/2451/44309) |
| **Fusion 360 Gallery Dataset** | 8,625 个真实参数化 CAD 设计，含 B-Rep、网格与操作级分割标注 | 来自真实工程师建模流程，倒角、拉伸、旋转特征极其丰富 | **倒角/圆角与多特征机械件微调** | [AutodeskAILab GitHub](https://github.com/AutodeskAILab/Fusion360GalleryDataset) |
| **DeepCAD** | 大规模 Onshape 参数化 CAD 模型与建模序列 | 结构清晰、几何规范，适合批量生成解析面样本 | **规则机械件扩充训练** | [DeepCAD GitHub](https://github.com/rundiwu/DeepCAD) |
| **Mechanical Components Benchmark (MCB)** | 58,696 个标准机械零件（68 个 ISO 分类：螺栓、齿轮、法兰、轴承、阀门、支架等） | 覆盖标准工业件种类最全 | **行业细分场景泛化测试与补充** | [MCB GitHub](https://github.com/stnoah1/mcb) |
| **Thingi10K** | 10,000 个真实 3D 打印三角网格（STL / OBJ / NPZ） | 包含大量非流形、破洞、高噪声、不规则三角网 | **鲁棒性与网格修复压力测试**（无 STEP 真值，不直接用于监督训练） | [Thingi10K GitHub](https://github.com/Thingi10K/Thingi10K) · [Hugging Face](https://huggingface.co/datasets/Thingi10K/Thingi10K) |

### 企业私有数据集（实战效果最好）
如果你主要处理某类特定设备（例如**化工球罐、盘梯平台、钢结构节点、管道弯头、汽车压铸件**），直接用企业历史 CAD 图纸效果往往优于通用公开集：
1. 在 **Autodesk Inventor / SolidWorks / Creo / NX** 中，将历史 `.ipt` / `.iam` / `.sldprt` 批量导出为 **STEP AP214（`.stp` 或 `.step`，单位 mm）**。
2. 统一放入一个本地目录（如 `D:\cad_datasets\my_equipment_step\`），建议准备 **50 ~ 500 个**覆盖典型特征（平面板、直管、弯头圆环、球封头、圆锥变径、倒角）的零件。
3. 无需任何手工标注——Mesh2STEP 会自动读取 STEP 内部每个 OpenCASCADE 拓扑面的真实解析类型（`GeomAbs_Plane / Cylinder / Cone / Sphere / Torus / BSplineSurface`），按多尺度网格离散后自动生成逐三角面真值标签。

---

## 二、网络结构与 48 维图邻域特征说明

Mesh2STEP 内置轻量级 7 类图邻域分类网络 **`MeshGNN`**（导出后仅 ~45 KB，纯 CPU `onnxruntime` 推理毫秒级）：
- **输入张量**：`x` 形状 `[N_faces, 48]`（`float32`），每个三角面提取自身局部几何与 1-ring 邻域统计特征：
  - 法向离散度、邻接二面角均值/标准差/极值
  - 高斯曲率与平均曲率估计、主曲率比值
  - 局部面积比、边长比、局部球度/柱度残差
  - 1-ring 邻接面特征的均值、最大值与方差聚合
- **输出张量**：`logits` 形状 `[N_faces, 7]`，对应 7 类：`plane(0), cylinder(1), cone(2), sphere(3), torus(4), fillet(5), freeform(6)`。

---

## 三、命令行离线训练完整步骤（Windows / Linux 通用）

### 第 1 步：准备训练环境
```powershell
# 激活包含 cadquery-ocp / numpy / scipy / onnx / onnxruntime 的 conda 环境
conda activate occ

# 如需 PyTorch GPU 加速训练（可选；不装 PyTorch 也可使用内置 NumPy 轻量训练器）
pip install torch --index-url https://download.pytorch.org/whl/cu121
```

### 第 2 步：从 STEP 目录自动构建标注数据集（`.npz`）
```powershell
cd D:\workspace\inventor\mesh2step

# 方式 A：使用 ABC Dataset 或你自己的 STEP 零件目录
python -m mesh2step.ai.dataset_gen `
  --step-dir D:\cad_datasetsbc_chunk0000 `
  --out-dir D:\cad_datasets
pz_cache `
  --deflections 0.04 0.08 `
  --noise-levels 0.0 0.015

# 方式 B：不指定 --step-dir，自动使用内置合成零件库快速生成基础训练集
python -m mesh2step.ai.dataset_gen --out-dir D:\cad_datasets
pz_cache
```
关键参数说明：
- `--deflections`：多尺度网格离散弦高（mm）。加入粗网格（如 `0.08`、`0.2`）可显著增强对低面数 FBX/STL 的识别能力。
- `--noise-levels`：扫描噪声增强（mm）。如果实际输入来自三维扫描仪，建议增加 `0.02` ~ `0.05` 噪声档位。

### 第 3 步：训练并导出 Opset-17 `face_prim_net.onnx`
```powershell
python -m mesh2step.ai.train_onnx `
  --dataset-dir D:\cad_datasets
pz_cache `
  --out-onnx D:\workspace\inventor\mesh2step\mesh2stepi\modelsace_prim_net_custom.onnx `
  --epochs 120 `
  --lr 0.003
```
训练完成后终端会输出验证集指标（`val_accuracy`、`val_macro_f1` 及 7 类逐类 F1）：
- **验收参考标准**：`val_macro_f1 >= 0.90` 即可投入日常使用；若 `torus`（弯头/圆环）或 `fillet`（倒角）F1 偏低，在 STEP 目录中补充 20~50 个含弯管/圆角的零件重新生成样本即可明显改善。

### 第 4 步：在 Mesh2STEP 工作台中启用新模型
1. 启动桌面端 `.\start.ps1`。
2. 点击顶部菜单 **「工具 → 加载自定义 ONNX...」**，选择刚刚导出的 `face_prim_net_custom.onnx`。
3. 展开右侧「高级重建参数」，将 **分割引擎** 切换为 **「AI 增强 (ONNX)」**，点击「一键重建」即可生效。
4. 如希望默认永久使用该模型，直接覆盖 `mesh2step/ai/models/face_prim_net.onnx` 即可。

---

## 四、默认几何算法与 AI 增强模式如何选择？

| 场景 | 推荐引擎 | 说明 |
| :--- | :--- | :--- |
| 标准 CAD 导出的清晰 STL / FBX / OBJ（如球罐、法兰、轴承座、机加工件） | **默认传统几何算法** | 零模型依赖，内置法向叉积投票圆柱轴估计、共面合并、圆环弦高自适应容差与严格误差门禁 |
| 三维激光扫描网格、噪声大、倒角/自由曲面与解析面平滑过渡（G1 相切） | **AI 增强 (ONNX)** | 利用 48 维 1-ring 图邻域上下文提前区分倒角、自由曲面与解析面，减少过分割 |
