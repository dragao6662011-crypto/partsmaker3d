import numpy as np
import trimesh

from partsmaker3d.core.mesh_validation import analyze_mesh, boundary_loops


def codes(report):
    return {i.code for i in report.issues}


def test_closed_sphere_is_printable(sphere):
    r = analyze_mesh(sphere)
    assert r.printable and r.problem_count == 0
    assert r.volume > 0 and r.components == 1


def test_holes_are_counted(holed_sphere):
    r = analyze_mesh(holed_sphere)
    assert r.holes == 3 and not r.watertight
    assert "holes" in codes(r) and not r.printable


def test_inverted_normals(sphere):
    inv = sphere.copy()
    inv.invert()
    r = analyze_mesh(inv)
    assert r.inverted and "inverted" in codes(r)


def test_inconsistent_winding(sphere):
    f = sphere.faces.copy()
    f[5] = f[5][::-1]
    r = analyze_mesh(trimesh.Trimesh(sphere.vertices, f, process=False))
    assert not r.winding_consistent and "winding" in codes(r)


def test_degenerate_duplicate_and_nonmanifold(sphere):
    f = np.vstack([sphere.faces, sphere.faces[:4], [[0, 0, 1]]])
    r = analyze_mesh(trimesh.Trimesh(sphere.vertices, f, process=False))
    assert r.duplicate_faces == 4
    assert r.degenerate_faces >= 1
    assert r.nonmanifold_edges > 0


def test_components_and_fragments(sphere):
    big = sphere.copy()
    far = trimesh.creation.box((15, 15, 15))
    far.apply_translation([40, 0, 0])
    crumb = trimesh.creation.box((0.1, 0.1, 0.1))
    crumb.apply_translation([0, 30, 0])
    r = analyze_mesh(trimesh.util.concatenate([big, far, crumb]))
    assert r.components == 3
    assert r.small_fragments == 1  # só a migalha é sujeira; a caixa grande não


def test_boundary_loops_split_pinched(sphere):
    # duas faces vizinhas só por um vértice -> dois buracos simples
    vf = sphere.vertex_faces[0]
    vf = vf[vf >= 0]
    a = vf[0]
    b = next(f for f in vf if len(set(sphere.faces[f]) & set(sphere.faces[a])) == 1)
    m = trimesh.Trimesh(sphere.vertices, np.delete(sphere.faces, [a, b], axis=0), process=False)
    loops = boundary_loops(m)
    assert sorted(len(lp) for lp in loops) == [3, 3]
