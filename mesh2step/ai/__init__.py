"""Offline AI dataset generation, feature extraction, training, and ONNX segmentation."""

from .dataset_gen import generate_labeled_dataset
from .features import CLASS_NAMES, FEATURE_DIM, extract_face_features
from .onnx_segmenter import DEFAULT_ONNX_PATH, OnnxFaceSegmenter

__all__ = [
    "CLASS_NAMES",
    "DEFAULT_ONNX_PATH",
    "FEATURE_DIM",
    "OnnxFaceSegmenter",
    "extract_face_features",
    "generate_labeled_dataset",
]
