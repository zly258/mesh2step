# Mesh2STEP v2.0 插件化扩展与测试指南

## 1. 新增自定义 CAD 特征重建器

Mesh2STEP 采用 `FeatureReconstructor` 协议 + `ReconstructorRegistry` 注册表架构（见 `mesh2step/reconstructors/base.py`）。新增任意自定义工程特征（如腰圆槽、法兰倒角、标准型材等）无需修改主循环：

```python
from mesh2step.reconstructors.base import ReconstructorRegistry

@ReconstructorRegistry.register
class MyCustomFeatureReconstructor:
    name = "my_custom_feature"
    priority = 35  # 10=解析基本体, 25=解析弯头, 30=旋转体, 40=扫掠放样, 50=直纹带, 60=拉伸, 90=兜底

    def can_handle(self, region, fit, ctx) -> bool:
        return len(region.boundary_loops) == 2 and len(region.face_indices) >= 16

    def build(self, region, fit, ctx):
        # 返回 list[TopoDS_Shape]；ReconstructorPipeline 自动执行包围盒防飞线、ShapeFix_Face 与 BRepCheck_Analyzer 门禁
        ...
```

## 2. 行业工程预设（`mesh2step/core/presets.py`）

- `steel_piping`（钢结构/管道，默认）：`sharp_angle=38°`、`rms=0.25 mm`，兼容短半径弯头、钢构型材与大装配体分壳导出，关闭小圆角剥离。
- `precision_machined`（精密机加）：`sharp_angle=30°`、`rms=0.02 mm`，严格正交/同轴吸附与小圆角剥离，适合阀体、法兰与 CNC 零件。
- `noisy_scan`（扫描噪声网格）：自动开启双边法向去噪、离群尖刺剔除与孔洞修补，容差放宽至 `0.15 mm`。

## 3. 命令行与全量验证方法

```bash
# 运行全部单元测试
PYTHONPATH=. QT_QPA_PLATFORM=offscreen pytest tests/ -q

# 运行端到端验证脚本
PYTHONPATH=. python scripts/verify_all.py

# 运行标准 10 件机械零件基准测试
python -m mesh2step benchmark --out-dir benchmark_out
```
