import numpy as np
import pytest
import trimesh

from partsmaker3d.core.mesh_import import ImportError_, detect_format, load_model


@pytest.mark.parametrize("ext", ["stl", "obj", "ply", "glb", "3mf"])
def test_formats_roundtrip_dimensions(tmp_path, ext):
    box = trimesh.creation.box((10, 20, 30))
    path = tmp_path / f"caixa.{ext}"
    box.export(path)
    r = load_model(str(path))
    assert r.format == ext
    assert np.allclose(r.extents, [10, 20, 30], atol=1e-4)  # escala preservada
    assert r.face_count == 12


def test_gltf_with_external_buffer(tmp_path):
    box = trimesh.creation.box((5, 6, 7))
    files = trimesh.Scene(box).export(file_type="gltf")
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    r = load_model(str(tmp_path / "model.gltf"))
    assert np.allclose(r.extents, [5, 6, 7])
    assert r.up_axis_guess == "Y"


def test_multiple_meshes_are_kept_separate(tmp_path):
    scene = trimesh.Scene()
    a = trimesh.creation.box((1, 1, 1))
    b = trimesh.creation.icosphere(radius=0.5)
    b.apply_translation([3, 0, 0])
    scene.add_geometry(a, node_name="cabeca", geom_name="cabeca")
    scene.add_geometry(b, node_name="corpo", geom_name="corpo")
    path = tmp_path / "duas.glb"
    scene.export(path)
    r = load_model(str(path))
    assert sorted(m.name for m in r.meshes) == ["cabeca", "corpo"]
    corpo = next(m for m in r.meshes if m.name == "corpo")
    assert np.allclose(corpo.mesh.centroid, [3, 0, 0], atol=1e-3)  # transformação do nó aplicada


def test_scene_node_transform_applied(tmp_path):
    scene = trimesh.Scene()
    m = np.eye(4)
    m[:3, 3] = [10, 0, 0]
    scene.add_geometry(trimesh.creation.box((1, 1, 1)), node_name="n", geom_name="g", transform=m)
    scene.export(tmp_path / "t.glb")
    r = load_model(str(tmp_path / "t.glb"))
    assert np.allclose(r.meshes[0].mesh.centroid, [10, 0, 0])


def test_ai_model_hints(models):
    r = load_model(str(models / "boneco_teste.glb"))
    assert r.up_axis_guess == "Y"
    assert r.scale_hint is not None  # ~2 unidades: avisa que ficaria minúsculo
    assert r.raw_bytes and len(r.raw_bytes) > 1000


def test_uv_seams_are_not_reported_as_holes(tmp_path):
    # Simula costuras de UV: vértices duplicados em posições idênticas
    s = trimesh.creation.icosphere(subdivisions=2, radius=5)
    unmerged = trimesh.Trimesh(s.vertices[s.faces].reshape(-1, 3),
                               np.arange(len(s.faces) * 3).reshape(-1, 3), process=False)
    path = tmp_path / "costura.obj"
    unmerged.export(path)
    r = load_model(str(path))
    from partsmaker3d.core.mesh_validation import analyze_mesh
    assert analyze_mesh(r.meshes[0].mesh).watertight


def test_errors():
    with pytest.raises(ImportError_):
        detect_format("x.fbx")
    with pytest.raises(ImportError_):
        load_model("/nao/existe.stl")
