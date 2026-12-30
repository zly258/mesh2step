"""Core data structures and pipeline configuration for Mesh2STEP v2.0."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np


class PrimitiveType(str, Enum):
    PLANE = "plane"
    CYLINDER = "cylinder"
    CONE = "cone"
    SPHERE = "sphere"
    TORUS = "torus"
    FILLET = "fillet"
    FREEFORM = "freeform"


@dataclass
class PipelineConfig:
    """Algorithmic thresholds for Phase 1 & Phase 2 reverse engineering."""

    # Phase 1: Segmentation & Fitting
    sharp_angle_deg: float = 36.0
    plane_grow_angle_deg: float = 0.5
    normal_grow_angle_deg: float = 34.0
    min_region_faces: int = 2
    min_region_area_ratio: float = 1e-4
    rms_threshold_mm: float = 0.05
    plane_preference_rms_mm: float = 0.015
    plane_preference_margin: float = 1.25
    cone_min_half_angle_deg: float = 1.5
    sewing_tolerance_mm: float = 0.05
    vertex_snap_max_mm: float = 0.5
    eval_sample_points: int = 200

    # Phase 2: Denoising, Regularization, Fillet & Freeform
    enable_denoising: bool = False
    denoise_iterations: int = 4
    denoise_sigma_r_deg: float = 20.0
    denoise_max_displacement_mm: float = 0.05
    scan_max_hole_diameter_mm: float = 50.0
    enable_spike_removal: bool = False
    spike_mad_thresh: float = 4.5
    fill_holes: bool = False
    enable_regularization: bool = True
    regularize_angle_tol_deg: float = 3.0
    regularize_coaxial_tol_mm: float = 0.2
    regularize_coplanar_tol_mm: float = 0.15
    enable_fillet_stripping: bool = True
    fillet_max_radius_mm: float = 8.0
    enable_freeform_fallback: bool = True
    safe_mode: bool = False
    enable_verified_reduced_reference: bool = False  # opt-in; requires optional desktop VTK
    enable_compound_split: bool = True
    auto_split_positive_stl: bool = True  # only independently closed, positive oriented source shells
    # Bound expensive speculative fitting of a single unresolved region.
    # Clean analytic fits on dense meshes are not subject to this cap.
    max_speculative_region_faces: int = 150000
    merge_coplanar_planes: bool = True
    recover_coarse_cylinders: bool = False  # opt-in: source may intentionally be polygonal
    coplanar_angle_tol_deg: float = 1.5
    coplanar_offset_tol_mm: float = 0.08
    unify_same_domain: bool = False

    # File length unit before conversion into millimeters: "auto" | "mm" | "cm" | "m".
    # auto uses the FBX UnitScaleFactor when present, and treats STL/OBJ/PLY as millimeters.
    input_unit: str = "auto"
    # STEP export style: "editable_regions" | "split_bodies" | "single_solid"
    step_export_style: str = "single_solid"
    step_schema: str = "AP214"  # "AP214" | "AP203" | "AP242"



@dataclass
class MeshData:
    """Normalized triangle mesh representation (units in mm)."""

    vertices: np.ndarray  # (N, 3) float64
    faces: np.ndarray  # (M, 3) int64
    face_normals: np.ndarray  # (M, 3) float64 unit vectors
    face_areas: np.ndarray  # (M,) float64
    face_centroids: np.ndarray  # (M, 3) float64
    face_adjacency: np.ndarray  # (K, 2) int64
    face_adjacency_angles: np.ndarray  # (K,) float64 radians
    face_adjacency_edges: np.ndarray  # (K, 2) int64 vertex indices
    sharp_edge_mask: np.ndarray  # (K,) bool
    bbox_diag: float
    is_watertight: bool
    preprocess_report: dict[str, Any] = field(default_factory=dict)
    source_vertices: np.ndarray | None = None
    source_faces: np.ndarray | None = None


@dataclass
class FaceRegion:
    """A connected surface patch segmented from the triangle mesh."""

    region_id: int
    face_indices: np.ndarray  # (K,) int64
    area: float
    mean_normal: np.ndarray  # (3,) float64
    boundary_loops: list[np.ndarray] = field(default_factory=list)
    neighbor_ids: set[int] = field(default_factory=set)


@dataclass
class PrimitiveFit:
    """Analytic or freeform surface fitting result for a single FaceRegion."""

    region_id: int
    ptype: PrimitiveType
    params: dict[str, Any]
    rms_error: float
    max_error: float
    inlier_ratio: float


@dataclass
class ReconstructionReport:
    """End-to-end conversion summary and acceptance metrics."""

    input_path: str
    output_step: str
    occ_backend: str
    num_vertices: int
    num_faces_in: int
    num_regions: int
    primitive_counts: dict[str, int]
    fit_rms_mm: float
    fit_max_mm: float
    brep_rms_mm: float
    brep_max_mm: float
    brep_valid: bool
    is_solid: bool
    volume_mm3: float
    elapsed_sec: float
    brep_p95_mm: float = 0.0
    brep_p99_mm: float = 0.0
    eval_mode: str = "hotspot"
    regularization_summary: dict[str, Any] = field(default_factory=dict)
    fillets_rebuilt: int = 0
    freeform_faces: int = 0
    recognized_features_summary: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    delivery_audit: dict[str, Any] = field(default_factory=dict)
    quality_grade: str = "C"
    analytic_fit_area_ratio: float = 0.0
    stage_seconds: dict[str, float] = field(default_factory=dict)
