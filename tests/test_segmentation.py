"""Separar em partes: identificação automática, pintura e corte seguindo as cores."""
import numpy as np
import pytest
import trimesh

import make_test_models as mt
from partsmaker3d.connectors.suggest import base_config
from partsmaker3d.connectors.tolerance import get_profile
from partsmaker3d.core.part import Part
from partsmaker3d.project import operations as ops
from partsmaker3d.project.document import Document
from partsmaker3d.segmentation.auto import propose
from partsmaker3d.segmentation.brush import Painter
from partsmaker3d.segmentation.label_cut import split_by_labels
from partsmaker3d.segmentation.labels import PartLabel, Segmentation, paint_mesh


@pytest.fixture(scope="module")
def hair():
    m = paint_mesh(mt.funko_hair_base(100))
    return m, propose(m)


def _names(seg):
    return [p.name for p in seg.parts]


def test_paint_mesh_keeps_shape():
    m = mt.funko_character(100)
    pm = paint_mesh(m)
    assert pm.is_watertight and np.isclose(pm.volume, m.volume)
    assert pm.edges_unique_length.max() < m.edges_unique_length.max()


def test_proposal_finds_character_parts(hair):
    m, seg = hair
    names = _names(seg)
    for n in ("Cabeça", "Corpo", "Braço direito", "Braço esquerdo", "Perna direita", "Perna esquerda", "Base"):
        assert n in names, names
    assert (seg.labels >= 0).all() and not seg.notes
    c = m.triangles_center
    head = seg.labels == names.index("Cabeça")
    # o cabelo que desce ao lado do pescoço continua na cabeça
    assert c[head][:, 2].min() < 62
    # direito do personagem fica em -X
    assert c[seg.labels == names.index("Braço direito")][:, 0].mean() < 0


def test_neck_cut_does_not_cut_the_hair(hair):
    m, seg = hair
    res = split_by_labels(m, seg)
    assert res.valid and not res.notes, res.notes
    pieces = {n: p for n, p, _ in res.pieces}
    head, body = pieces["Cabeça"], pieces["Corpo"]
    assert head.is_watertight and body.is_watertight
    neck = next(s for s in res.slabs if {seg.parts[s.a].name, seg.parts[s.b].name} == {"Cabeça", "Corpo"})
    z_neck = neck.origin[2]
    assert head.bounds[0][2] < z_neck - 5  # mechas abaixo do plano do pescoço ficaram na cabeça
    assert neck.footprint.area() < 400  # só a seção do pescoço foi cortada
    assert np.isclose(sum(p.volume for p in pieces.values()), m.volume, rtol=2e-3)
    pairs = {frozenset((a, b)) for a, b, _ in res.joints}
    assert frozenset(("Cabeça", "Corpo")) in pairs and frozenset(("Perna direita", "Base")) in pairs


def test_joints_accept_connectors(hair):
    m, seg = hair
    res = split_by_labels(m, seg)
    doc = Document()
    doc.apply("Importar", doc.state.with_parts([Part(name="f", mesh=m, color=(0.8, 0.8, 0.8))]))
    ops.apply_split(doc, doc.parts[0].id, res)
    assert len(doc.parts) == len(res.pieces)
    neck = next(j for j in doc.state.valid_joints() if "Cabeça" in ops.joint_label(doc.state, j))
    an = ops.analyze_joint(doc.state, neck["id"])
    assert len(an.regions) == 1  # contato só no pescoço (o cabelo não encosta no corte)
    sug, _ = ops.suggest_connectors(doc.state, neck["id"], an, base_config(get_profile("PLA")))
    assert sug and ops.build_connectors(doc.state, neck["id"], sug[0].config).valid
    doc.undo()
    assert len(doc.parts) == 1


def test_new_color_becomes_a_part(hair):
    m, seg0 = hair
    seg = seg0.copy()
    c = m.triangles_center
    lo, hi = m.bounds
    vase = np.nonzero((c[:, 0] < lo[0] + 0.07 * (hi[0] - lo[0])) & (c[:, 2] < lo[2] + 0.4 * (hi[2] - lo[2])))[0]
    k = seg.add_part("Vaso")
    seg.labels[vase] = k
    res = split_by_labels(m, seg)
    names = [n for n, _, _ in res.pieces]
    assert "Vaso" in names and res.valid
    assert any("Vaso" in (a, b) for a, b, _ in res.joints)


def test_surface_patch_is_ignored_with_note():
    box = paint_mesh(trimesh.creation.box((20, 20, 20)))
    labels = np.zeros(len(box.faces), dtype=np.int32)
    c = box.triangles_center
    labels[(c[:, 2] > 9.9) & (np.abs(c[:, 0]) < 4) & (np.abs(c[:, 1]) < 4)] = 1  # mancha no topo
    seg = Segmentation(labels, [PartLabel("A", (1, 0, 0)), PartLabel("B", (0, 1, 0))])
    res = split_by_labels(box, seg)
    assert len(res.pieces) == 1 and res.notes
    assert not res.valid  # menos de duas peças: nada é aplicado


def test_two_capsules_cut_at_painted_ring():
    cap = trimesh.creation.capsule(height=40, radius=5, count=[32, 32])
    m = paint_mesh(cap)
    labels = (m.triangles_center[:, 2] > 3).astype(np.int32)
    # contorno torto de propósito: o corte real ainda é plano
    labels[(m.triangles_center[:, 2] > 1) & (m.triangles_center[:, 0] > 2)] = 1
    seg = Segmentation(labels, [PartLabel("Baixo", (1, 0, 0)), PartLabel("Cima", (0, 1, 0))])
    res = split_by_labels(m, seg)
    assert res.valid and len(res.pieces) == 2 and len(res.joints) == 1


def test_brush_tools():
    box = paint_mesh(trimesh.creation.box((20, 20, 20)))
    seg = Segmentation(np.zeros(len(box.faces), dtype=np.int32), [PartLabel("A", (1, 0, 0))])
    seg.add_part()
    p = Painter(box, seg)
    c = box.triangles_center
    top = np.nonzero(c[:, 2] > 9.99)[0]
    f = int(top[np.argmin(np.linalg.norm(c[top][:, :2], axis=1))])
    # pincel inteligente com raio enorme não passa da dobra de 90° do cubo
    smart = p.brush_faces(f, c[f], 50, max_angle=30)
    assert set(smart.tolist()) == set(top.tolist())
    # pincel normal com raio grande passa
    assert len(p.brush_faces(f, c[f], 50)) > len(top)
    # balde: preenche a face de cima inteira (até as dobras)
    p.begin_stroke()
    changed = p.paint(p.bucket_faces(f, 30), 1)
    assert set(changed.tolist()) == set(top.tolist())
    # apagar: volta para a parte vizinha
    p.begin_stroke()
    p.paint(top, -1)
    assert (seg.labels == 0).all()
    p.undo()
    assert (p.seg.labels[top] == 1).all()
    # laço / retângulo na tela (projeção ortográfica de cima)
    to_screen = lambda pts: pts[:, :2] * 10 + 500  # noqa: E731
    faces = p.polygon_faces([(450, 450), (550, 450), (550, 550), (450, 550)], to_screen,
                            np.array([0, 0, 100.0]), parallel_dir=np.array([0, 0, -1.0]))
    assert len(faces) and (c[faces][:, 2] > 9.99).all()


def test_remove_part_gives_area_to_neighbors(hair):
    m, seg0 = hair
    seg = seg0.copy()
    p = Painter(m, seg)
    k = _names(seg).index("Base")
    seg.remove_part(k, p.csr)
    assert "Base" not in _names(seg) and (seg.labels >= 0).all() and seg.labels.max() < len(seg.parts)


def test_hair_glued_to_body_follows_paint():
    """Cabelo colado nos ombros e nas costas: a fronteira cabeça/corpo não é plana.
    Antes ela era descartada como "mancha" e o corpo inteiro ia junto com a cabeça."""
    from scipy.spatial import cKDTree
    from partsmaker3d.segmentation.labels import PartLabel, Segmentation, paint_mesh
    groups = mt.funko_hair_fused_groups()
    names = list(groups)
    m = paint_mesh(mt.union([p for g in groups.values() for p in g]))
    c = m.triangles_center
    # "pinta" cada face com a parte da primitiva mais próxima (como o usuário faria)
    pts, owner = [], []
    for i, n in enumerate(names):
        for p in groups[n]:
            q = np.vstack([p.sample(15000, seed=1), p.vertices])
            pts.append(q)
            owner.append(np.full(len(q), i))
    _, idx = cKDTree(np.vstack(pts)).query(c)
    seg = Segmentation(np.concatenate(owner)[idx].astype(np.int32), [PartLabel(n, (0.5, 0.5, 0.5)) for n in names])
    res = split_by_labels(m, seg)
    assert res.valid, [(k.label, k.detail) for k in res.checks]
    vols = {n: p.volume for n, p, _ in res.pieces}
    assert set(vols) == set(names)
    assert vols["Corpo"] > 0.1 * m.volume  # o corpo não sumiu dentro da cabeça
    assert any("não é plana" in n for n in res.notes)
    assert not any("Não viraram" in n for n in res.notes)
    doc = Document()
    doc.apply("Importar", doc.state.with_parts([Part(name="f", mesh=m, color=(0.8, 0.8, 0.8))]))
    ops.apply_split(doc, doc.parts[0].id, res)
    head = [j for j in doc.state.valid_joints() if "Cabeça" in ops.joint_label(doc.state, j)]
    ok = 0
    for j in head:
        an = ops.analyze_joint(doc.state, j["id"])
        sug, _ = ops.suggest_connectors(doc.state, j["id"], an, base_config(get_profile("PLA")))
        ok += bool(sug)
    assert ok >= 1  # ainda há encaixe possível entre cabeça e corpo


def test_contour_tool_straight_cut():
    """Ferramenta Contorno: corte reto em volta só da perna; pinta entre dois cortes ou até a ponta."""
    from partsmaker3d.segmentation.labels import PartLabel, Segmentation, paint_mesh
    leg = mt._capsule(5, 40, (0, 0, 25))
    boot = trimesh.creation.cylinder(radius=6.2, height=12, sections=64)
    boot.apply_translation((0, 0, 6))
    leg2 = mt._capsule(5, 40, (16, 0, 25))  # outra perna: o corte não pode passar por ela
    body = mt._ellipsoid((22, 10, 12), (8, 0, 50))
    m = paint_mesh(mt.union([leg, boot, leg2, body]))
    seg = Segmentation(np.zeros(len(m.faces), np.int32), [PartLabel("A", (1, 0, 0)), PartLabel("B", (0, 1, 0))])
    p = Painter(m, seg)

    def at(pt, axis=None):
        _, f = p.tree.query(pt)
        return p.plane_ring(int(f), m.triangles_center[f], 2.0, axis)

    top = at(np.array([-5.0, 0, 20.0]))
    assert top is not None
    z = top.segments[:, :, 2]
    assert np.ptp(z) < 0.05  # linha reta (plano), não segue os triângulos
    assert top.segments[:, :, 0].max() < 6  # só a perna da esquerda
    low = at(np.array([-6.2, 0, 8.0]), axis=top.axis)  # reaproveita a direção
    assert low is not None and np.ptp(low.segments[:, :, 2]) < 0.05
    faces, msg, planes = p.fill_planes(top, low)
    zc = m.triangles_center[faces][:, 2]
    assert len(faces) and not msg and zc.min() > 7.5 and zc.max() < 20.5
    assert len(planes) == 2 and all(o == 0 for _, _, o in planes)
    # a separação corta exatamente nos planos do Contorno (reto e simétrico)
    from partsmaker3d.segmentation.slab import Slab
    p.paint(faces, 1)
    for origin, normal, other in planes:
        p.seg.hints.append(Slab(origin, normal, None, 1, other))
    res = split_by_labels(m, p.seg)
    assert res.valid
    zs = sorted(float(sl.origin[2]) for sl in res.slabs if {sl.a, sl.b} == {0, 1})
    assert len(zs) == 2 and abs(zs[0] - low.origin[2]) < 1e-6 and abs(zs[1] - top.origin[2]) < 1e-6
    p.undo_stack.clear()
    p.seg.labels[:] = 0
    p.seg.hints.clear()
    _, sole = p.tree.query([0, 0, 0.1])
    faces, msg, _ = p.fill_planes(top, None, int(sole))  # até a ponta (pé e bota)
    zc = m.triangles_center[faces][:, 2]
    assert len(faces) and zc.max() < 20.5 and zc.min() < 0.5
    _, head = p.tree.query([8, 0, 62])
    faces, msg, _ = p.fill_planes(top, None, int(head))  # o lado grande: recusado
    assert not len(faces) and msg


def test_contour_fixed_horizontal_direction():
    """Contorno com direção fixa (horizontal, padrão da tela): previsível e sempre fecha o anel,
    mesmo quando o plano passa exatamente por vértices da malha."""
    from partsmaker3d.segmentation.labels import PartLabel, Segmentation, paint_mesh
    leg = mt._capsule(5, 40, (0, 0, 25))
    leg2 = mt._capsule(5, 40, (16, 0, 25))
    body = mt._ellipsoid((22, 10, 12), (8, 0, 50))
    m = paint_mesh(mt.union([leg, leg2, body]))
    seg = Segmentation(np.zeros(len(m.faces), np.int32), [PartLabel("A", (1, 0, 0)), PartLabel("B", (0, 1, 0))])
    p = Painter(m, seg)
    up = np.array([0.0, 0, 1])

    def at(pt, axis):
        _, f = p.tree.query(pt)
        return p.plane_ring(int(f), np.asarray(pt, float), 2.0, axis, True)

    # plano exatamente na altura de um vértice da perna
    vz = m.vertices[(np.abs(m.vertices[:, 0]) < 6) & (m.vertices[:, 2] > 15) & (m.vertices[:, 2] < 25)][0, 2]
    a = at([5.0, 0, vz], up)
    b = at([5.0, 0, 10.0], up)
    assert a is not None and b is not None
    assert np.ptp(a.segments[:, :, 2]) < 1e-3 and a.segments[:, :, 0].max() < 6
    faces, msg, planes = p.fill_planes(a, b)
    zc = m.triangles_center[faces][:, 2]
    assert len(faces) and not msg and zc.min() > 9.5 and zc.max() < vz + 0.5
    # inclinada: a linha continua reta, só que torta
    t = np.array([0.0, np.sin(0.3), np.cos(0.3)])
    c = at([5.0, 0, 15.0], t)
    assert c is not None and np.abs((c.segments.reshape(-1, 3) - c.origin) @ t).max() < 1e-6


def test_wide_head_is_not_sliced():
    """Cabeça larga apoiada nos ombros: acha a cabeça e nunca fatia cabeça/pernas pelo plano do ombro."""
    from partsmaker3d.segmentation.labels import paint_mesh
    m = paint_mesh(mt.funko_wide_head())
    seg = propose(m)
    c = m.triangles_center
    names = [p.name for p in seg.parts]
    assert "Cabeça" in names
    head = seg.labels == names.index("Cabeça")
    assert c[head][:, 2].min() > 40  # a cabeça inteira, sem pedaços do tronco
    assert (c[:, 2] > 50)[~head].sum() == 0  # nada acima do queixo fica fora da cabeça
    for i, n in enumerate(names):
        if n.startswith("Braço"):
            z = c[seg.labels == i][:, 2]
            assert z.max() < 46 and z.min() > 10  # braço é só o braço (não a lateral da cabeça)
        if n.startswith("Perna"):
            x = c[seg.labels == i][:, 0]
            assert np.ptp(x) < 20  # perna inteira, sem faixas verticais


def test_split_never_repaints_overlapping_jacket():
    """Abas do paletó (azul) sobre a calça (amarela): o corte não pode levar as abas para a calça."""
    from scipy.spatial import cKDTree

    from partsmaker3d.segmentation.labels import PartLabel, Segmentation, paint_mesh
    pants = trimesh.creation.cylinder(radius=8, height=30, sections=64)
    pants.apply_translation((0, 0, 15))
    jacket = trimesh.creation.cylinder(radius=10, height=21, sections=64)
    jacket.apply_translation((0, 0, 34.5))
    flaps = []
    for x in (-6, 6):
        f = trimesh.creation.box((6, 3.5, 7.5))
        f.apply_translation((x, -8.6, 20.5))
        flaps.append(f)
    m = paint_mesh(mt.union([pants, jacket] + flaps))
    c = m.triangles_center
    blue = (c[:, 2] > 24.05) | ((np.abs(np.abs(c[:, 0]) - 6) <= 3.01) & (c[:, 1] < -8.0 + 1e-6) & (c[:, 2] > 16.7))
    lab = np.where(blue, 0, 1).astype(np.int32)
    seg = Segmentation(lab, [PartLabel("Terno", (0, 0, 1)), PartLabel("Calça", (1, 1, 0))])
    res = split_by_labels(m, seg)
    assert res.valid
    pants_piece = dict((n, p) for n, p, _ in res.pieces)["Calça"]
    d, idx = cKDTree(c).query(pants_piece.triangles_center)
    wrong = (lab[idx] == 0) & (d < 0.3)
    assert pants_piece.area_faces[wrong].sum() < 5.0  # nada do terno (abas) na calça (antes: ~120 mm²)
    # o corte é reto na linha da pintura (não segue os triângulos) e aceita encaixe
    planar = [pl for a, b, pl in res.joints if not pl.get("superficie")]
    assert planar and abs(planar[0]["normal"][2]) > 0.99 and abs(planar[0]["origem"][2] - 24.0) < 0.5
    doc = Document()
    doc.apply("Importar", doc.state.with_parts([Part(name="f", mesh=m, color=(0.8, 0.8, 0.8))]))
    ops.apply_split(doc, doc.parts[0].id, res)
    ok = 0
    for j in doc.state.valid_joints():
        an = ops.analyze_joint(doc.state, j["id"])
        sug, _ = ops.suggest_connectors(doc.state, j["id"], an, base_config(get_profile("PLA")))
        ok += bool(sug)
    assert ok >= 1


def test_wavy_paint_gets_flat_joint_with_connector():
    """Pintura ondulada (não reta): o corte segue a pintura só na borda e fica plano no miolo,
    com tampa lisa que aceita encaixe (antes: tampa em leque, serrilhada, sem encaixe)."""
    from partsmaker3d.segmentation.labels import PartLabel, Segmentation, paint_mesh
    cyl = trimesh.creation.cylinder(radius=8, height=40, sections=96)
    cyl.apply_translation((0, 0, 20))
    m = paint_mesh(cyl)
    c = m.triangles_center
    th = np.arctan2(c[:, 1], c[:, 0])
    lab = np.where(c[:, 2] > 20 + 2.5 * np.sin(3 * th), 0, 1).astype(np.int32)
    seg = Segmentation(lab, [PartLabel("Corpo", (0, 0, 1)), PartLabel("Perna", (1, 1, 0))])
    res = split_by_labels(m, seg)
    assert res.valid
    assert len(res.joints) == 1 and not res.joints[0][2].get("superficie")
    assert abs(res.joints[0][2]["normal"][2]) > 0.99
    doc = Document()
    doc.apply("Importar", doc.state.with_parts([Part(name="f", mesh=m, color=(0.8, 0.8, 0.8))]))
    ops.apply_split(doc, doc.parts[0].id, res)
    j = doc.state.valid_joints()[0]
    an = ops.analyze_joint(doc.state, j["id"])
    sug, _ = ops.suggest_connectors(doc.state, j["id"], an, base_config(get_profile("PLA")))
    assert sug


def test_brush_touch_up_wins_over_contour_line():
    """Contorno marcou a linha em z=20, depois o pincel levou o amarelo até o cinto (z=21,5):
    o corte vai para a pintura final, reto e liso (sem leque)."""
    from partsmaker3d.segmentation.labels import PartLabel, Segmentation, paint_mesh
    from partsmaker3d.segmentation.slab import Slab
    cyl = trimesh.creation.cylinder(radius=8, height=40, sections=96)
    cyl.apply_translation((0, 0, 20))
    m = paint_mesh(cyl)
    c = m.triangles_center
    lab = np.where(c[:, 2] > 20, 0, 1).astype(np.int32)
    seg = Segmentation(lab, [PartLabel("Corpo", (0, 0, 1)), PartLabel("Calça", (1, 1, 0))])
    seg.hints.append(Slab(np.array([0, 0, 20.0]), np.array([0, 0, 1.0]), None, 0, 1))
    seg.labels[(c[:, 2] > 20) & (c[:, 2] < 21.5)] = 1
    res = split_by_labels(m, seg)
    assert res.valid
    (_, _, pl), = res.joints
    assert not pl.get("superficie") and abs(pl["origem"][2] - 21.5) < 0.3
