# Real conversion showcase / 真实转换案例

These are deterministic examples from [the existing benchmark generator](../../scripts/run_extended_benchmark.py), converted from STL by the unmodified Mesh2STEP v4.1.0 source at commit `8eb7b7e98ac895b4ce3141ae8955094195bf42a7`. The right-hand images were rendered from the exported STEP files after importing them back into OCCT; they are not mockups or images of the original CAD construction.

本页五个案例由仓库自带的离线基准脚本生成，使用未修改的 v4.1.0 源码执行 STL → STEP 转换，右侧效果图来自导出 STEP 回读后的真实几何。输入是确定性测试件，不是所有扫描网格的精度保证。弯头和三通是实心几何测试件，并非完整的中空工业管件。

## Quick sample / 快速试用

- [Input STL](./flange-input.stl) ([direct download](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/flange-input.stl))
- [Reconstructed STEP output](./flange-output.step) ([direct download](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/flange-output.step))
- [Measured results (CSV)](./benchmark-results.csv)

Run the converter with the input STL and compare the output with the provided STEP. Both are generated test assets; no proprietary customer data was used.

## Test environment / 测试环境

- Linux x64, Python 3.12, cadquery-ocp 8.0.1.2.0 (OCP 8.0.1.2), trimesh 5.2.6.
- 5/5 selected inputs produced STEP files that were read back and reported valid B-Rep and solid by the existing benchmark.
- Elapsed seconds are the internal conversion timing from the benchmark, not total application launch time.
- Precision figures are reported benchmark measurements, not tolerances for arbitrary scanned parts.
- A separate source-run trial using OCP 7.8.1.1 failed at STEP export (`TopoDS.Face` missing; that binding exposes `Face_s`). No engine changes were made in this documentation update. The positive results below are from OCP 8 only.

| Case | Input triangles | STEP faces | Analytic faces | B-Rep RMS (mm) | Max (mm) | Time (s) |
|---|---:|---:|---:|---:|---:|---:|
| `07_elbow_90deg` | 3692 | 3 | 3 | 0.01096 | 0.0197 | 0.413 |
| `22_counterbore_plate` | 1364 | 12 | 12 | 0.0 | 0.0 | 0.298 |
| `27_flange_bolt_circle` | 3048 | 12 | 12 | 0.0 | 0.0 | 0.401 |
| `31_three_way_tee` | 768 | 5 | 5 | 0.0 | 0.0 | 0.464 |
| `34_multibody_5parts` | 16762 | 14 | 14 | 0.00028 | 0.00462 | 0.935 |

## Reproduce / 复现

Using a Python 3.12 environment with the OCP 8 binding:

```bash
python -m pip install -e .
python -m pip install "cadquery-ocp==8.0.1.2.0"
python scripts/run_extended_benchmark.py --out-dir showcase_out --models 27_flange_bolt_circle 07_elbow_90deg 22_counterbore_plate 31_three_way_tee 34_multibody_5parts --timeout 90
```

See [full model testing methodology](../MODEL_TESTING.md) and [historical 48-model benchmark](../benchmarks.md).

The homepage now shows [more complex engineering-scale examples](./complex/README.md); the earlier basic benchmark data and sample remain available above.
