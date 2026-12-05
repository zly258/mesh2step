# Contributing to Mesh2STEP

欢迎向 Mesh2STEP 贡献代码、算法优化与测试用例。

## 开发环境配置
```bash
git clone <repo-url>
cd mesh2step
pip install -e ".[ocp,ui,dev]"
```

## 模块分层约定
- `mesh2step/core/`：仅放数据模型、配置预设与 OCCT 兼容抽象，不依赖上层算法或 UI。
- `mesh2step/io/`：仅负责三角网格读取（STL/OBJ/PLY/OFF/FBX）与几何预处理（修洞、去噪、尖刺剔除）。
- `mesh2step/geometry/`：纯 NumPy/SciPy 几何算法（分割、基元拟合、正则化、复杂拓扑分析）。
- `mesh2step/reconstructors/`：OpenCASCADE B-Rep 曲面构建、特征重建、倒角处理与实体缝合。
- `mesh2step/export/`：STEP AP214 导出、XDE 命名装配写出与 HTML 质检报告。
- `mesh2step/ui/`：Qt Fusion 桌面端，禁止在 UI 线程中直接执行耗时 OCCT 重建，必须通过 `safe_worker.py` 子进程隔离。

## 代码质量检查
```bash
# 1. 语法编译检查
python -m compileall -q mesh2step tests scripts

# 2. 运行单元测试
PYTHONPATH=. QT_QPA_PLATFORM=offscreen pytest tests/ -q
```
