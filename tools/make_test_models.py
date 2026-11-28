"""Gera modelos de teste reais (geometria verdadeira, não simulada).

Uso:  python tools/make_test_models.py [pasta_destino]

Cria:
  boneco_teste.glb          personagem estilizado tipo Funko, malha única fechada,
                            Y para cima e sem unidade (≈2 de altura), como sai do Hunyuan3D
  boneco_com_defeitos.stl   o mesmo boneco em mm com buracos, faces invertidas e duplicadas
  pecas_separadas.obj       boneco com acessório e base como componentes desconectados
  funko_cabelo_base.stl     estilo Funko: cabeça grande, cabelo descendo até os ombros,
                            vaso na mão e base colada nos pés (tudo numa malha só)
"""
from __future__ import annotations

import os
import sys

import numpy as np
import trimesh

try:
    import manifold3d as mf
except ImportError:  # pragma: no cover
    mf = None


def _to_manifold(mesh: trimesh.Trimesh):
    return mf.Manifold(mf.Mesh(vert_properties=np.asarray(mesh.vertices, np.float32),
                               tri_verts=np.asarray(mesh.faces, np.uint32)))


def _from_manifold(m) -> trimesh.Trimesh:
    out = m.to_mesh()
    return trimesh.Trimesh(vertices=out.vert_properties[:, :3], faces=out.tri_verts, process=True)


def _ellipsoid(radii, center, subdiv=4):
    s = trimesh.creation.icosphere(subdivisions=subdiv, radius=1.0)
    s.apply_scale(radii)
    s.apply_translation(center)
    return s


def _capsule(radius, height, center, axis=(0, 0, 1), sections=48):
    c = trimesh.creation.capsule(height=height, radius=radius, count=[sections, sections])
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    c.apply_transform(trimesh.geometry.align_vectors([0, 0, 1], axis))
    c.apply_translation(center)
    return c


def funko_character(height_mm: float = 100.0) -> trimesh.Trimesh:
    """Boneco estilizado: cabeça grande, pescoço, tronco, braços e pernas, Z para cima, em mm."""
    if mf is None:
        raise RuntimeError("manifold3d é necessário para gerar o boneco de teste")
    parts = [
        _ellipsoid((22, 20, 21), (0, 0, 72)),          # cabeça
        _capsule(7, 8, (0, 0, 49)),                     # pescoço
        _ellipsoid((15, 11, 18), (0, 0, 34)),          # tronco
        _capsule(4.5, 18, (-19, 0, 36), axis=(-0.6, 0, -1)),  # braço esquerdo
        _capsule(4.5, 18, (19, 0, 36), axis=(0.6, 0, -1)),    # braço direito
        _capsule(6, 14, (-7, 0, 12)),                   # perna esquerda
        _capsule(6, 14, (7, 0, 12)),                    # perna direita
        _ellipsoid((3.5, 2.5, 4), (-8, -19, 74)),      # olho (relevo)
        _ellipsoid((3.5, 2.5, 4), (8, -19, 74)),
    ]
    acc = _to_manifold(parts[0])
    for p in parts[1:]:
        acc = acc + _to_manifold(p)
    mesh = _from_manifold(acc)
    mesh.apply_translation([0, 0, -mesh.bounds[0][2]])
    mesh.apply_scale(height_mm / mesh.extents[2])
    return mesh


def funko_wide_head() -> trimesh.Trimesh:
    """Funko com a cabeça larga apoiada nos ombros (quase sem pescoço) e uma maçã na mão."""
    parts = [
        _ellipsoid((24, 20, 22), (0, 0, 64)),
        _ellipsoid((14, 10, 16), (0, 0, 34)),
        _capsule(4.5, 18, (-16, 0, 30), axis=(-0.25, 0, -1)),
        _capsule(4.5, 18, (16, 0, 30), axis=(0.25, 0, -1)),
        _ellipsoid((5, 5, 4), (18, -6, 21)),
        _capsule(6, 14, (-7, 0, 12)), _capsule(6, 14, (7, 0, 12)),
        _ellipsoid((7, 11, 4), (-8, -3, 3)), _ellipsoid((7, 11, 4), (8, -3, 3)),
    ]
    mesh = union(parts)
    mesh.apply_translation([0, 0, -mesh.bounds[0][2]])
    return mesh


def funko_hair_base(height_mm: float = 100.0) -> trimesh.Trimesh:
    """Personagem estilo Funko difícil de separar com plano: o cabelo desce ao lado do
    pescoço até perto dos ombros, a mão segura um vaso e os pés estão colados numa base."""
    parts = [
        _ellipsoid((24, 21, 22), (0, 0, 78)),            # cabeça
        _ellipsoid((26, 22, 20), (0, 3, 84)),            # cabelo (calota)
        _capsule(5.5, 20, (-20, 4, 62), axis=(0.1, 0, 1)),   # mecha direita (desce até o ombro)
        _capsule(5.5, 20, (20, 4, 62), axis=(-0.1, 0, 1)),   # mecha esquerda
        _capsule(6.5, 6, (0, 0, 54)),                    # pescoço
        _ellipsoid((14, 10, 17), (0, 0, 38)),           # tronco
        _capsule(4.2, 15, (-18, -2, 37), axis=(-0.5, -0.2, -1)),  # braço direito (vaso)
        _capsule(4.2, 16, (18, 0, 37), axis=(0.45, 0, -1)),       # braço esquerdo
        _capsule(5.5, 12, (-6.5, 0, 17)),                # perna direita
        _capsule(5.5, 12, (6.5, 0, 17)),                 # perna esquerda
        _ellipsoid((3.5, 2.5, 4), (-9, -20, 80)),        # olhos
        _ellipsoid((3.5, 2.5, 4), (9, -20, 80)),
    ]
    vase = trimesh.creation.cylinder(radius=5.0, height=9, sections=48)
    vase.apply_translation((-23, -6, 27))
    base = trimesh.creation.cylinder(radius=24, height=4, sections=96)
    base.apply_translation((0, 0, 7.5))
    parts += [vase, base]
    acc = _to_manifold(parts[0])
    for p in parts[1:]:
        acc = acc + _to_manifold(p)
    mesh = _from_manifold(acc)
    mesh.apply_translation([0, 0, -mesh.bounds[0][2]])
    mesh.apply_scale(height_mm / mesh.extents[2])
    return mesh


def funko_hair_fused_groups() -> dict[str, list[trimesh.Trimesh]]:
    """Primitivas de um personagem com o cabelo COLADO nos ombros e nas costas, agrupadas
    pela parte que o usuário pintaria (cabeça com cabelo, corpo com braços e vaso, pernas, base).
    Aqui a fronteira cabeça/corpo não é um anel plano no pescoço."""
    vase = trimesh.creation.cylinder(radius=5.0, height=9, sections=48)
    vase.apply_translation((-23, -6, 27))
    base = trimesh.creation.cylinder(radius=24, height=4, sections=96)
    base.apply_translation((0, 0, 7.5))
    return {
        "Cabeça": [_ellipsoid((24, 21, 22), (0, 0, 78)), _ellipsoid((26, 22, 20), (0, 3, 84)),
                   _capsule(5.5, 22, (-19, 4, 58), axis=(0.1, 0, 1)), _capsule(5.5, 22, (19, 4, 58), axis=(-0.1, 0, 1)),
                   _ellipsoid((18, 7, 16), (0, 11, 60)),  # cabelo de trás, colado na nuca e nas costas
                   _ellipsoid((3.5, 2.5, 4), (-9, -20, 80)), _ellipsoid((3.5, 2.5, 4), (9, -20, 80))],
        "Corpo": [_capsule(6.5, 6, (0, 0, 54)), _ellipsoid((14, 10, 17), (0, 0, 38)),
                  _capsule(4.2, 15, (-18, -2, 37), axis=(-0.5, -0.2, -1)),
                  _capsule(4.2, 16, (18, 0, 37), axis=(0.45, 0, -1)), vase],
        "Pernas": [_capsule(5.5, 12, (-6.5, 0, 17)), _capsule(5.5, 12, (6.5, 0, 17))],
        "Base": [base],
    }


def union(parts) -> trimesh.Trimesh:
    acc = _to_manifold(parts[0])
    for p in parts[1:]:
        acc = acc + _to_manifold(p)
    return _from_manifold(acc)


def damaged(mesh: trimesh.Trimesh, seed: int = 3) -> trimesh.Trimesh:
    rng = np.random.default_rng(seed)
    faces = mesh.faces.copy()
    # buracos: remove algumas faces isoladas espalhadas
    holes = rng.choice(len(faces), size=6, replace=False)
    keep = np.ones(len(faces), bool)
    keep[holes] = False
    faces = faces[keep]
    # faces invertidas
    flip = rng.choice(len(faces), size=40, replace=False)
    faces[flip] = faces[flip][:, ::-1]
    # faces duplicadas
    faces = np.vstack([faces, faces[:12]])
    return trimesh.Trimesh(mesh.vertices.copy(), faces, process=False)


def main(dest: str) -> None:
    os.makedirs(dest, exist_ok=True)
    boneco = funko_character(100.0)

    # GLB como o Hunyuan3D exporta: Y para cima, ~2 unidades de altura, sem unidade
    hy = boneco.copy()
    hy.apply_scale(2.0 / 100.0)
    hy.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))
    scene = trimesh.Scene()
    scene.add_geometry(hy, node_name="boneco", geom_name="boneco")
    scene.export(os.path.join(dest, "boneco_teste.glb"))

    damaged(boneco).export(os.path.join(dest, "boneco_com_defeitos.stl"))

    sword = trimesh.creation.box((3, 3, 45))
    sword.apply_translation([32, -6, 30])
    base = trimesh.creation.cylinder(radius=30, height=4, sections=96)
    base.apply_translation([0, 0, -2.5])
    combined = trimesh.util.concatenate([boneco, sword, base])
    combined.export(os.path.join(dest, "pecas_separadas.obj"))
    funko_hair_base(100.0).export(os.path.join(dest, "funko_cabelo_base.stl"))
    print("Modelos gerados em", os.path.abspath(dest))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "assets", "samples"))
