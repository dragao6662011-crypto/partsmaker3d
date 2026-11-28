import numpy as np
import pytest
import trimesh

from partsmaker3d.cutting.plane_cut import (
    CutError, CutPlane, PlaneControls, controls_from_plane, cut_mesh, plane_from_controls, section_extents,
    side_names,
)
from partsmaker3d.project import operations as ops
from partsmaker3d.project.document import Document
from partsmaker3d.project.project_manager import open_project, save_project


def assert_valid(result, original):
    assert result.valid, [(c.label, c.detail) for c in result.checks if not c.ok]
    a, b = result.positive, result.negative
    assert a.is_watertight and b.is_watertight  # tampas fechadas
    assert a.volume > 0 and b.volume > 0
    assert np.isclose(a.volume + b.volume, original.volume, rtol=1e-6)
    lo = np.minimum(a.bounds[0], b.bounds[0])
    hi = np.maximum(a.bounds[1], b.bounds[1])
    assert np.allclose([lo, hi], original.bounds, atol=1e-6)  # escala original


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_cube_cut_on_each_axis(axis):
    cube = trimesh.creation.box((20, 30, 40))
    k = "xyz".index(axis)
    r = cut_mesh(cube, plane_from_controls(cube.bounds, PlaneControls(axis, 5.0)))
    assert_valid(r, cube)
    assert np.isclose(r.positive.bounds[0][k], 5.0) and np.isclose(r.negative.bounds[1][k], 5.0)
    # caixa cortada continua uma caixa: extensão exata
    assert np.isclose(r.positive.extents[k], cube.bounds[1][k] - 5.0)


def test_tilted_cut_sphere():
    s = trimesh.creation.icosphere(4, radius=10)
    plane = plane_from_controls(s.bounds, PlaneControls("z", 2.0, tilt_a=30, tilt_b=-20))
    r = cut_mesh(s, plane)
    assert_valid(r, s)
    assert plane.signed_distance(r.positive.vertices).min() > -1e-6
    assert plane.signed_distance(r.negative.vertices).max() < 1e-6


def test_flip_swaps_sides():
    cube = trimesh.creation.box((10, 10, 10))
    p1 = plane_from_controls(cube.bounds, PlaneControls("z", 2.0))
    p2 = plane_from_controls(cube.bounds, PlaneControls("z", 2.0, flipped=True))
    assert side_names(p1) == ("superior", "inferior")
    assert side_names(p2) == ("inferior", "superior")
    r1, r2 = cut_mesh(cube, p1), cut_mesh(cube, p2)
    assert np.isclose(r1.positive.volume, r2.negative.volume)


@pytest.mark.parametrize("c", [PlaneControls("z", 3, 10, -25), PlaneControls("x", -2, -40, 15, True),
                               PlaneControls("y", 1, 0, 60)])
def test_controls_roundtrip(c):
    bounds = np.array([[-10, -10, -10], [10, 10, 10]])
    back = controls_from_plane(bounds, plane_from_controls(bounds, c), prefer_axis=c.axis)
    assert back.axis == c.axis and back.flipped == c.flipped
    assert np.allclose([back.position, back.tilt_a, back.tilt_b], [c.position, c.tilt_a, c.tilt_b], atol=1e-6)


def test_plane_outside_and_open_mesh_errors():
    cube = trimesh.creation.box((10, 10, 10))
    with pytest.raises(CutError):
        cut_mesh(cube, CutPlane((0, 0, 50), (0, 0, 1)))
    s = trimesh.creation.icosphere(3, radius=5)
    holed = trimesh.Trimesh(s.vertices, s.faces[3:], process=False)
    with pytest.raises(CutError) as exc:
        cut_mesh(holed, CutPlane((0, 0, 0), (0, 0, 1)))
    assert exc.value.needs_repair


def test_section_size_at_neck(models):
    from partsmaker3d.core.mesh_import import load_model
    mesh = load_model(str(models / "boneco_com_defeitos.stl")).meshes[0].mesh
    import make_test_models
    boneco = make_test_models.funko_character(100)
    w, h = section_extents(boneco, CutPlane((0, 0, 53), (0, 0, 1)))
    assert 10 < h <= w < 25  # pescoço, bem menor que a cabeça (~46 mm)
    assert mesh is not None


def test_stage2_criterion_cut_character_head(models, tmp_path):
    """Critério da Etapa 2: importar um personagem, cortar a cabeça e obter
    duas malhas independentes e válidas."""
    from partsmaker3d.core.mesh_import import load_model
    doc = Document()
    res = load_model(str(models / "boneco_teste.glb"))
    opts = ops.ImportOptions(y_up_to_z_up=True, target_height_mm=100)
    ops.apply_import(doc, res, opts, ops.prepare_import(res, opts))
    body = doc.parts[0]
    plane = plane_from_controls(body.mesh.bounds, PlaneControls("z", 53.0))
    result = ops.compute_cut(body, plane)
    assert_valid(result, body.mesh)
    head_id, rest_id = ops.apply_cut(doc, body.id, result)
    head, rest = doc.state.part(head_id), doc.state.part(rest_id)
    assert head.name == "boneco - superior" and rest.name == "boneco - inferior"
    assert np.isclose(head.extents[2], 47.0, atol=0.01) and np.isclose(rest.extents[2], 53.0, atol=0.01)
    from partsmaker3d.core.mesh_validation import analyze_mesh
    for p in (head, rest):
        rep = analyze_mesh(p.mesh)
        assert rep.printable and rep.components == 1, rep.issues
    assert len(doc.cuts) == 1 and doc.cuts[0]["plano"]["normal"] == [0.0, 0.0, 1.0]

    # desfazer volta à peça inteira e remove o registro do corte
    doc.undo()
    assert len(doc.parts) == 1 and doc.parts[0].mesh is body.mesh and doc.cuts == []
    doc.redo()
    assert len(doc.parts) == 2 and len(doc.cuts) == 1

    # o corte fica salvo no projeto
    back = open_project(save_project(doc, str(tmp_path / "cabeca")))
    assert len(back.parts) == 2 and back.cuts[0]["peca"] == "boneco"


def test_invalid_cut_is_not_applied():
    doc = Document()
    from partsmaker3d.core.part import Part
    cube = trimesh.creation.box((10, 10, 10))
    doc.apply("x", doc.state.with_parts([Part("cubo", cube)]))
    r = cut_mesh(cube, CutPlane((0, 0, 1), (0, 0, 1)))
    r.checks[0].ok = False
    with pytest.raises(ValueError):
        ops.apply_cut(doc, doc.parts[0].id, r)
    assert len(doc.parts) == 1
