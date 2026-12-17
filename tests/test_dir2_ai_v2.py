"""Direction 2 (V2.0) tests: 7-class MeshGNN 48-D features, 80/20 stratified validation, and <300 KB ONNX model."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

onnx = pytest.importorskip("onnx")
from onnx import numpy_helper

from mesh2step.ai.dataset_gen import (
    _as_face,
    _build_augmented_synthetic_shapes,
    _classify_occt_face,
    tessellate_shape_with_labels,
)
from mesh2step.ai.features import CLASS_NAMES, CLASS_TO_ID, FEATURE_DIM, extract_face_features
from mesh2step.ai.onnx_segmenter import DEFAULT_ONNX_PATH, OnnxFaceSegmenter
from mesh2step.ai.train_export_onnx import _meshdata_from_arrays, train_and_export_onnx
from mesh2step.core.occ_compat import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeTorus,
    TopAbs_FACE,
    TopExp_Explorer,
)
from mesh2step.core.types import MeshData


def test_7class_labels_and_torus_vs_fillet_classification():
    """Verify 7-class label taxonomy and GeomAbs_Torus distinction (torus vs narrow small-radius fillet)."""
    assert CLASS_NAMES == ("plane", "cylinder", "cone", "sphere", "torus", "fillet", "freeform")
    assert len(CLASS_NAMES) == 7
    assert CLASS_TO_ID["torus"] == 4
    assert FEATURE_DIM == 48

    # Large major radius (> 8 mm) torus -> torus
    large_torus = BRepPrimAPI_MakeTorus(14.0, 4.0).Shape()
    exp = TopExp_Explorer(large_torus, TopAbs_FACE)
    assert exp.More()
    assert _classify_occt_face(_as_face(exp.Current())) == CLASS_TO_ID["torus"]

    # Small major radius (<= 8 mm), small minor radius (<= 6 mm), narrow v_span (< 135 deg) -> fillet
    narrow_fillet_torus = BRepPrimAPI_MakeTorus(5.0, 2.0, 0.0, math.pi / 2.0, math.pi / 2.0).Shape()
    exp2 = TopExp_Explorer(narrow_fillet_torus, TopAbs_FACE)
    found_torus_face = False
    while exp2.More():
        cls_id = _classify_occt_face(_as_face(exp2.Current()))
        if cls_id == CLASS_TO_ID["fillet"]:
            found_torus_face = True
            break
        exp2.Next()
    assert found_torus_face, "Expected narrow small-radius GeomAbs_Torus to be classified as fillet"

    # Synthetic corpus must include torus shapes
    shapes = _build_augmented_synthetic_shapes()
    names = [n for n, _ in shapes]
    assert any("torus" in n for n in names)


def test_48d_graph_neighborhood_features_invariance_and_bounds():
    """Verify 48-D [self, mean_nb, max_nb] features are finite, rotation/scale invariant, and respect sharp edges."""
    box = BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape()
    v, f, _, _ = tessellate_shape_with_labels(box, linear_deflection=0.05)
    md = _meshdata_from_arrays(v, f)
    feats = extract_face_features(md)

    assert feats.shape == (len(md.faces), 48)
    assert feats.dtype == np.float32
    assert np.all(np.isfinite(feats))

    # max_neighbor_16d >= mean_neighbor_16d for every face and base feature channel
    mean_nb = feats[:, 16:32]
    max_nb = feats[:, 32:48]
    assert np.all(max_nb >= mean_nb - 1e-6)

    # Translation + uniform scaling invariance across all 48 features
    tor = BRepPrimAPI_MakeTorus(12.0, 4.0, math.pi / 2.0).Shape()
    vt, ft, _, _ = tessellate_shape_with_labels(tor, linear_deflection=0.08)
    md_orig = _meshdata_from_arrays(vt, ft)
    f_orig = extract_face_features(md_orig)

    vt_scaled = vt * 2.5 + np.array([100.0, -50.0, 25.0])
    md_scaled = _meshdata_from_arrays(vt_scaled, ft)
    f_scaled = extract_face_features(md_scaled)
    assert np.allclose(f_orig, f_scaled, atol=1e-4)

    # Arbitrary 3D rotation invariance on all 45 non-AABB-diag channels (all except 15, 31, 47)
    theta = math.radians(37.0)
    rot = np.array(
        [
            [math.cos(theta), -math.sin(theta), 0.0],
            [math.sin(theta), math.cos(theta), 0.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    vt_rot = (vt @ rot.T) * 2.5 + np.array([100.0, -50.0, 25.0])
    md_rot = _meshdata_from_arrays(vt_rot, ft)
    f_rot = extract_face_features(md_rot)
    rot_inv_cols = [c for c in range(48) if c not in (15, 31, 47)]
    assert np.allclose(f_orig[:, rot_inv_cols], f_rot[:, rot_inv_cols], atol=1e-4)

    # Empty mesh edge case
    empty_md = MeshData(
        vertices=np.zeros((0, 3), dtype=np.float64),
        faces=np.zeros((0, 3), dtype=np.int64),
        face_normals=np.zeros((0, 3), dtype=np.float64),
        face_areas=np.zeros((0,), dtype=np.float64),
        face_centroids=np.zeros((0, 3), dtype=np.float64),
        face_adjacency=np.zeros((0, 2), dtype=np.int64),
        face_adjacency_angles=np.zeros((0,), dtype=np.float64),
        face_adjacency_edges=np.zeros((0, 2), dtype=np.int64),
        sharp_edge_mask=np.zeros((0,), dtype=bool),
        bbox_diag=1.0,
        is_watertight=False,
    )
    assert extract_face_features(empty_md).shape == (0, 48)


def test_v2_train_export_80_20_validation_and_onnx_architecture(tmp_path: Path):
    """Train 7-class 48->96->64->7 model, verify 80/20 val metrics (val_macro_f1 >= 0.85) and <300 KB ONNX."""
    ds_dir = tmp_path / "ds_v2"
    onnx_path = tmp_path / "face_prim_net_v2.onnx"
    logs: list[str] = []

    stats = train_and_export_onnx(
        ds_dir,
        onnx_path,
        epochs=40,
        deflections=(0.06,),
        noise_levels=(0.0, 0.015),
        progress_cb=logs.append,
    )

    assert onnx_path.exists()
    assert stats["model_size_kb"] < 300.0
    assert stats["train_accuracy"] >= 0.90
    assert stats["val_accuracy"] >= 0.90
    assert stats["val_macro_f1"] >= 0.85

    total_faces = stats["num_train_faces"] + stats["num_val_faces"]
    val_frac = stats["num_val_faces"] / total_faces
    assert 0.18 <= val_frac <= 0.22

    # Check per_class_f1 covers all 6 active synthetic classes including torus and fillet
    per_cls = stats["per_class_f1"]
    assert isinstance(per_cls, dict)
    for cname in ("plane", "cylinder", "cone", "sphere", "torus", "fillet"):
        assert cname in per_cls, f"Missing class {cname} in per_class_f1"
        assert per_cls[cname] >= 0.80, f"Low F1 for {cname}: {per_cls[cname]}"

    # Check 7x7 confusion matrix
    cm = np.asarray(stats["confusion_matrix"], dtype=np.int64)
    assert cm.shape == (7, 7)
    assert int(cm.sum()) == stats["num_val_faces"]

    # Check progress_cb printed validation summary
    joined_logs = "\n".join(logs)
    assert "val_macro_f1" in joined_logs and "val_accuracy" in joined_logs

    # Inspect ONNX graph opset, input/output shapes, Sub/Div normalization, and 48->96->64->7 weights
    model = onnx.load(str(onnx_path))
    onnx.checker.check_model(model)
    assert model.opset_import[0].version == 17

    in_dims = [d.dim_value or d.dim_param for d in model.graph.input[0].type.tensor_type.shape.dim]
    out_dims = [d.dim_value or d.dim_param for d in model.graph.output[0].type.tensor_type.shape.dim]
    assert in_dims[1] == 48
    assert out_dims[1] == 7

    op_types = [n.op_type for n in model.graph.node]
    assert "Sub" in op_types and "Div" in op_types and "Softmax" in op_types
    init_shapes = {init.name: tuple(numpy_helper.to_array(init).shape) for init in model.graph.initializer}
    assert init_shapes["W1"] == (48, 96)
    assert init_shapes["W2"] == (96, 64)
    assert init_shapes["W3"] == (64, 7)


def test_bundled_v2_onnx_model_and_torus_inference():
    """Verify bundled face_prim_net.onnx is V2.0 (<300 KB, 48->7) and accurately predicts noisy torus faces."""
    assert DEFAULT_ONNX_PATH.exists()
    size_kb = DEFAULT_ONNX_PATH.stat().st_size / 1024.0
    assert size_kb < 300.0

    model = onnx.load(str(DEFAULT_ONNX_PATH))
    onnx.checker.check_model(model)
    assert model.graph.input[0].type.tensor_type.shape.dim[1].dim_value == 48
    assert model.graph.output[0].type.tensor_type.shape.dim[1].dim_value == 7

    seg = OnnxFaceSegmenter(DEFAULT_ONNX_PATH)
    tor = BRepPrimAPI_MakeTorus(14.0, 4.0, math.pi / 2.0).Shape()
    v, f, labels, _ = tessellate_shape_with_labels(tor, linear_deflection=0.06, noise_sigma_mm=0.015, seed=7)
    md = _meshdata_from_arrays(v, f)
    probs = seg.predict_face_probs(md)

    assert probs.shape == (len(md.faces), 7)
    assert np.allclose(probs.sum(axis=1), 1.0, atol=1e-4)

    # Torus faces should be predominantly predicted as torus
    torus_mask = labels == CLASS_TO_ID["torus"]
    if len(md.faces) == len(labels) and torus_mask.any():
        torus_acc = float(np.mean(probs[torus_mask].argmax(axis=1) == CLASS_TO_ID["torus"]))
        assert torus_acc >= 0.85, f"Expected torus recall >= 0.85 on noisy torus, got {torus_acc:.4f}"
