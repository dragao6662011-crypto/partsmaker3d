"""Etapa 4: sugestão e execução dos cortes do Modo Funko."""
import numpy as np
import trimesh

import make_test_models as mt
from partsmaker3d.funko.auto_cuts import execute_funko, suggest_funko_cuts
from partsmaker3d.project import operations as ops
from partsmaker3d.project.document import Document
from partsmaker3d.core.part import Part


def test_suggests_neck_shoulders_and_hips():
    m = mt.funko_character(100)
    plan = suggest_funko_cuts(m)
    cuts = {c.key: c for c in plan.cuts}
    assert set(cuts) == {"cabeca", "braco_dir", "braco_esq", "pernas"}
    assert 48 < cuts["cabeca"].controls.position < 62  # pescoço do boneco
    assert 8 < cuts["pernas"].controls.position < 25
    assert cuts["braco_dir"].controls.position < 0 < cuts["braco_esq"].controls.position
    assert cuts["braco_dir"].controls.flipped and not cuts["braco_esq"].controls.flipped
    assert not plan.notes


def test_execute_gives_named_closed_pieces_and_volume():
    m = mt.funko_character(100)
    res = execute_funko(m, suggest_funko_cuts(m))
    names = [n for n, _ in res.pieces]
    assert names == ["Cabeça", "Corpo", "Braço direito", "Braço esquerdo", "Perna direita", "Perna esquerda"]
    assert all(p.is_watertight for _, p in res.pieces)
    assert np.isclose(sum(p.volume for _, p in res.pieces), m.volume, rtol=1e-3)
    pieces = dict(res.pieces)
    # direito/esquerdo do personagem (olhando de frente, o direito fica em -X)
    assert pieces["Braço direito"].centroid[0] < 0 < pieces["Braço esquerdo"].centroid[0]
    assert pieces["Perna direita"].centroid[0] < 0 < pieces["Perna esquerda"].centroid[0]
    assert len(res.joints) == 5 and not res.notes


def test_disabled_cut_is_skipped():
    m = mt.funko_character(100)
    plan = suggest_funko_cuts(m)
    plan.get("pernas").enabled = False
    plan.get("braco_esq").enabled = False
    names = [n for n, _ in execute_funko(m, plan).pieces]
    assert names == ["Cabeça", "Corpo", "Braço direito"]


def test_no_structure_means_no_forced_cuts():
    """Um bloco sem pescoço, braços ou pernas não recebe cortes inventados."""
    blob = trimesh.creation.capsule(height=30, radius=12)
    plan = suggest_funko_cuts(blob)
    assert not [c for c in plan.cuts if c.controls is not None]
    assert len(plan.notes) >= 3


def test_accessories_become_parts():
    m = mt.funko_character(100)
    sword = trimesh.creation.box((3, 3, 40))
    sword.apply_translation((40, 0, 20))
    combo = trimesh.util.concatenate([m, sword])
    plan = suggest_funko_cuts(combo)
    assert plan.cuts[0].key == "acessorios" and plan.cuts[0].count == 1
    names = [n for n, _ in execute_funko(combo, plan).pieces]
    assert "Acessório 1" in names and "Cabeça" in names


def test_apply_funko_one_undo_step_and_joints_work():
    m = mt.funko_character(100)
    doc = Document()
    doc.apply("Importar", doc.state.with_parts([Part(name="boneco", mesh=m, color=(0.8, 0.8, 0.8))]))
    part = doc.parts[0]
    res = ops.compute_funko(part, suggest_funko_cuts(m))
    ops.apply_funko(doc, part.id, res)
    assert len(doc.parts) == 6 and len(doc.state.valid_joints()) == 5
    # cada junta tem contato só com a sua região (as duas pernas ficam separadas)
    from partsmaker3d.connectors.suggest import base_config, suggest
    from partsmaker3d.connectors.tolerance import get_profile
    for j in doc.state.valid_joints():
        an = ops.analyze_joint(doc.state, j["id"])
        assert len(an.regions) == 1, ops.joint_label(doc.state, j)
        raw, _ = suggest(an, base_config(get_profile("PLA")))
        sug, _ = ops.suggest_connectors(doc.state, j["id"], an, base_config(get_profile("PLA")))
        assert sug and sug[0].recommended and len(sug) <= len(raw)  # só opções aprovadas
        assert ops.build_connectors(doc.state, j["id"], sug[0].config).valid
    doc.undo()
    assert len(doc.parts) == 1
