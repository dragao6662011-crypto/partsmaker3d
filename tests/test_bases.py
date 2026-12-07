"""Bases e totens: forma, inclinação, chanfro, textos em relevo e gravados."""
import math

import numpy as np
import pytest

from partsmaker3d.bases import fonts
from partsmaker3d.bases.base_builder import (
    BaseError, BaseSpec, TextSpec, body, build_base, spec_for_part, to_trimesh,
)
from partsmaker3d.project import operations as ops
from partsmaker3d.project.document import Document
from partsmaker3d.project.project_manager import open_project, save_project

needs_font = pytest.mark.skipif(fonts.default_font() is None, reason="nenhuma fonte instalada")


@pytest.mark.parametrize("shape", ["retangular", "redonda", "oval", "poligono", "totem"])
def test_shapes_are_closed_and_sized(shape):
    spec = BaseSpec(shape=shape, width=60, depth=40, height=10, chamfer=1.0, taper=5)
    mesh = to_trimesh(body(spec))
    assert mesh.is_watertight and mesh.volume > 0
    assert np.isclose(mesh.bounds[0][2], 0) and np.isclose(mesh.extents[2], 10)
    assert np.isclose(mesh.extents[0], 60, atol=1e-6)


def test_taper_and_chamfer_geometry():
    spec = BaseSpec(width=60, depth=40, height=10, taper=10, chamfer=2, chamfer_angle=45)
    mesh = to_trimesh(body(spec))
    top = mesh.vertices[np.isclose(mesh.vertices[:, 2], 10)]
    inset = (10 - 2) * math.tan(math.radians(10)) + 2  # inclinação até o ombro + chanfro
    assert np.isclose(top[:, 0].max(), 30 - inset, atol=1e-6)
    shoulder = mesh.vertices[np.isclose(mesh.vertices[:, 2], 8)]
    assert len(shoulder) and np.isclose(shoulder[:, 0].max(), 30 - (inset - 2), atol=1e-6)


def test_totem_lean_keeps_sole_flat():
    spec = BaseSpec.totem()
    spec.texts = []
    mesh = to_trimesh(body(spec))
    sole = mesh.vertices[np.isclose(mesh.vertices[:, 2], 0)]
    assert np.isclose(sole[:, 1].max() - sole[:, 1].min(), spec.depth, atol=1e-6)
    top = mesh.vertices[np.isclose(mesh.vertices[:, 2], spec.height)]
    assert top[:, 1].mean() > 10  # inclinado para trás (+Y)


@pytest.mark.parametrize("bad", [dict(chamfer=20), dict(taper=79, height=50), dict(width=0)])
def test_invalid_specs_are_refused(bad):
    with pytest.raises(BaseError):
        build_base(BaseSpec(**bad))


@needs_font
def test_relief_adds_and_engraving_removes_volume():
    plain = build_base(BaseSpec(width=80, depth=30, height=8))
    relief = build_base(BaseSpec(width=80, depth=30, height=8, texts=[TextSpec("ABC", size=10, depth=1.5)]))
    engraved = build_base(BaseSpec(width=80, depth=30, height=8,
                                   texts=[TextSpec("ABC", size=10, depth=1.5, mode="gravado")]))
    for r in (relief, engraved):
        assert r.mesh.is_watertight
    assert relief.volume > plain.volume + 10
    assert engraved.volume < plain.volume - 10
    assert np.isclose(relief.mesh.extents[2], 9.5, atol=1e-6)  # relevo de 1,5 mm sobre o topo
    assert np.isclose(engraved.mesh.extents[2], 8, atol=1e-6)
    # relevo e gravado do mesmo texto têm o mesmo volume de letras
    assert np.isclose(relief.volume - plain.volume, plain.volume - engraved.volume, rtol=0.02)


@needs_font
def test_text_on_front_and_accents():
    spec = BaseSpec(width=80, depth=30, height=12, taper=10, chamfer=1,
                    texts=[TextSpec("AÇÃO é", size=6, depth=1.0, face="frente")])
    r = build_base(spec)
    assert r.mesh.is_watertight and not r.warnings
    assert r.mesh.bounds[0][1] < -15 + 1e-6  # o relevo saiu pela frente (-Y)


@needs_font
def test_warnings_and_errors():
    wide = build_base(BaseSpec(texts=[TextSpec("TEXTO MUITO COMPRIDO", size=10)]))
    assert any("passa da borda" in w for w in wide.warnings)
    tiny = build_base(BaseSpec(texts=[TextSpec("abc", size=2)]))
    assert any("3 mm" in w for w in tiny.warnings)
    with pytest.raises(BaseError, match="atravessaria"):
        build_base(BaseSpec(height=5, texts=[TextSpec(mode="gravado", depth=5)]))
    with pytest.raises(BaseError, match="laterais retas"):
        build_base(BaseSpec(shape="redonda", texts=[TextSpec(face="frente")]))


@needs_font
def test_multiline_alignment():
    out = fonts.text_outline("UM\nDOIS", None, 10, align="esquerda")
    xs = np.vstack(out.contours)[:, 0]
    assert np.isclose(xs.min(), -out.width / 2, atol=1.5)
    assert out.height > 20


@needs_font
def test_document_create_edit_move_save(tmp_path):
    doc = Document()
    pid = ops.apply_base(doc, ops.compute_base(BaseSpec(texts=[TextSpec("OI")])))
    part = doc.state.part(pid)
    assert ops.is_base_part(part) and part.name == "Base - OI" and part.source == ops.BASE_SOURCE
    # mover mantém a base editável e atualiza a posição
    ops.place_on_floor(doc)
    spec = ops.base_spec_of(doc.state.part(pid))
    assert np.isclose(spec.center[2], 0)
    # editar substitui a peça no mesmo lugar da lista, num passo do histórico
    spec.texts[0].text = "TCHAU"
    ops.apply_base(doc, ops.compute_base(spec), replace_id=pid)
    assert len(doc.parts) == 1 and ops.base_spec_of(doc.parts[0]).texts[0].text == "TCHAU"
    doc.undo()
    assert ops.base_spec_of(doc.parts[0]).texts[0].text == "OI"
    doc.redo()
    # girar transforma em malha comum
    ops.rotate(doc, [pid], "x", 90)
    assert not ops.is_base_part(doc.parts[0])
    doc.undo()
    path = save_project(doc, str(tmp_path / "b.pm3d"))
    loaded = open_project(path)
    assert ops.base_spec_of(loaded.parts[0]).texts[0].text == "TCHAU"


def test_spec_for_part_sits_under_model():
    spec = spec_for_part(np.array([[-12, -8, 5], [12, 8, 105]]))
    assert spec.width >= 34 and spec.depth >= 26
    assert np.isclose(spec.center[2] + spec.height, 5)


def _figure():
    """Boneco simples: duas pernas (cilindros) e um corpo, com sola em z = 10."""
    import trimesh
    legs = [trimesh.creation.cylinder(radius=4, height=20, sections=48) for _ in range(2)]
    legs[0].apply_translation((-8, 0, 20))
    legs[1].apply_translation((8, 0, 20))
    body_ = trimesh.creation.box((30, 14, 20))
    body_.apply_translation((0, 0, 38))
    return trimesh.boolean.union(legs + [body_], engine="manifold")


def test_pocket_and_pins_follow_the_feet():
    fig = _figure()
    spec = spec_for_part(fig.bounds, target_id="boneco")
    spec.texts = []
    spec.pocket, spec.pins, spec.pocket_depth, spec.pin_height = True, True, 2.0, 6.0
    r = build_base(spec, fig)
    assert r.mesh.is_watertight and not r.warnings, r.warnings
    # base encostada: topo 2 mm acima da sola, fundo do rebaixo na sola
    assert np.isclose(r.spec.center[2] + spec.height, 10 + 2)
    assert len(r.figure_holes) == 2
    assert {round(h["x"]) for h in r.figure_holes} == {-8, 8}
    assert r.figure_mesh.is_watertight and r.figure_mesh.volume < fig.volume
    # o rebaixo tem o formato do pé: no centro do pé, entre o pino e a borda do pé há vazio na base
    from partsmaker3d.bases.base_builder import from_trimesh
    base = from_trimesh(r.mesh)
    probe = base.slice(11.0)  # dentro do rebaixo
    import manifold3d as mf
    ring = mf.CrossSection.circle(3.5, 48).translate((8, 0)) - mf.CrossSection.circle(2.5, 48).translate((8, 0))
    assert (ring ^ probe).area() < 0.05 * ring.area()
    # pino sobe acima do fundo do rebaixo
    assert r.mesh.bounds[1][2] > 10 + 5


def test_pins_rejected_on_tiny_feet_and_pocket_too_deep():
    import trimesh
    fig = trimesh.creation.cylinder(radius=1.2, height=10, sections=32)
    fig.apply_translation((0, 0, 5))
    spec = spec_for_part(fig.bounds, target_id="x")
    spec.texts, spec.pins = [], True
    r = build_base(spec, fig)
    assert any("pequeno demais" in w for w in r.warnings) and r.figure_mesh is None
    spec.pins, spec.pocket, spec.pocket_depth = False, True, spec.height
    with pytest.raises(BaseError, match="rebaixo"):
        build_base(spec, fig)


def test_document_pins_edit_and_restore(tmp_path):
    from partsmaker3d.core.part import Part
    doc = Document()
    fig = Part(name="boneco", mesh=_figure())
    doc.apply("add", doc.state.with_parts([fig]))
    spec = spec_for_part(fig.bounds, target_id=fig.id)
    spec.texts, spec.pins = [], True
    pid = ops.apply_base(doc, ops.compute_base(spec, ops.base_target(doc, spec)))
    f = doc.state.part(fig.id)
    assert f.fit_source is not None and f.mesh.volume < fig.mesh.volume
    # editar sem pinos: o boneco volta exatamente ao original
    spec2 = ops.base_spec_of(doc.state.part(pid))
    spec2.pins = False
    ops.apply_base(doc, ops.compute_base(spec2, ops.base_target(doc, spec2)), replace_id=pid)
    f = doc.state.part(fig.id)
    assert f.fit_source is None and np.isclose(f.mesh.volume, fig.mesh.volume)
    doc.undo()
    assert doc.state.part(fig.id).fit_source is not None
    # salvar/abrir mantém a malha sem furos
    loaded = open_project(save_project(doc, str(tmp_path / "p.pm3d")))
    assert np.isclose(loaded.state.part(fig.id).fit_source.volume, fig.mesh.volume)


def test_base_rotation():
    spec = BaseSpec(width=60, depth=20, height=5, rotation=90)
    r = build_base(spec)
    assert np.isclose(r.mesh.extents[0], 20) and np.isclose(r.mesh.extents[1], 60)
