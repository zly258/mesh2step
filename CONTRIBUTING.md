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

## 发布规范（Release 附件治理）

- **每个 GitHub Release 只保留一个附件：打包 EXE 的 `.7z`**（`Mesh2STEP_v<version>_win64.7z`）；
- 禁止上传 `changes.zip` / `source.zip` / `SHA256SUMS.txt` / 独立 `.exe` 等冗余附件，SHA256 写入 Release 说明文本；
- 发布统一走 `release.ps1`（自动完成「上传 → 清理多余附件 → 复核附件数为 1」）：
  ```powershell
  .\package.ps1                 # 打包，产出 dist\Mesh2STEP_v<version>_win64.7z
  .\release.ps1 -Version 3.8.0  # 发布并强制执行附件规范
  ```
- 完整规范与历史 Release 整改台账见 [docs/RELEASE_PROCESS.md](./docs/RELEASE_PROCESS.md)。
