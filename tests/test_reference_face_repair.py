from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopAbs import TopAbs_FACE

from mesh2step.core.occ_compat import as_face
from mesh2step.export.reference_face_repair import (
    pack_orientable_reference, recover_missing_native_faces,
)
from mesh2step.export.step_audit import audit_shape, _shape_map, _map_items
from mesh2step.export.step_exporter import export_step


def _faces(shape):
    return [as_face(f) for f in _map_items(_shape_map(shape, TopAbs_FACE))]


def test_reference_orientation_pack_preserves_all_faces_and_no_solid():
    faces = _faces(BRepPrimAPI_MakeBox(2, 3, 4).Shape())
    faces[0] = as_face(faces[0].Reversed())
    shape, evidence = pack_orientable_reference(faces)
    qa = audit_shape(shape)
    assert qa["brep_valid"] and qa["num_faces"] == 6 and qa["free_edges"] == 0
    assert qa["num_solids"] == 0
    assert evidence["reoriented_faces"] == 1
    assert evidence["isolated_orientation_conflicts"] == 0


def test_restoration_uses_unique_native_face_not_synthetic_mesh(tmp_path, monkeypatch):
    from mesh2step.geometry import brep_sampling
    source = BRepPrimAPI_MakeBox(2, 3, 4).Shape()
    path = tmp_path / "candidate.step"
    export_step(source, path, use_xde=False)
    originals = _faces(source)
    genuine = brep_sampling._get_triangulation
    calls = [0]

    def missing_first(face, loc):
        calls[0] += 1
        if calls[0] == 1:
            return None
        return genuine(face, loc)

    monkeypatch.setattr(brep_sampling, "_get_triangulation", missing_first)
    result = recover_missing_native_faces(path, originals, .001)
    assert result is not None
    restored, evidence = result
    qa = audit_shape(restored)
    assert qa["brep_valid"] and qa["num_faces"] == 6
    assert qa["num_solids"] == 0
    assert evidence["restored_unmeshed_faces"] == 1
    # Duplicate all possible matches for the first candidate face: must
    # reject instead of choosing by order or creating missing geometry.
    from mesh2step.export.step_audit import read_step_shape
    first = _faces(read_step_shape(path))[0]
    calls[0] = 0
    assert recover_missing_native_faces(path, [first] * 6, .001) is None
