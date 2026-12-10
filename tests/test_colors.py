"""Separar pelas cores do arquivo (textura, cor por face/vértice, 3MF pintado)."""
import io
import zipfile

import numpy as np
import pytest
import trimesh

from partsmaker3d.core.colors import ColorProbe, paint_state, probe_from_3mf
from partsmaker3d.core.mesh_import import load_model
from partsmaker3d.segmentation.color_parts import color_name, propose_by_color
from partsmaker3d.segmentation.labels import paint_mesh

SKIN = (230, 170, 120)
BLUE = (70, 110, 210)


def _doll():
    """Boneco fechado: cabeça (pele), tronco (azul) e pernas (pele), tudo ligado numa malha só."""
    from partsmaker3d.connectors.shapes import to_manifold, to_trimesh
    head = trimesh.creation.icosphere(subdivisions=4, radius=10).apply_translation([0, 0, 52])
    body = trimesh.creation.cylinder(radius=9, height=26, sections=48).apply_translation([0, 0, 32])
    legs = trimesh.creation.cylinder(radius=7, height=22, sections=48).apply_translation([0, 0, 11])
    m = to_manifold(head) + to_manifold(body) + to_manifold(legs)
    mesh = to_trimesh(m)
    z = mesh.triangles_center[:, 2]
    rgb = np.where(((z > 45) | (z < 19))[:, None], SKIN, BLUE).astype(np.uint8)
    rng = np.random.default_rng(3)
    noisy = np.clip(rgb.astype(int) + rng.integers(-10, 10, rgb.shape), 0, 255).astype(np.uint8)
    return mesh, noisy


def test_color_name():
    assert color_name(SKIN) == "Pele"
    assert color_name(BLUE) == "Azul"
    assert color_name((225, 200, 90)) == "Amarelo"
    assert color_name((20, 20, 20)) == "Preto"


def test_same_color_blocks_are_separate_parts():
    mesh, rgb = _doll()
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    pm = paint_mesh(mesh)
    seg = propose_by_color(pm, probe)
    names = [p.name for p in seg.parts]
    # pele de cima (cabeça) e pele de baixo (pernas), separadas pelo azul: duas partes, não uma
    assert names == ["Pele 1", "Azul", "Pele 2"]
    z = pm.triangles_center[:, 2]
    assert np.all(seg.labels[z > 50] == 0)
    assert np.all(seg.labels[(z > 25) & (z < 40)] == 1)
    assert np.all(seg.labels[z < 15] == 2)
    assert seg.parts[0].color != seg.parts[2].color  # tons diferentes para não parecerem uma peça


def test_colored_parts_split_into_closed_pieces():
    from partsmaker3d.segmentation.label_cut import split_by_labels
    mesh, rgb = _doll()
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    pm = paint_mesh(mesh)
    res = split_by_labels(pm, propose_by_color(pm, probe))
    assert res.valid and len(res.pieces) == 3
    assert all(m.is_watertight for _, m, _ in res.pieces)


def test_small_spots_join_surrounding_color():
    mesh, rgb = _doll()
    c = mesh.triangles_center
    spot = np.nonzero(np.linalg.norm(c - [0, -10, 52], axis=1) < 2.0)[0]  # olho: ~0,3% da área
    assert len(spot) > 10
    rgb = rgb.copy()
    rgb[spot] = (20, 20, 20)
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    seg = propose_by_color(paint_mesh(mesh), probe)
    assert len(seg.parts) == 3
    seg_keep = propose_by_color(paint_mesh(mesh), probe, min_percent=0.0)
    assert len(seg_keep.parts) >= 4


def test_probe_follows_transforms():
    mesh, rgb = _doll()
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    m = trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
    m[:3, :3] *= 2.0
    moved = mesh.copy().apply_transform(m)
    got = probe.transformed(m).face_colors(moved)
    assert np.array_equal(got, rgb)


def test_import_face_and_vertex_colored_ply(tmp_path):
    mesh, rgb = _doll()
    p = tmp_path / "face.ply"
    trimesh.Trimesh(mesh.vertices, mesh.faces, face_colors=np.c_[rgb, np.full(len(rgb), 255)],
                    process=False).export(p)
    r = load_model(str(p))
    assert r.has_colors
    probe = r.meshes[0].colors
    seg = propose_by_color(paint_mesh(r.meshes[0].mesh), probe)
    assert [x.name for x in seg.parts] == ["Pele 1", "Azul", "Pele 2"]


def test_import_textured_glb(tmp_path):
    from PIL import Image
    mesh, rgb = _doll()
    v = mesh.vertices[mesh.faces].reshape(-1, 3)
    f = np.arange(len(v)).reshape(-1, 3)
    tex = np.array([[SKIN, BLUE]], np.uint8)
    skin = (rgb[:, 0] > 150)
    uv = np.zeros((len(v), 2))
    uv[:, 0] = np.repeat(np.where(skin, 0.25, 0.75), 3)
    uv[:, 1] = 0.5
    mat = trimesh.visual.material.PBRMaterial(baseColorTexture=Image.fromarray(tex))
    p = tmp_path / "tex.glb"
    trimesh.Trimesh(v, f, visual=trimesh.visual.TextureVisuals(uv=uv, material=mat), process=False).export(p)
    r = load_model(str(p))
    assert r.has_colors
    fc = r.meshes[0].colors.face_colors(r.meshes[0].mesh)
    assert (np.abs(fc.astype(int) - SKIN).sum(axis=1) < 30).sum() == skin.sum()


def test_uncolored_file_has_no_colors(sphere, tmp_path):
    p = tmp_path / "s.stl"
    sphere.export(p)
    assert not load_model(str(p)).has_colors


def test_paint_state_codes():
    assert paint_state("4") == 1
    assert paint_state("8") == 2
    assert paint_state("0C") == 3
    assert paint_state("1C") == 4
    # triângulo dividido em 2 filhos (código 1), filhos "8" e "8": extrusora 2
    assert paint_state("881") == 2


def _3mf(tri_attrs, extra_res="", config=None):
    verts = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in
                    [(0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 10)])
    faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}" {tri_attrs[i]}/>' for i, (a, b, c) in enumerate(faces))
    model = ('<?xml version="1.0"?><model unit="millimeter" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<resources>{extra_res}<object id="1" type="model"><mesh><vertices>{verts}</vertices>'
             f'<triangles>{tris}</triangles></mesh></object></resources>'
             '<build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 5 0 0"/></build></model>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("3D/3dmodel.model", model)
        if config:
            zf.writestr("Metadata/project_settings.config", config)
    return buf.getvalue()


def test_3mf_basematerials():
    res = ('<basematerials id="5"><base name="a" displaycolor="#FF0000"/>'
           '<base name="b" displaycolor="#0000FF"/></basematerials>')
    data = _3mf(['pid="5" p1="0"', 'pid="5" p1="1"', 'pid="5" p1="1"', 'pid="5" p1="0"'], res)
    probe = probe_from_3mf(data)
    assert probe is not None and len(probe) == 4
    assert probe.rgb[0].tolist() == [255, 0, 0] and probe.rgb[1].tolist() == [0, 0, 255]
    assert np.isclose(probe.triangles[:, :, 0].min(), 5.0)  # transformação do item aplicada


def test_3mf_bambu_paint():
    cfg = '{"filament_colour": ["#FFFFFF", "#00FF00"]}'
    data = _3mf(['', 'paint_color="8"', 'paint_color="8"', ''], config=cfg)
    probe = probe_from_3mf(data)
    assert probe.rgb[0].tolist() == [255, 255, 255] and probe.rgb[1].tolist() == [0, 255, 0]


def test_project_keeps_colors(tmp_path):
    from partsmaker3d.core.part import Part
    from partsmaker3d.project.document import Document
    from partsmaker3d.project.project_manager import open_project, save_project
    mesh, rgb = _doll()
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    doc = Document()
    doc.apply("x", doc.state.with_parts([Part(name="Boneco", mesh=mesh, colors=probe)]))
    path = save_project(doc, str(tmp_path / "p"))
    back = open_project(path)
    got = back.parts[0].colors
    assert got is not None and np.array_equal(got.rgb, rgb)


def test_operations_carry_colors():
    from partsmaker3d.core.part import Part
    from partsmaker3d.project import operations as ops
    from partsmaker3d.project.document import Document
    mesh, rgb = _doll()
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    doc = Document()
    doc.apply("x", doc.state.with_parts([Part(name="Boneco", mesh=mesh, colors=probe)]))
    pid = doc.parts[0].id
    ops.rotate(doc, [pid], "x", 90)
    ops.scale_uniform(doc, [doc.parts[0].id], 2.0)
    p = doc.parts[0]
    assert np.array_equal(p.colors.face_colors(p.mesh), rgb)


def test_jagged_color_border_is_cut_straight():
    """Borda de cor serrilhada (textura) mas quase reta: o corte sai plano e liso."""
    from partsmaker3d.segmentation.label_cut import split_by_labels
    mesh, _ = _doll()
    v, f = trimesh.remesh.subdivide_to_size(mesh.vertices, mesh.faces, max_edge=1.0, max_iter=12)
    mesh = trimesh.Trimesh(v, f, process=False)
    mesh.merge_vertices()
    c = mesh.triangles_center
    ang = np.arctan2(c[:, 1], c[:, 0])
    top = 40 + 1.2 * np.sign(np.sin(10 * ang))  # dentes de 2,4 mm no tronco
    bottom = 12 + 1.2 * np.sign(np.sin(10 * ang))  # e nas pernas
    rgb = np.where(((c[:, 2] > top) | (c[:, 2] < bottom))[:, None], SKIN, BLUE).astype(np.uint8)
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    pm = paint_mesh(mesh)
    seg = propose_by_color(pm, probe)
    assert len(seg.parts) == 3 and len(seg.hints) == 2
    for h in seg.hints:
        assert abs(abs(h.normal[2]) - 1) < 0.02  # planos horizontais
    res = split_by_labels(pm, seg)
    assert res.valid and len(res.pieces) == 3 and len(res.joints) == 2
    assert not any("não é plana" in n for n in res.notes)
    # o tronco termina num plano: nenhum dente sobrando acima do corte
    body = next(m for n, m, _ in res.pieces if n == "Azul")
    top_z = body.vertices[:, 2].max()
    assert 38.5 < top_z < 41.5
    # e a tampa de cima é um disco plano inteiro (π·9² ≈ 254 mm²), sem degraus
    cap = (body.face_normals[:, 2] > 0.99) & (body.triangles_center[:, 2] > 38)
    assert abs(body.area_faces[cap].sum() - np.pi * 81) < 0.05 * np.pi * 81


def test_display_colors_fast_and_after_repair():
    mesh, rgb = _doll()
    probe = ColorProbe(mesh.triangles.astype(np.float32), rgb)
    assert probe.display_colors(mesh) is probe.rgb  # malha igual à do arquivo: sem busca
    sub = paint_mesh(mesh)  # malha diferente (subdividida): busca pelo centro mais próximo
    got = probe.display_colors(sub)
    z = sub.triangles_center[:, 2]
    assert (np.abs(got[z > 50].astype(int) - SKIN).sum(axis=1) < 40).all()
