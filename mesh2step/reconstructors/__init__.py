"""OCCT B-Rep face, feature, fillet, freeform, solid, and multi-body reconstructors."""

from .analytic_faces import evaluate_brep_deviation
from .base import FeatureReconstructor, ReconstructorPipeline, ReconstructorRegistry
from .brep_builder import build_ultra_safe_faceted_shape, reconstruct_brep
from .fillet_handler import FilletCandidate, apply_fillets_to_solid, detect_fillet_strips
from .freeform import build_freeform_plate_face
from .multi_body import fast_brep_deviation_kdtree, split_and_reconstruct_assembly
from .revolved import try_build_revolved_faces
from .solid_assembler import assemble_components_detailed, assemble_components_parallel
from .helical_pipe import try_build_helical_pipe_faces
from .intersecting_cylinders import try_build_intersecting_cylinder_faces
from .mesh_instancer import ComponentPrototypeGroup, find_mesh_component_instances, to_gp_trsf
from .torus_elbow import try_build_torus_elbow_faces

__all__ = [
    "FeatureReconstructor",
    "FilletCandidate",
    "ReconstructorPipeline",
    "ReconstructorRegistry",
    "apply_fillets_to_solid",
    "assemble_components_detailed",
    "assemble_components_parallel",
    "build_freeform_plate_face",
    "build_ultra_safe_faceted_shape",
    "detect_fillet_strips",
    "evaluate_brep_deviation",
    "fast_brep_deviation_kdtree",
    "reconstruct_brep",
    "split_and_reconstruct_assembly",
    "try_build_revolved_faces",
    "try_build_torus_elbow_faces",
]
