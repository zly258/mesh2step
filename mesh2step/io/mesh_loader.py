"""Unified triangle mesh IO (STL / OBJ / PLY / OFF / FBX) and preprocessing."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import trimesh

from ..core.types import MeshData, PipelineConfig
from .denoising import bilateral_denoise_mesh, fill_mesh_holes, remove_outlier_spikes
from .fbx_loader import load_fbx_native

SUPPORTED_DIRECT_FORMATS: frozenset[str] = frozenset({".stl", ".obj", ".ply", ".off"})
SUPPORTED_BRIDGE_FORMATS: frozenset[str] = frozenset({".fbx"})
SUPPORTED_MESH_EXTS: frozenset[str] = SUPPORTED_DIRECT_FORMATS | SUPPORTED_BRIDGE_FORMATS


class FBXBackendNotFoundError(RuntimeError):
    """Raised when loading an .fbx file without any supported FBX conversion backend."""


def detect_fbx_backend() -> str | None:
    """Detect the first available FBX loading/conversion backend in the current environment.

    Checks in priority order:
    1. ``pyassimp`` Python package
    2. ``assimp`` CLI executable
    3. ``fbx2gltf`` / ``FBX2glTF`` CLI executable
    4. ``open3d`` Python package
    """
    if importlib.util.find_spec("pyassimp") is not None:
        return "pyassimp"
    if shutil.which("assimp") is not None:
        return "assimp"
    if shutil.which("fbx2gltf") is not None or shutil.which("FBX2glTF") is not None:
        return "fbx2gltf"
    if importlib.util.find_spec("open3d") is not None:
        return "open3d"
    return None


def _coerce_to_trimesh(loaded: Any, source_desc: str) -> trimesh.Trimesh:
    """Convert a trimesh.load result (Trimesh or Scene) into a single Trimesh."""
    if isinstance(loaded, trimesh.Trimesh):
        return loaded
    if isinstance(loaded, trimesh.Scene):
        if not loaded.geometry:
            raise ValueError(f"Scene from {source_desc} contains no geometry.")
        dumped = loaded.dump(concatenate=True)
        if isinstance(dumped, trimesh.Trimesh):
            return dumped
        if isinstance(dumped, list) and dumped:
            return trimesh.util.concatenate(dumped)
    raise ValueError(
        f"Expected a triangle mesh or scene from {source_desc}, got {type(loaded).__name__}"
    )


def _load_fbx_via_pyassimp(path: Path) -> trimesh.Trimesh:
    import pyassimp  # type: ignore[import-not-found]

    with pyassimp.load(str(path)) as scene:
        meshes: list[trimesh.Trimesh] = []
        for m in scene.meshes:
            verts = np.asarray(m.vertices, dtype=np.float64)
            faces = np.asarray(m.faces, dtype=np.int64)
            if len(verts) > 0 and len(faces) > 0:
                meshes.append(trimesh.Trimesh(vertices=verts, faces=faces, process=False))
        if not meshes:
            raise ValueError(f"FBX file {path} contains no triangle meshes.")
        return meshes[0] if len(meshes) == 1 else trimesh.util.concatenate(meshes)


def _load_fbx_via_assimp_cli(path: Path) -> trimesh.Trimesh:
    assimp_bin = shutil.which("assimp")
    if assimp_bin is None:
        raise FBXBackendNotFoundError("assimp CLI executable not found in PATH.")
    with tempfile.TemporaryDirectory(prefix="mesh2step_fbx_") as tmpdir:
        out_glb = Path(tmpdir) / "converted.glb"
        res = subprocess.run(
            [assimp_bin, "export", str(path), str(out_glb)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0 or not out_glb.exists():
            raise RuntimeError(
                f"assimp CLI failed to convert {path} (exit={res.returncode}): {res.stderr.strip()}"
            )
        loaded = trimesh.load(str(out_glb), force="mesh", process=False)
        return _coerce_to_trimesh(loaded, str(path))


def _load_fbx_via_fbx2gltf(path: Path) -> trimesh.Trimesh:
    cli_bin = shutil.which("fbx2gltf") or shutil.which("FBX2glTF")
    if cli_bin is None:
        raise FBXBackendNotFoundError("fbx2gltf / FBX2glTF executable not found in PATH.")
    with tempfile.TemporaryDirectory(prefix="mesh2step_fbx_") as tmpdir:
        out_base = Path(tmpdir) / "converted"
        res = subprocess.run(
            [cli_bin, "--binary", "-i", str(path), "-o", str(out_base)],
            capture_output=True,
            text=True,
            check=False,
        )
        out_glb = out_base.with_suffix(".glb")
        if res.returncode != 0 or not out_glb.exists():
            raise RuntimeError(
                f"fbx2gltf failed to convert {path} (exit={res.returncode}): {res.stderr.strip()}"
            )
        loaded = trimesh.load(str(out_glb), force="mesh", process=False)
        return _coerce_to_trimesh(loaded, str(path))


def _load_fbx_via_open3d(path: Path) -> trimesh.Trimesh:
    import open3d as o3d  # type: ignore[import-not-found]

    o3d_mesh = o3d.io.read_triangle_mesh(str(path))
    verts = np.asarray(o3d_mesh.vertices, dtype=np.float64)
    faces = np.asarray(o3d_mesh.triangles, dtype=np.int64)
    if len(verts) == 0 or len(faces) == 0:
        raise ValueError(f"Open3D loaded an empty mesh from FBX file: {path}")
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def load_mesh_with_fbx_bridge(path: str | Path) -> trimesh.Trimesh:
    """Load a triangle mesh from STL/OBJ/PLY/OFF/GLB/GLTF directly or FBX via backend bridge.

    Supported direct formats (via ``trimesh``):
        ``.stl``, ``.obj``, ``.ply``, ``.off``, ``.glb``, ``.gltf``

    Supported bridge format:
        ``.fbx`` (auto-detects ``pyassimp``, ``assimp`` CLI, ``fbx2gltf``, or ``open3d``;
        raises :class:`FBXBackendNotFoundError` with installation instructions if none is installed).
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Mesh file not found: {file_path}")

    ext = file_path.suffix.lower()
    if ext in SUPPORTED_DIRECT_FORMATS:
        loaded = trimesh.load(str(file_path), force="mesh", process=False)
        return _coerce_to_trimesh(loaded, str(file_path))

    if ext in SUPPORTED_BRIDGE_FORMATS:
        backend = detect_fbx_backend()
        if backend == "pyassimp":
            return _load_fbx_via_pyassimp(file_path)
        if backend == "assimp":
            return _load_fbx_via_assimp_cli(file_path)
        if backend == "fbx2gltf":
            return _load_fbx_via_fbx2gltf(file_path)
        if backend == "open3d":
            return _load_fbx_via_open3d(file_path)
        try:
            return load_fbx_native(file_path)
        except Exception:
            pass
        raise FBXBackendNotFoundError(
            f"Cannot load FBX file '{file_path.name}': no FBX bridge backend found "
            "(checked: pyassimp, assimp CLI, fbx2gltf, open3d). "
            "Install one of the following to enable FBX support:\n"
            "  - Ubuntu/Debian CLI: sudo apt-get install -y assimp-utils\n"
            "  - Python pyassimp:   pip install pyassimp (requires libassimp)\n"
            "  - FBX2glTF CLI:      install FBX2glTF and add 'fbx2gltf' to PATH\n"
            "  - Python Open3D:     pip install open3d\n"
            "Alternatively, export the model as .stl, .obj, .ply, .off, .glb, or .gltf."
        )

    supported_str = ", ".join(sorted(SUPPORTED_FORMATS))
    raise ValueError(
        f"Unsupported mesh format '{ext}' for '{file_path.name}'. "
        f"Supported formats: {supported_str}."
    )


def _trimesh_to_meshdata(mesh: trimesh.Trimesh, cfg: PipelineConfig) -> MeshData:
    """Preprocess an in-memory Trimesh component into MeshData (matching io_preprocess.py)."""
    mesh = mesh.copy()
    mesh.merge_vertices()

    areas = mesh.area_faces
    valid_mask = areas > 1e-10
    if not np.all(valid_mask):
        mesh.update_faces(valid_mask)
        mesh.remove_unreferenced_vertices()

    if cfg.fill_holes and not mesh.is_watertight:
        fill_mesh_holes(mesh)

    try:
        trimesh.repair.fix_winding(mesh)
        trimesh.repair.fix_normals(mesh)
    except Exception:
        pass

    if cfg.enable_denoising:
        mesh = bilateral_denoise_mesh(
            mesh,
            iterations=cfg.denoise_iterations,
            sigma_r_deg=cfg.denoise_sigma_r_deg,
        )
        try:
            trimesh.repair.fix_normals(mesh)
        except Exception:
            pass

    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    face_normals = np.asarray(mesh.face_normals, dtype=np.float64)
    norms = np.linalg.norm(face_normals, axis=1, keepdims=True)
    norms = np.where(norms < 1e-12, 1.0, norms)
    face_normals = face_normals / norms

    face_areas = np.asarray(mesh.area_faces, dtype=np.float64)
    face_centroids = vertices[faces].mean(axis=1)

    face_adjacency = np.asarray(mesh.face_adjacency, dtype=np.int64)
    face_adjacency_edges = np.asarray(mesh.face_adjacency_edges, dtype=np.int64)

    if len(face_adjacency) > 0:
        n0 = face_normals[face_adjacency[:, 0]]
        n1 = face_normals[face_adjacency[:, 1]]
        dots = np.clip(np.einsum("ij,ij->i", n0, n1), -1.0, 1.0)
        face_adjacency_angles = np.arccos(dots)
    else:
        face_adjacency_angles = np.zeros((0,), dtype=np.float64)

    sharp_rad = np.deg2rad(cfg.sharp_angle_deg)
    sharp_edge_mask = face_adjacency_angles >= sharp_rad

    bbox_min = vertices.min(axis=0)
    bbox_max = vertices.max(axis=0)
    bbox_diag = float(np.linalg.norm(bbox_max - bbox_min))

    return MeshData(
        vertices=vertices,
        faces=faces,
        face_normals=face_normals,
        face_areas=face_areas,
        face_centroids=face_centroids,
        face_adjacency=face_adjacency,
        face_adjacency_angles=face_adjacency_angles,
        face_adjacency_edges=face_adjacency_edges,
        sharp_edge_mask=sharp_edge_mask,
        bbox_diag=bbox_diag,
        is_watertight=bool(mesh.is_watertight),
    )


def load_and_preprocess(path: str | Path, cfg: PipelineConfig | None = None) -> MeshData:
    """Load STL/OBJ/PLY mesh, optionally fill holes and denoise, unify normals, and flag sharp edges."""
    cfg = cfg or PipelineConfig()
    mesh = load_mesh_with_fbx_bridge(path)
    if not isinstance(mesh, trimesh.Trimesh):
        raise ValueError(f"Expected a single triangle mesh from {path}, got {type(mesh).__name__}")

    mesh.merge_vertices()

    areas = mesh.area_faces
    valid_mask = areas > 1e-10
    if not np.all(valid_mask):
        mesh.update_faces(valid_mask)
        mesh.remove_unreferenced_vertices()

    if cfg.fill_holes and not mesh.is_watertight and len(mesh.faces) <= 20000:
        fill_mesh_holes(mesh)

    try:
        trimesh.repair.fix_winding(mesh)
        trimesh.repair.fix_normals(mesh)
    except Exception:
        pass

    if cfg.enable_denoising:
        mesh, _ = remove_outlier_spikes(mesh)
        mesh = bilateral_denoise_mesh(
            mesh,
            iterations=cfg.denoise_iterations,
            sigma_r_deg=cfg.denoise_sigma_r_deg,
        )
        try:
            trimesh.repair.fix_normals(mesh)
        except Exception:
            pass

    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    face_normals = np.asarray(mesh.face_normals, dtype=np.float64)
    norms = np.linalg.norm(face_normals, axis=1, keepdims=True)
    norms = np.where(norms < 1e-12, 1.0, norms)
    face_normals = face_normals / norms

    face_areas = np.asarray(mesh.area_faces, dtype=np.float64)
    face_centroids = vertices[faces].mean(axis=1)

    face_adjacency = np.asarray(mesh.face_adjacency, dtype=np.int64)
    face_adjacency_edges = np.asarray(mesh.face_adjacency_edges, dtype=np.int64)

    if len(face_adjacency) > 0:
        n0 = face_normals[face_adjacency[:, 0]]
        n1 = face_normals[face_adjacency[:, 1]]
        dots = np.clip(np.einsum("ij,ij->i", n0, n1), -1.0, 1.0)
        face_adjacency_angles = np.arccos(dots)
    else:
        face_adjacency_angles = np.zeros((0,), dtype=np.float64)

    sharp_rad = np.deg2rad(cfg.sharp_angle_deg)
    sharp_edge_mask = face_adjacency_angles >= sharp_rad

    bbox_min = vertices.min(axis=0)
    bbox_max = vertices.max(axis=0)
    bbox_diag = float(np.linalg.norm(bbox_max - bbox_min))

    return MeshData(
        vertices=vertices,
        faces=faces,
        face_normals=face_normals,
        face_areas=face_areas,
        face_centroids=face_centroids,
        face_adjacency=face_adjacency,
        face_adjacency_angles=face_adjacency_angles,
        face_adjacency_edges=face_adjacency_edges,
        sharp_edge_mask=sharp_edge_mask,
        bbox_diag=bbox_diag,
        is_watertight=bool(mesh.is_watertight),
    )
