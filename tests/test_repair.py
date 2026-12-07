import numpy as np
import trimesh

from partsmaker3d.core.mesh_import import load_model
from partsmaker3d.core.mesh_repair import RepairOptions, repair_mesh


def test_fill_holes_makes_watertight_and_keeps_volume(sphere, holed_sphere):
    before = holed_sphere.copy()
    rr = repair_mesh(holed_sphere)
    assert rr.after.printable
    assert rr.mesh is not holed_sphere
    # original intacto (a correção trabalha numa cópia)
    assert np.array_equal(holed_sphere.faces, before.faces)
    assert abs(rr.mesh.volume - sphere.volume) / sphere.volume < 0.01
    assert np.allclose(rr.mesh.bounds, sphere.bounds, atol=1e-6)  # escala intacta


def test_inverted_mesh_is_fixed(sphere):
    inv = sphere.copy()
    inv.invert()
    rr = repair_mesh(inv)
    assert rr.after.volume > 0 and rr.after.printable


def test_damaged_character_becomes_printable(models):
    r = load_model(str(models / "boneco_com_defeitos.stl"))
    mesh = r.meshes[0].mesh
    rr = repair_mesh(mesh)
    assert not rr.before.printable
    assert rr.before.holes == 6 and rr.before.duplicate_faces == 12
    assert rr.after.printable, rr.after.issues
    assert len(rr.mesh.faces) >= len(mesh.faces) - 12  # nada de redução de qualidade
    assert np.allclose(rr.mesh.extents, mesh.extents, atol=1e-6)


def test_clean_mesh_is_untouched(sphere):
    rr = repair_mesh(sphere)
    assert not rr.changed and rr.mesh is sphere


def test_large_holes_respect_limit(sphere):
    # remove uma calota grande
    keep = sphere.triangles_center[:, 2] < 8
    m = trimesh.Trimesh(sphere.vertices, sphere.faces[keep], process=False)
    rr = repair_mesh(m, RepairOptions(max_hole_edges=5))
    assert not rr.after.watertight
    assert any("grande" in a for a in rr.actions)
    rr2 = repair_mesh(m, RepairOptions(max_hole_edges=500))
    assert rr2.after.watertight


def test_fragment_removal_is_opt_in(sphere):
    crumb = trimesh.creation.box((0.05, 0.05, 0.05))
    crumb.apply_translation([0, 0, 15])
    m = trimesh.util.concatenate([sphere, crumb])
    assert repair_mesh(m).after.components == 2
    rr = repair_mesh(m, RepairOptions(remove_small_fragments=True))
    assert rr.after.components == 1


def test_fins_and_nonmanifold_are_fixed():
    """Faces soltas presas numa aresta (4 bordas + 2 não-manifold, como no barba.stl)."""
    s = trimesh.creation.icosphere(4, radius=10)
    V, F = list(s.vertices), list(s.faces)
    for k in (0, 500):
        a, b = s.faces[k][:2]
        V.append((s.vertices[a] + s.vertices[b]) / 2 + s.face_normals[k] * 2)
        F.append([a, b, len(V) - 1])
    m = trimesh.Trimesh(np.array(V), np.array(F), process=False)
    rr = repair_mesh(m)
    assert rr.before.boundary_edges == 4 and rr.before.nonmanifold_edges == 2
    assert rr.after.printable and rr.changed
