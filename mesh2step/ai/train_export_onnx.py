"""Lightweight 7-class MeshGNN face primitive classifier training & standard ONNX export (<300 KB)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
import trimesh

from ..core.types import MeshData
from .dataset_gen import generate_labeled_dataset
from .features import CLASS_NAMES, FEATURE_DIM, extract_face_features


def _meshdata_from_arrays(vertices: np.ndarray, faces: np.ndarray) -> MeshData:
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    mesh.merge_vertices()
    trimesh.repair.fix_winding(mesh)
    trimesh.repair.fix_normals(mesh)

    v = np.asarray(mesh.vertices, dtype=np.float64)
    f = np.asarray(mesh.faces, dtype=np.int64)
    fn = np.asarray(mesh.face_normals, dtype=np.float64)
    norms = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = fn / np.where(norms < 1e-12, 1.0, norms)
    fa = np.asarray(mesh.area_faces, dtype=np.float64)
    fc = v[f].mean(axis=1)
    adj = np.asarray(mesh.face_adjacency, dtype=np.int64)
    adj_e = np.asarray(mesh.face_adjacency_edges, dtype=np.int64)
    if len(adj) > 0:
        dots = np.clip(np.einsum("ij,ij->i", fn[adj[:, 0]], fn[adj[:, 1]]), -1.0, 1.0)
        angs = np.arccos(dots)
    else:
        angs = np.zeros((0,), dtype=np.float64)
    diag = float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))) if len(v) > 0 else 1.0
    return MeshData(
        vertices=v,
        faces=f,
        face_normals=fn,
        face_areas=fa,
        face_centroids=fc,
        face_adjacency=adj,
        face_adjacency_angles=angs,
        face_adjacency_edges=adj_e,
        sharp_edge_mask=angs >= np.deg2rad(28.0),
        bbox_diag=diag,
        is_watertight=bool(mesh.is_watertight),
    )


def _stratified_train_val_split(
    y: np.ndarray, val_ratio: float, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """Stratified 80/20 train/validation index split preserving class proportions."""
    train_parts: list[np.ndarray] = []
    val_parts: list[np.ndarray] = []
    for cls_id in np.unique(y):
        idx = np.where(y == cls_id)[0].copy()
        rng.shuffle(idx)
        if len(idx) >= 2:
            n_val = max(1, min(len(idx) - 1, int(round(len(idx) * val_ratio))))
            val_parts.append(idx[:n_val])
            train_parts.append(idx[n_val:])
        else:
            train_parts.append(idx)

    train_idx = np.concatenate(train_parts) if train_parts else np.zeros((0,), dtype=np.int64)
    val_idx = np.concatenate(val_parts) if val_parts else np.zeros((0,), dtype=np.int64)
    rng.shuffle(train_idx)
    rng.shuffle(val_idx)
    return train_idx, val_idx


def _compute_classification_metrics(
    y_true: np.ndarray, y_pred: np.ndarray, class_names: tuple[str, ...]
) -> dict:
    """Compute accuracy, macro-F1 (over present classes), per-class F1 dict, and confusion matrix."""
    num_classes = len(class_names)
    cm = np.zeros((num_classes, num_classes), dtype=np.int64)
    if len(y_true) > 0:
        np.add.at(cm, (y_true, y_pred), 1)
        accuracy = float(np.mean(y_true == y_pred))
    else:
        accuracy = 0.0

    per_class_f1: dict[str, float] = {}
    active_f1s: list[float] = []
    for c, cname in enumerate(class_names):
        tp = int(cm[c, c])
        fp = int(cm[:, c].sum() - tp)
        fn = int(cm[c, :].sum() - tp)
        support = tp + fn
        if support > 0:
            denom = 2 * tp + fp + fn
            f1 = (2.0 * tp / denom) if denom > 0 else 0.0
            per_class_f1[cname] = round(f1, 4)
            active_f1s.append(f1)

    macro_f1 = float(np.mean(active_f1s)) if active_f1s else 0.0
    return {
        "accuracy": round(accuracy, 4),
        "macro_f1": round(macro_f1, 4),
        "per_class_f1": per_class_f1,
        "confusion_matrix": cm.tolist(),
    }


def _export_mlp_to_onnx(
    out_path: Path,
    mean: np.ndarray,
    std: np.ndarray,
    w1: np.ndarray,
    b1: np.ndarray,
    w2: np.ndarray,
    b2: np.ndarray,
    w3: np.ndarray,
    b3: np.ndarray,
) -> None:
    """Export standardized 3-layer MLP (48 -> 96 -> 64 -> 7) directly to opset-17 ONNX."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    num_classes = w3.shape[1]

    inits = [
        numpy_helper.from_array(mean.astype(np.float32), "feat_mean"),
        numpy_helper.from_array(std.astype(np.float32), "feat_std"),
        numpy_helper.from_array(w1.astype(np.float32), "W1"),
        numpy_helper.from_array(b1.astype(np.float32), "b1"),
        numpy_helper.from_array(w2.astype(np.float32), "W2"),
        numpy_helper.from_array(b2.astype(np.float32), "b2"),
        numpy_helper.from_array(w3.astype(np.float32), "W3"),
        numpy_helper.from_array(b3.astype(np.float32), "b3"),
    ]

    nodes = [
        helper.make_node("Sub", ["features", "feat_mean"], ["x_centered"]),
        helper.make_node("Div", ["x_centered", "feat_std"], ["x_norm"]),
        helper.make_node("Gemm", ["x_norm", "W1", "b1"], ["h1_pre"]),
        helper.make_node("Relu", ["h1_pre"], ["h1"]),
        helper.make_node("Gemm", ["h1", "W2", "b2"], ["h2_pre"]),
        helper.make_node("Relu", ["h2_pre"], ["h2"]),
        helper.make_node("Gemm", ["h2", "W3", "b3"], ["logits"]),
        helper.make_node("Softmax", ["logits"], ["probs"], axis=1),
    ]

    graph = helper.make_graph(
        nodes,
        "Mesh2STEP_FacePrimNet_V2",
        inputs=[helper.make_tensor_value_info("features", TensorProto.FLOAT, ["N", FEATURE_DIM])],
        outputs=[helper.make_tensor_value_info("probs", TensorProto.FLOAT, ["N", num_classes])],
        initializer=inits,
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.checker.check_model(model)
    onnx.save(model, str(out_path))


def _forward_preds(
    Xn: np.ndarray,
    W1: np.ndarray,
    b1: np.ndarray,
    W2: np.ndarray,
    b2: np.ndarray,
    W3: np.ndarray,
    b3: np.ndarray,
) -> np.ndarray:
    a1 = np.maximum(0.0, Xn @ W1 + b1)
    a2 = np.maximum(0.0, a1 @ W2 + b2)
    return (a2 @ W3 + b3).argmax(axis=1)


def train_and_export_onnx(
    dataset_dir: str | Path,
    out_onnx: str | Path,
    step_dir: str | Path | None = None,
    epochs: int = 80,
    lr: float = 0.01,
    seed: int = 42,
    deflections: tuple[float, ...] = (0.04, 0.08),
    noise_levels: tuple[float, ...] = (0.0, 0.015),
    progress_cb=None,
    val_ratio: float = 0.2,
) -> dict:
    """Generate labeled dataset (if needed), train 7-class MeshGNN MLP with 80/20 validation, and export .onnx."""
    ds_dir = Path(dataset_dir)

    def _emit(msg: str) -> None:
        if progress_cb is not None:
            progress_cb(msg)

    _emit(f"[1/3] 正在生成带标签网格样本（STEP源={'内置合成库' if not step_dir else step_dir}）...")
    generate_labeled_dataset(ds_dir, step_dir=step_dir, deflections=deflections, noise_levels=noise_levels)

    manifest = json.loads((ds_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    x_list = []
    y_list = []
    for item in manifest:
        data = np.load(item["file"])
        md = _meshdata_from_arrays(data["vertices"], data["faces"])
        if len(md.faces) != len(data["primitive_labels"]):
            continue
        x_list.append(extract_face_features(md))
        y_list.append(data["primitive_labels"].astype(np.int64))

    X = np.vstack(x_list).astype(np.float32)
    y = np.concatenate(y_list).astype(np.int64)
    num_classes = len(CLASS_NAMES)

    rng = np.random.default_rng(seed)
    train_idx, val_idx = _stratified_train_val_split(y, val_ratio=val_ratio, rng=rng)
    X_train, y_train = X[train_idx], y[train_idx]
    X_val, y_val = X[val_idx], y[val_idx]

    _emit(
        f"[2/3] 48维图邻域特征提取完成：共 {len(X)} 个三角面片 "
        f"(训练 {len(X_train)} / 验证 {len(X_val)})，开始训练 FacePrimNet V2 ({epochs} 轮)..."
    )

    # Standardize features using training set statistics only (no leakage)
    mean = X_train.mean(axis=0)
    std = np.where(X_train.std(axis=0) < 1e-6, 1.0, X_train.std(axis=0))
    X_train_n = (X_train - mean) / std
    X_val_n = (X_val - mean) / std

    # Balanced class weights so minority classes (cone, fillet, torus) get strong gradient signal
    counts = np.bincount(y_train, minlength=num_classes).astype(np.float64)
    active_classes = max(1, int(np.sum(counts > 0)))
    class_weights = np.where(counts > 0, len(y_train) / (active_classes * np.maximum(counts, 1.0)), 0.0)
    sample_w = class_weights[y_train].astype(np.float32)
    sample_w /= float(sample_w.mean()) + 1e-12

    h1_dim, h2_dim = 96, 64
    W1 = (rng.normal(0, np.sqrt(2.0 / FEATURE_DIM), size=(FEATURE_DIM, h1_dim))).astype(np.float32)
    b1 = np.zeros(h1_dim, dtype=np.float32)
    W2 = (rng.normal(0, np.sqrt(2.0 / h1_dim), size=(h1_dim, h2_dim))).astype(np.float32)
    b2 = np.zeros(h2_dim, dtype=np.float32)
    W3 = (rng.normal(0, np.sqrt(2.0 / h2_dim), size=(h2_dim, num_classes))).astype(np.float32)
    b3 = np.zeros(num_classes, dtype=np.float32)

    params = [W1, b1, W2, b2, W3, b3]
    m_adam = [np.zeros_like(p) for p in params]
    v_adam = [np.zeros_like(p) for p in params]
    beta1, beta2, eps = 0.9, 0.999, 1e-8
    batch_size = 512
    n_train = len(X_train_n)
    step_t = 0

    best_val_f1 = -1.0
    best_params = [p.copy() for p in params]

    for epoch_idx in range(epochs):
        # Cosine learning rate schedule for stable late-epoch convergence
        cur_lr = lr * (0.1 + 0.9 * 0.5 * (1.0 + math.cos(math.pi * epoch_idx / max(1, epochs))))
        perm = rng.permutation(n_train)
        for start in range(0, n_train, batch_size):
            idx = perm[start : start + batch_size]
            xb = X_train_n[idx]
            yb = y_train[idx]
            wb = sample_w[idx]
            bs = len(idx)

            # Forward
            z1 = xb @ W1 + b1
            a1 = np.maximum(0.0, z1)
            z2 = a1 @ W2 + b2
            a2 = np.maximum(0.0, z2)
            logits = a2 @ W3 + b3
            logits_shift = logits - logits.max(axis=1, keepdims=True)
            exp_l = np.exp(logits_shift)
            probs = exp_l / exp_l.sum(axis=1, keepdims=True)

            # Backward (weighted cross-entropy + L2 weight decay)
            dlogits = probs.copy()
            dlogits[np.arange(bs), yb] -= 1.0
            dlogits *= (wb[:, None] / float(bs))

            gW3 = a2.T @ dlogits + 1e-4 * W3
            gb3 = dlogits.sum(axis=0)
            da2 = dlogits @ W3.T
            dz2 = da2 * (z2 > 0.0)

            gW2 = a1.T @ dz2 + 1e-4 * W2
            gb2 = dz2.sum(axis=0)
            da1 = dz2 @ W2.T
            dz1 = da1 * (z1 > 0.0)

            gW1 = xb.T @ dz1 + 1e-4 * W1
            gb1 = dz1.sum(axis=0)

            grads = [gW1, gb1, gW2, gb2, gW3, gb3]
            step_t += 1
            for k in range(len(params)):
                m_adam[k] = beta1 * m_adam[k] + (1.0 - beta1) * grads[k]
                v_adam[k] = beta2 * v_adam[k] + (1.0 - beta2) * (grads[k] ** 2)
                m_hat = m_adam[k] / (1.0 - beta1 ** step_t)
                v_hat = v_adam[k] / (1.0 - beta2 ** step_t)
                params[k] -= cur_lr * m_hat / (np.sqrt(v_hat) + eps)

        if (epoch_idx + 1) % 5 == 0 or epoch_idx == epochs - 1:
            val_preds_ep = _forward_preds(X_val_n, W1, b1, W2, b2, W3, b3)
            val_f1_ep = _compute_classification_metrics(y_val, val_preds_ep, CLASS_NAMES)["macro_f1"]
            if val_f1_ep >= best_val_f1:
                best_val_f1 = val_f1_ep
                best_params = [p.copy() for p in params]

        if progress_cb is not None and ((epoch_idx + 1) % 20 == 0 or epoch_idx == 0 or epoch_idx == epochs - 1):
            tr_preds_ep = _forward_preds(X_train_n, W1, b1, W2, b2, W3, b3)
            va_preds_ep = _forward_preds(X_val_n, W1, b1, W2, b2, W3, b3)
            tr_acc_ep = float(np.mean(tr_preds_ep == y_train))
            va_acc_ep = float(np.mean(va_preds_ep == y_val)) if len(y_val) > 0 else 0.0
            _emit(
                f"  Epoch {epoch_idx + 1:>3}/{epochs} | "
                f"训练准确率: {tr_acc_ep * 100:.2f}% | 验证准确率: {va_acc_ep * 100:.2f}%"
            )

    # Restore best validation checkpoint
    W1, b1, W2, b2, W3, b3 = best_params

    # Final evaluation on train & stratified validation sets
    train_preds = _forward_preds(X_train_n, W1, b1, W2, b2, W3, b3)
    train_acc = float(np.mean(train_preds == y_train)) if len(y_train) > 0 else 0.0

    val_preds = _forward_preds(X_val_n, W1, b1, W2, b2, W3, b3)
    val_metrics = _compute_classification_metrics(y_val, val_preds, CLASS_NAMES)

    f1_summary = ", ".join(f"{k}={v:.4f}" for k, v in val_metrics["per_class_f1"].items())
    _emit(
        f"  验证集汇总 (80/20分层切分, val={len(X_val)}面片) | "
        f"val_accuracy={val_metrics['accuracy'] * 100:.2f}% | "
        f"val_macro_f1={val_metrics['macro_f1']:.4f} | "
        f"每类F1: {f1_summary}"
    )

    out_path = Path(out_onnx)
    _emit("[3/3] 正在导出并校验标准 opset-17 ONNX 图 (48->96->64->7)...")
    _export_mlp_to_onnx(out_path, mean, std, W1, b1, W2, b2, W3, b3)
    size_kb = out_path.stat().st_size / 1024.0

    return {
        "onnx_path": str(out_path),
        "model_size_kb": round(size_kb, 2),
        "num_train_faces": int(len(X_train)),
        "num_val_faces": int(len(X_val)),
        "train_accuracy": round(train_acc, 4),
        "val_accuracy": val_metrics["accuracy"],
        "val_macro_f1": val_metrics["macro_f1"],
        "per_class_f1": val_metrics["per_class_f1"],
        "confusion_matrix": val_metrics["confusion_matrix"],
    }
