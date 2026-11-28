import numpy as np
import pytest

from partsmaker3d.core.mesh_import import load_model
from partsmaker3d.core.units import Unit
from partsmaker3d.project import operations as ops
from partsmaker3d.project.document import Document
from partsmaker3d.project.project_manager import ProjectError, open_project, save_project


def imported(path, **opts):
    doc = Document()
    result = load_model(str(path))
    options = ops.ImportOptions(**opts)
    ops.apply_import(doc, result, options, ops.prepare_import(result, options))
    return doc


def test_ai_model_pipeline_height_and_orientation(models):
    doc = imported(models / "boneco_teste.glb", y_up_to_z_up=True, target_height_mm=100)
    (part,) = doc.parts
    assert np.isclose(part.extents[2], 100.0)
    assert np.isclose(part.extents[0], 59.85, atol=0.05)  # proporção mantida
    # o original guardado continua como foi lido (Y para cima, ~2 unidades)
    assert np.isclose(doc.original_parts[0].mesh.extents[1], 2.0, atol=1e-3)


def test_unit_conversion_is_explicit(tmp_path):
    import trimesh
    trimesh.creation.box((1, 2, 3)).export(tmp_path / "cm.stl")
    assert np.allclose(imported(tmp_path / "cm.stl").parts[0].extents, [1, 2, 3])
    assert np.allclose(imported(tmp_path / "cm.stl", file_unit=Unit.CM).parts[0].extents, [10, 20, 30])


def test_undo_redo_and_original_preserved(models):
    doc = imported(models / "boneco_com_defeitos.stl")
    repaired = doc.parts[0].mesh
    assert doc.history.can_undo()
    ops.rename_part(doc, doc.parts[0].id, "Boneco")
    ops.scale_uniform(doc, [doc.parts[0].id], 2.0)
    assert np.isclose(doc.parts[0].extents[2], 200)
    doc.undo()
    assert np.isclose(doc.parts[0].extents[2], 100)
    assert doc.parts[0].mesh is repaired
    doc.undo()
    assert doc.parts[0].name != "Boneco"
    doc.redo()
    assert doc.parts[0].name == "Boneco"
    ops.restore_original(doc)
    assert not doc.parts[0].mesh.is_watertight  # voltou ao original com defeitos


def test_split_components(models):
    doc = imported(models / "pecas_separadas.obj")
    n = ops.split_part_components(doc, doc.parts[0].id)
    assert n == 3 and len(doc.parts) == 3
    assert all(p.mesh.is_watertight for p in doc.parts)
    doc.undo()
    assert len(doc.parts) == 1


def test_save_and_open_roundtrip(tmp_path, models):
    doc = imported(models / "pecas_separadas.obj")
    ops.split_part_components(doc, doc.parts[0].id)
    ops.rename_part(doc, doc.parts[1].id, "Espada")
    ops.set_visible(doc, doc.parts[2].id, False)
    path = save_project(doc, str(tmp_path / "meu_projeto"))
    assert path.endswith(".pm3d") and not doc.dirty
    back = open_project(path)
    assert [p.name for p in back.parts] == [p.name for p in doc.parts]
    assert [p.visible for p in back.parts] == [True, True, False]
    for a, b in zip(doc.parts, back.parts):
        assert np.array_equal(a.mesh.vertices, b.mesh.vertices)  # sem perda de precisão
        assert np.array_equal(a.mesh.faces, b.mesh.faces)
    assert back.original.data == doc.original.data
    assert len(back.original_parts) == 1
    assert back.operations and back.operations[0]["operacao"].startswith("Importar")


def test_open_invalid_project(tmp_path):
    bad = tmp_path / "x.pm3d"
    bad.write_bytes(b"nada")
    with pytest.raises(ProjectError):
        open_project(str(bad))
