"""Offline ONNX Runtime face primitive classifier and AI-guided region segmenter."""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

import numpy as np
try:
    import onnxruntime as ort
except ImportError:
    ort = None

from ..geometry.segmentation import _build_face_graph, extract_boundary_loops as _extract_boundary_loops
from ..core.types import FaceRegion, MeshData, PipelineConfig
from .features import CLASS_NAMES, extract_face_features

DEFAULT_ONNX_PATH = Path(__file__).resolve().parent / "models" / "face_prim_net.onnx"


class OnnxFaceSegmenter:
    """Lightweight offline ONNX Runtime segmenter (supports CPU and DirectML)."""

    def __init__(self, model_path: str | Path | None = None) -> None:
        self.model_path = Path(model_path) if model_path is not None else DEFAULT_ONNX_PATH
        self.session = None
        self.input_name = ""
        if ort is None or not self.model_path.exists():
            return
        avail = ort.get_available_providers()
        providers = [p for p in ("DmlExecutionProvider", "CPUExecutionProvider") if p in avail]
        if not providers:
            providers = ["CPUExecutionProvider"]
        self.session = ort.InferenceSession(str(self.model_path), providers=providers)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name

    def predict_face_probs(self, mesh: MeshData) -> np.ndarray:
        """Run offline ONNX inference returning (M, 7) per-face class probabilities."""
        feats = extract_face_features(mesh)
        if len(feats) == 0:
            return np.zeros((0, len(CLASS_NAMES)), dtype=np.float32)
        probs = self.session.run([self.output_name], {self.input_name: feats})[0]
        return np.asarray(probs, dtype=np.float32)

    def segment_mesh(
        self, mesh: MeshData, cfg: PipelineConfig | None = None
    ) -> tuple[list[FaceRegion], dict[int, set[int]], np.ndarray]:
        """AI-guided region growing combining ONNX face class posteriors with sharp-edge geometry."""
        if self.session is None:
            from ..geometry.segmentation import segment_mesh as _geom_segment_mesh
            return _geom_segment_mesh(mesh, cfg)
        cfg = cfg or PipelineConfig()
        probs = self.predict_face_probs(mesh)
        pred_cls = probs.argmax(axis=1)
        conf = probs.max(axis=1)

        num_faces = len(mesh.faces)
        adj = _build_face_graph(mesh)
        grow_rad = np.deg2rad(cfg.normal_grow_angle_deg)

        # Majority-vote smooth 1-ring class labels across non-sharp edges to remove isolated misclassifications
        smoothed_cls = pred_cls.copy()
        for i in range(num_faces):
            if conf[i] >= 0.85:
                continue
            votes: dict[int, float] = defaultdict(float)
            votes[int(pred_cls[i])] += float(conf[i])
            for nb, _ang, is_sharp in adj[i]:
                if not is_sharp:
                    votes[int(pred_cls[nb])] += float(conf[nb])
            smoothed_cls[i] = max(votes, key=votes.get)

        face_labels = np.full(num_faces, -1, dtype=np.int64)
        order = np.argsort(-mesh.face_areas)
        current_label = 0

        for seed in order:
            seed = int(seed)
            if face_labels[seed] != -1:
                continue
            seed_cls = int(smoothed_cls[seed])
            queue = deque([seed])
            face_labels[seed] = current_label
            while queue:
                u = queue.popleft()
                for v, ang, is_sharp in adj[u]:
                    if face_labels[v] != -1 or is_sharp:
                        continue
                    if ang > grow_rad:
                        continue
                    # Enforce class consistency when AI confidence is high (prevents plane/cylinder/fillet bleeding)
                    if int(smoothed_cls[v]) != seed_cls and conf[v] >= 0.75 and conf[u] >= 0.75:
                        continue
                    face_labels[v] = current_label
                    queue.append(v)
            current_label += 1

        # Absorb tiny fragment regions
        total_area = float(mesh.face_areas.sum())
        min_area = total_area * cfg.min_region_area_ratio
        changed = True
        while changed:
            changed = False
            unique_labels = np.unique(face_labels)
            if len(unique_labels) <= 1:
                break
            for lbl in unique_labels:
                f_idx = np.where(face_labels == lbl)[0]
                r_area = float(mesh.face_areas[f_idx].sum())
                if len(f_idx) >= cfg.min_region_faces and r_area >= min_area:
                    continue
                neighbor_scores: dict[int, float] = defaultdict(float)
                for u in f_idx:
                    for v, ang, is_sharp in adj[int(u)]:
                        n_lbl = int(face_labels[v])
                        if n_lbl == lbl:
                            continue
                        weight = (0.2 if is_sharp else 2.0) + max(0.0, float(np.cos(ang)))
                        neighbor_scores[n_lbl] += weight
                if neighbor_scores:
                    best_nb = max(neighbor_scores, key=neighbor_scores.get)
                    face_labels[f_idx] = best_nb
                    changed = True

        unique_labels = np.unique(face_labels)
        remap = {int(old): new for new, old in enumerate(unique_labels)}
        face_labels = np.asarray([remap[int(x)] for x in face_labels], dtype=np.int64)

        rag: dict[int, set[int]] = {i: set() for i in range(len(unique_labels))}
        for f0, f1 in mesh.face_adjacency:
            r0, r1 = int(face_labels[f0]), int(face_labels[f1])
            if r0 != r1:
                rag[r0].add(r1)
                rag[r1].add(r0)

        regions: list[FaceRegion] = []
        for rid in range(len(unique_labels)):
            f_idx = np.where(face_labels == rid)[0]
            r_area = float(mesh.face_areas[f_idx].sum())
            w_normal = (mesh.face_normals[f_idx] * mesh.face_areas[f_idx, None]).sum(axis=0)
            n_norm = float(np.linalg.norm(w_normal))
            mean_normal = w_normal / n_norm if n_norm > 1e-12 else mesh.face_normals[f_idx[0]]
            loops = _extract_boundary_loops(mesh, f_idx)
            regions.append(
                FaceRegion(
                    region_id=rid,
                    face_indices=f_idx,
                    area=r_area,
                    mean_normal=mean_normal,
                    boundary_loops=loops,
                    neighbor_ids=set(rag[rid]),
                )
            )
        return regions, rag, face_labels
