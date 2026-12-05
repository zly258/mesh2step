# Mesh2STEP v2.0 系统架构设计文档

## 1. 系统定位

Mesh2STEP 是一款面向机械加工件、管件与工业装配体的**离线三维三角网格逆向 STEP AP214** 引擎与桌面工作台，支持将 `STL / OBJ / PLY / OFF / FBX` 三角网格自动或交互式重建为可在 Autodesk Inventor / SolidWorks / FreeCAD 中直接编辑的参数化 B-Rep 实体。

## 2. 六层解耦架构

| 架构层 | 包路径 | 核心职责 |
| :--- | :--- | :--- |
| **核心基础层** | `mesh2step/core/` | `PipelineConfig` / `MeshData` / `FaceRegion` / `PrimitiveFit` 数据契约、`pythonocc-core` 与 `cadquery-ocp` 双后端统一封装 (`occ_compat.py`)、工程预设 (`presets.py`)、重建上下文与遥测 |
| **网格 IO 与预处理层** | `mesh2step/io/` | `trimesh` + 原生二进制/ASCII FBX 解析 (`fbx_loader.py`)、重复顶点合并、退化面清除、确定性边界环修洞、离群尖刺剔除与双边保特征法向去噪 (`denoising.py`) |
| **几何分割与拟合层** | `mesh2step/geometry/` | 特征边约束区域生长 + $O(M)$ 碎片合并 (`segmentation.py`)、面积加权平面/球/柱/锥/环解析拟合与相邻共面合并 (`fitting.py`)、全局平行/正交/同轴/共面正则化 (`regularization.py`)、相切拆分与椭圆/求交边 (`complex_topology.py`) |
| **B-Rep 重建层** | `mesh2step/reconstructors/` | 解析面构建 (`analytic_faces.py`)、放样/扫掠/直纹/拉伸特征面 (`feature_surfaces.py`)、旋转体与圆环弯头 (`revolved.py` / `torus_elbow.py`)、防崩溃倒角重建 (`fillet_handler.py`)、自由曲面兜底 (`freeform.py`)、多级缝合编排 (`brep_builder.py`)、多体拆分装配 (`multi_body.py`) |
| **导出与质检层** | `mesh2step/export/` | B-Rep 拓扑清理、可编辑特征面拆散、单实体/分体/XDE 彩色命名 STEP 写出 (`step_exporter.py` / `xde_step_writer.py`)、自包含 HTML 误差质检报告 (`qa_report.py`) |
| **AI 与交互交付层** | `mesh2step/ai/`, `mesh2step/ui/`, `pipeline.py`, `session.py`, `safe_worker.py`, `cli.py` | 离线 ONNX 分割推理与训练、CLI 命令行、Qt Fusion + VTK GPU/CPU 双视口工作台、三级进程隔离防闪退工作进程 |

## 3. 端到端数据流

```text
STL / OBJ / PLY / OFF / FBX
  │
  ▼  [io.mesh_loader] 读取、去退化面、修洞、法向统一、可选去噪、尖锐边检测
MeshData
  │
  ▼  [geometry.segmentation / ai.onnx_segmenter] 特征边约束区域生长 + 相切拆分
FaceRegion[] + RAG
  │
  ▼  [geometry.fitting] 5 类解析基元拟合 + 法向一致性筛选 + 相邻共面平面合并
PrimitiveFit{}
  │
  ▼  [geometry.regularization] 全局平行 / 正交 / 同轴 / 共面约束拉正
Regularized PrimitiveFit{}
  │
  ▼  [reconstructors.brep_builder] 顶点投影精修 → 倒角剥离回填 / 解析面 / 特征面 / 自由曲面 → 多级缝合与 BRepCheck
TopoDS_Shape (Solid / Shell / Compound)
  │
  ▼  [export.step_exporter / xde_step_writer] 拓扑清理 + single_solid / split_bodies / editable_regions
STEP AP214 (.stp) + 可选 HTML 质检报告
```

## 4. 三级进程隔离防闪退机制（`safe_worker.py`）

OpenCASCADE 底层 C++ 几何内核在面对极端病态网格（自交、零面积退化边、极薄尖角）时可能触发无法被 Python `try/except` 捕获的原生异常（如 Windows `0xC0000005` Access Violation 或 Linux `SIGSEGV`）。Mesh2STEP 将所有 OCCT 重建与 STEP 导出隔离在独立子进程中，并内置三级自动降级：

1. **Tier 1 (`normal`)**：完整解析基元 + 工程特征 + 安全倒角回填 + 自由曲面重建。
2. **Tier 2 (`safe`)**：自动关闭 `GeomPlate` 自由曲面与倒角剥离，保留可信解析面 + 精确三角 B-Rep 兜底。
3. **Tier 3 (`ultra_safe`)**：跳过缝合与复杂拓扑操作，构建零崩溃纯平面三角 B-Rep Compound 并导出 STEP。
