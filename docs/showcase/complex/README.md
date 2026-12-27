# Complex engineering showcase / 复杂工程级展示

New deterministic, synthetic engineering demonstration models are generated with OCCT, tessellated to STL, and then passed to the unmodified Mesh2STEP v4.1.0 CLI. STEP results are read back independently with OCCT. The images use the actual STL input and exported STEP geometry with the same camera and scale; they are not AI-generated mockups, proprietary customer designs or manufacturing-certified models.

新增的确定性工程示例从 OCCT 生成参考几何并离散为 STL，再由未修改的 Mesh2STEP v4.1.0 执行网格逆向；输出 STEP 独立回读。模型是合成工程测试件（含便于装配测试的小间隙），不代表厂家的制造图纸或安全验证。图片不是 AI 示意图。

## Valid solid-count-preserving cases / 通过实体数量一致性检查

![Actual complex examples](../../images/mesh2step-benchmark-gallery.jpg)

| Model | STL triangles | STEP B-Rep faces | source → output solids | STEP valid | Volume difference | BBox limit delta | Internal time |
|---|---:|---:|---:|:---:|---:|---:|---:|
| Multi-level flanged piping rack | 78,584 | 480 | 111 → 111 | Yes | 0.000448% | 0.000817 mm | 3.68 s |
| Motor & drive-train assembly | 18,372 | 204 | 51 → 51 | Yes | 0.000000%* | 0.000000 mm* | 1.51 s |
| Multi-port machined plate | 8,932 | 52 | 1 → 1 | Yes | 0.000000%* | 0.000000 mm* | 0.92 s |
| Stepped drive shaft with keyseats | 2,612 | 27 | 1 → 1 | Yes | 0.000001% | 0.000002 mm | 0.60 s |
| Hollow swept elbow | 7,584 | 4 | 1 → 1 | Yes | 0.000008% | 0.000000 mm* | 0.91 s |

\* Rounded to six decimal places. These comparisons use the known CAD reference and reconstructed output, not a ground-truth industrial scan. BBox limit delta is the largest absolute deviation among the six bounding box limits; it is **not** a maximum surface error. Volume and bounding box agreement alone cannot establish complete feature accuracy, and the test does not recover the original feature tree. Separate source/output geometry is included for users to examine (the downloadable output is the reconstructed STEP, not the reference).

## Download / 下载可测试文件

- [111-body piping rack input STL and reconstructed STEP (ZIP)](./piping-rack-sample.zip)
- [Drive train, multi-port plate, keyed shaft and hollow elbow input STL and reconstructed STEP (ZIP)](./mechanical-samples.zip)
- [Full complex-case measurements (CSV)](./verification.csv)

## Remaining challenges / 尚未通过的复杂案例

The 5 presentation cases were selected from 14 tested cases using valid STEP readback, matching closed-solid counts, volume difference <0.05%, and bounding-box limit difference <0.05 mm. The other nine are retained in the CSV (no claim of full conversion success).

| Model | Readback solids vs. reference | What still needs improvement |
|---|---:|---|
| Ribbed bearing housing | 3 vs. 1 | Fragmented reconstruction; original connectivity not preserved. |
| Centrifugal impeller | 0 vs. 1 | Valid surface shell but not a closed solid. |
| Flanged valve body | 0 vs. 1 | Free-surface compound; large deviations in this case. |
| Gearbox cover | 0 vs. 1 | CLI reports invalid reconstruction; open shell. |
| Cross-drilled hydraulic manifold | 0 vs. 1 | Surface compound and anomalous bounding-box extent. |
| Stepped precision coupling | 0 vs. 1 | Open shell instead of solid. |
| Motor pump skid | 41 vs. 42 | One component not reconstructed as a solid. |
| Toothed reducer assembly | 34 vs. 36 | Two components not reconstructed as solids. |
| Toothed gear with bores | 0 vs. 1 | Open shell instead of solid. |

Volume results for open-shell or non-solid cases are diagnostic only and are not valid solid-volume comparisons. This report does not hide the limitations of automatic mesh reconstruction.

## Reproduce / 复现

The verification was performed with Python 3.12, OCP 8.0.1.2 (cadquery-ocp 8.0.1.2.0), trimesh 5.2.6 on Linux and the v4.1.0 engine at the source included in commit `56ec68d0faae97d779827b809d47ad0bd7829477`. Assembly examples were converted with `--assembly`; individual parts used standard conversion.

From the repo root:

```bash
python -m pip install -e .
python -m pip install cadquery-ocp==8.0.1.2.0
python docs/showcase/complex/run.py
```

The scripts write generated reference geometry/STL into `complex_models/` and actual converted files and CLI reports into `results/` next to the scripts. `verification.json` is generated from independent STEP readback; timings vary by system. Neither the core converter nor its runtime was modified for these display examples. See the [original basic benchmark](../README.md) for details on the previous source-run OCP 7.8 compatibility failure.
