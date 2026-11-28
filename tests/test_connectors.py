"""Etapa 3: análise do contato, sugestões, geração/validação e integração com o projeto."""
import copy

import numpy as np
import pytest
import trimesh

from partsmaker3d.connectors.shapes import Connector, JointConfig
from partsmaker3d.connectors.suggest import base_config, suggest
from partsmaker3d.connectors.tolerance import BUILTIN, FIT_PRESS, get_profile
from partsmaker3d.core.mesh_import import load_model
from partsmaker3d.cutting.plane_cut import PlaneControls, plane_from_controls
from partsmaker3d.project import operations as ops
from partsmaker3d.project.document import Document
from partsmaker3d.project.project_manager import open_project, save_project

PLA = get_profile("PLA")


def _doc_from_mesh(mesh, name="peça"):
    from partsmaker3d.core.part import Part
    doc = Document()
    doc.apply("Importar", doc.state.with_parts([Part(name=name, mesh=mesh, color=(0.8, 0.8, 0.8))]))
    return doc


def _cut(doc, axis="z", pos=None):
    p = doc.parts[0]
    lo, hi = p.mesh.bounds
    pos = (lo[2] + hi[2]) / 2 if pos is None else pos
    res = ops.compute_cut(p, plane_from_controls(p.mesh.bounds, PlaneControls(axis, pos)))
    assert res.valid
    ops.apply_cut(doc, p.id, res)
    return doc.state.valid_joints()[0]["id"]


@pytest.fixture
def boneco(models):
    doc = Document()
    r = load_model(str(models / "boneco_teste.glb"))
    o = ops.ImportOptions(y_up_to_z_up=True, target_height_mm=100)
    ops.apply_import(doc, r, o, ops.prepare_import(r, o))
    jid = _cut(doc, pos=53.0)  # pescoço
    return doc, jid


def test_analysis_and_suggestions_on_neck(boneco):
    doc, jid = boneco
    an = ops.analyze_joint(doc.state, jid)
    assert len(an.regions) == 1 and an.area > 50
    assert an.main.inscribed_radius > 3
    sug, msg = suggest(an, base_config(PLA))
    assert msg is None or isinstance(msg, str)
    assert len(sug) >= 3 and sug[0].recommended and not any(s.recommended for s in sug[1:])
    # contato arredondado: a recomendada impede a rotação (chave ou dois pinos)
    first = sug[0].config.connectors
    assert first[0].kind == "chave" or len(first) >= 2
    for s in sug:
        b = ops.build_connectors(doc.state, jid, s.config)
        assert b.valid, (s.title, [(c.label, c.detail) for c in b.checks if not c.ok])


def test_apply_swap_remove_undo_and_save(boneco, tmp_path):
    doc, jid = boneco
    before = {p.id: p.mesh.volume for p in doc.parts}
    an = ops.analyze_joint(doc.state, jid)
    sug, _ = suggest(an, base_config(PLA))
    cfg = sug[0].config
    ops.apply_connectors(doc, jid, cfg, ops.build_connectors(doc.state, jid, cfg))
    joint = doc.state.valid_joints()[0]
    pin_id = joint["b"] if cfg.pin_on == "b" else joint["a"]
    cav_id = joint["a"] if cfg.pin_on == "b" else joint["b"]
    after = {p.id: p.mesh.volume for p in doc.parts}
    assert after[pin_id] > before[pin_id] and after[cav_id] < before[cav_id]
    assert all(p.mesh.is_watertight and p.base_mesh is not None for p in doc.parts)

    # trocar o tipo sem refazer o corte: parte da malha base, não acumula
    cfg2 = sug[2].config
    ops.apply_connectors(doc, jid, cfg2, ops.build_connectors(doc.state, jid, cfg2))
    assert len(doc.parts) == 2
    assert JointConfig.from_dict(doc.state.valid_joints()[0]["encaixe"]).to_dict() == cfg2.to_dict()

    # salvar e reabrir mantém malha base e juntas
    path = save_project(doc, str(tmp_path / "t.pm3d"))
    back = open_project(path)
    assert back.state.valid_joints()[0]["encaixe"] == cfg2.to_dict()
    assert all(p.base_mesh is not None for p in back.parts)

    # mover (rígido) as duas peças leva o encaixe junto
    ops.place_on_floor(doc)
    assert doc.state.valid_joints()[0]["encaixe"] is not None
    assert ops.build_connectors(doc.state, jid, cfg2).valid

    ops.remove_connectors(doc, jid)
    vols = {p.id: p.mesh.volume for p in doc.parts}
    assert np.allclose(sorted(vols.values()), sorted(before.values()))
    assert all(p.base_mesh is None for p in doc.parts)
    doc.undo()
    assert doc.state.valid_joints()[0]["encaixe"] is not None


def test_scaling_bakes_connectors(boneco):
    doc, jid = boneco
    an = ops.analyze_joint(doc.state, jid)
    cfg = suggest(an, base_config(PLA))[0][0].config
    ops.apply_connectors(doc, jid, cfg, ops.build_connectors(doc.state, jid, cfg))
    vol = sum(p.mesh.volume for p in doc.parts)
    ops.scale_uniform(doc, [p.id for p in doc.parts], 2.0)
    # escala muda a folga: o encaixe vira geometria fixa e a junta sai da lista
    assert not doc.state.valid_joints()
    assert np.isclose(sum(p.mesh.volume for p in doc.parts), vol * 8, rtol=1e-6)


def test_oversized_pin_is_rejected(boneco):
    doc, jid = boneco
    an = ops.analyze_joint(doc.state, jid)
    cfg = copy.deepcopy(suggest(an, base_config(PLA))[0][-1].config)
    c = an.main.center
    cfg.connectors = [Connector("cilindrico", c[0], c[1], diameter=16, height=10)]
    b = ops.build_connectors(doc.state, jid, cfg)
    assert not b.valid
    with pytest.raises(ValueError):
        ops.apply_connectors(doc, jid, cfg, b)
    assert doc.state.valid_joints()[0]["encaixe"] is None  # projeto não mudou


def test_tiny_contact_has_no_safe_solution():
    rod = trimesh.creation.cylinder(radius=1.5, height=30, sections=48)
    doc = _doc_from_mesh(rod, "haste")
    jid = _cut(doc, pos=0.0)
    an = ops.analyze_joint(doc.state, jid)
    sug, msg = suggest(an, base_config(PLA))
    assert not [s for s in sug if not any(c.kind == "ima" for c in s.config.connectors)]
    assert msg  # explica por que não cabe


def test_two_regions_get_one_connector_each():
    a = trimesh.creation.box((10, 10, 40))
    a.apply_translation((-12, 0, 0))
    b = trimesh.creation.box((10, 10, 40))
    b.apply_translation((12, 0, 0))
    top = trimesh.creation.box((34, 10, 10))
    top.apply_translation((0, 0, 25))
    legs = trimesh.boolean.union([a, b, top], engine="manifold")
    doc = _doc_from_mesh(legs, "pernas")
    jid = _cut(doc, pos=-5.0)
    an = ops.analyze_joint(doc.state, jid)
    assert len(an.regions) == 2
    sug, _ = suggest(an, base_config(PLA))
    assert len(sug[0].config.connectors) == 2
    assert ops.build_connectors(doc.state, jid, sug[0].config).valid


def test_flexible_material_never_press_fit():
    tpu = get_profile("TPU")
    assert tpu.flexible
    cfg = base_config(tpu, fit=FIT_PRESS)
    assert cfg.fit != FIT_PRESS and cfg.clearance == tpu.slide_clearance


def test_clearance_is_geometric(boneco):
    """A cavidade fica maior que o pino exatamente pela folga configurada."""
    doc, jid = boneco
    an = ops.analyze_joint(doc.state, jid)
    c = an.main.center
    results = {}
    for clr in (0.1, 0.3):
        cfg = base_config(PLA)
        cfg.clearance = clr
        cfg.connectors = [Connector("cilindrico", c[0], c[1], diameter=6, height=8)]
        b = ops.build_connectors(doc.state, jid, cfg)
        assert b.valid
        joint = doc.state.valid_joints()[0]
        cav = b.meshes[joint["a"]]
        results[clr] = cav.volume
    # mais folga = mais material removido da peça da cavidade
    assert results[0.1] > results[0.3]


def test_profiles_roundtrip(tmp_path):
    from partsmaker3d.connectors.tolerance import ToleranceProfile, load_profiles, save_user_profiles
    path = str(tmp_path / "p.json")
    mine = ToleranceProfile("Minha Ender", "PLA", 0.18, 0.06, 0.3, 1.2)
    save_user_profiles(list(BUILTIN) + [mine], path)
    names = [p.name for p in load_profiles(path)]
    assert "Minha Ender" in names and "PLA" in names
