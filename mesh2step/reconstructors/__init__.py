"""OCCT B-Rep face, feature, fillet, freeform, solid, and multi-body reconstructors."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "evaluate_brep_deviation": (".analytic_faces", "evaluate_brep_deviation"),
    "FeatureReconstructor": (".base", "FeatureReconstructor"),
    "ReconstructorPipeline": (".base", "ReconstructorPipeline"),
    "ReconstructorRegistry": (".base", "ReconstructorRegistry"),
    "build_ultra_safe_faceted_shape": (".brep_builder", "build_ultra_safe_faceted_shape"),
    "reconstruct_brep": (".brep_builder", "reconstruct_brep"),
    "FilletCandidate": (".fillet_handler", "FilletCandidate"),
    "apply_fillets_to_solid": (".fillet_handler", "apply_fillets_to_solid"),
    "detect_fillet_strips": (".fillet_handler", "detect_fillet_strips"),
    "build_freeform_plate_face": (".freeform", "build_freeform_plate_face"),
    "fast_brep_deviation_kdtree": (".multi_body", "fast_brep_deviation_kdtree"),
    "split_and_reconstruct_assembly": (".multi_body", "split_and_reconstruct_assembly"),
    "try_build_revolved_faces": (".revolved", "try_build_revolved_faces"),
    "assemble_components_detailed": (".solid_assembler", "assemble_components_detailed"),
    "assemble_components_parallel": (".solid_assembler", "assemble_components_parallel"),
    "try_build_helical_pipe_faces": (".helical_pipe", "try_build_helical_pipe_faces"),
    "try_build_intersecting_cylinder_faces": (".intersecting_cylinders", "try_build_intersecting_cylinder_faces"),
    "ComponentPrototypeGroup": (".mesh_instancer", "ComponentPrototypeGroup"),
    "find_mesh_component_instances": (".mesh_instancer", "find_mesh_component_instances"),
    "to_gp_trsf": (".mesh_instancer", "to_gp_trsf"),
    "try_build_torus_elbow_faces": (".torus_elbow", "try_build_torus_elbow_faces"),
}

__all__ = [
    "ComponentPrototypeGroup",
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
    "find_mesh_component_instances",
    "reconstruct_brep",
    "split_and_reconstruct_assembly",
    "to_gp_trsf",
    "try_build_helical_pipe_faces",
    "try_build_intersecting_cylinder_faces",
    "try_build_revolved_faces",
    "try_build_torus_elbow_faces",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is not None:
        mod_name, attr_name = target
        mod = importlib.import_module(mod_name, __name__)
        val = getattr(mod, attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
