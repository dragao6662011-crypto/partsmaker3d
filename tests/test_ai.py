"""Fotos de vários ângulos e reconhecimento por IA (o teste da IA só roda com o modelo instalado)."""
import numpy as np
import pytest
import trimesh

from partsmaker3d.segmentation.ai import fill_labels
from partsmaker3d.segmentation.views import render, render_views


def _two_boxes():
    a = trimesh.creation.box((20, 20, 20))
    b = trimesh.creation.icosphere(subdivisions=3, radius=8)
    b.apply_translation((0, 0, 18))
    return trimesh.util.concatenate([a, b])


def test_render_knows_which_face_is_in_each_pixel():
    m = _two_boxes()
    v = render(m, [0, 1, 0], 256)
    assert v.image.shape == (256, 256, 3)
    seen = v.visible_faces()
    assert len(seen) > 50
    # todas as faces vistas estão viradas para a câmera
    assert (m.face_normals[seen] @ v.direction < 1e-6).all()
    # o centro de uma face grande da frente cai num pixel dela
    front = np.nonzero(m.face_normals @ v.direction < -0.99)[0]
    c = v.project(m.triangles_center[front[:1]])[0].astype(int)
    assert v.face_id[c[1], c[0]] in set(front.tolist())
    assert len(render_views(m, 128)) == 11


def test_fill_labels_takes_majority_around_hidden_patch():
    adj = np.array([[0, 1], [1, 2], [2, 3], [3, 4], [1, 5]])
    out = fill_labels(np.array([3, -1, -1, 7, 3, 3]), adj)
    assert out.tolist() == [3, 3, 3, 7, 3, 3]


@pytest.mark.skipif(not __import__("partsmaker3d.segmentation.sam", fromlist=["x"]).available(),
                    reason="modelo da IA não instalado (assets/models)")
def test_ai_click_selects_the_whole_ball_front_and_back():
    from partsmaker3d.segmentation.ai import AiViews
    m = _two_boxes()
    ai = AiViews(m, size=512)
    top = int(np.argmax(m.triangles_center[:, 2]))
    sel = ai.select(top)
    ball = m.triangles_center[:, 2] > 10.5
    got = np.zeros(len(m.faces), bool)
    got[sel] = True
    area = m.area_faces
    # quase toda a bola (inclusive as costas) e quase nada da caixa
    assert area[got & ball].sum() > 0.85 * area[ball].sum()
    assert area[got & ~ball].sum() < 0.1 * area[~ball].sum()


def test_group_parts_joins_arms_and_legs():
    from partsmaker3d.segmentation.ai import group_parts
    from partsmaker3d.segmentation.labels import PartLabel, Segmentation
    names = ["Cabeça", "Corpo", "Braço direito", "Braço esquerdo", "Perna direita", "Perna esquerda", "Base"]
    seg = Segmentation(np.array([0, 1, 2, 3, 4, 5, 6, -1], np.int32), [PartLabel(n, (0.5, 0.5, 0.5)) for n in names])
    out = group_parts(seg)
    assert [p.name for p in out.parts] == ["Cabeça", "Corpo", "Pernas", "Base"]
    assert out.labels.tolist() == [0, 1, 1, 1, 2, 2, 3, -1]


def test_two_shoes_on_the_floor_are_not_a_base():
    import sys
    sys.path.insert(0, "tools")
    import make_test_models as mt
    from partsmaker3d.segmentation.auto import propose
    body = trimesh.creation.capsule(height=30, radius=9)
    body.apply_translation((0, 0, 45))
    legs = []
    for x in (-5, 5):
        leg = trimesh.creation.cylinder(radius=3.5, height=30, sections=48)
        leg.apply_translation((x, 0, 17))
        shoe = trimesh.creation.box((8, 12, 4))
        shoe.apply_translation((x, 2, 2))
        legs += [leg, shoe]
    m = mt.union([body] + legs)
    seg = propose(m)
    assert "Base" not in [p.name for p in seg.parts]
