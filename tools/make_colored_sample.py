"""Gera assets/samples/boneco_colorido.glb: o boneco de teste com cores (pele, roupa azul, botas amarelas).

Simula um personagem colorido exportado de uma IA: cor por vértice (COLOR_0),
com ruído de textura e pontinhos escuros na roupa.
Uso:  python tools/make_colored_sample.py [saida.glb]
"""
from __future__ import annotations

import os
import sys

import numpy as np
import trimesh

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from partsmaker3d.core.mesh_import import load_model  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def main(out=None):
    out = out or os.path.join(ROOT, "assets", "samples", "boneco_colorido.glb")
    m = load_model(os.path.join(ROOT, "assets", "samples", "boneco_teste.glb")).meshes[0].mesh
    # malha densa como as de IA (triângulos pequenos: a borda da cor acompanha a forma)
    v, f = trimesh.remesh.subdivide_to_size(m.vertices, m.faces, max_edge=0.03, max_iter=10)
    m = trimesh.Trimesh(v, f, process=False)
    m.merge_vertices()
    c = m.triangles_center  # Y para cima (glTF)
    reg = np.full(len(c), 1)  # roupa
    reg[c[:, 1] > 1.1] = 0  # cabeça: pele
    reg[(np.abs(c[:, 0]) > 0.42) & (c[:, 1] < 0.75) & (c[:, 1] > 0.4)] = 0  # mãos: pele
    reg[c[:, 1] <= 0.4] = 2  # pernas e botas
    pal = np.array([[232, 172, 122], [86, 128, 222], [226, 202, 112]])
    rng = np.random.default_rng(1)
    col = pal[reg] + rng.integers(-14, 14, (len(c), 3))
    col[rng.choice(np.nonzero(reg == 1)[0], 80)] = [40, 50, 80]
    col = np.clip(col, 0, 255).astype(np.uint8)
    # cor de cada vértice = a da primeira face que o usa (arquivo pequeno, fronteira nítida)
    vc = np.zeros((len(m.vertices), 4), np.uint8)
    vc[:, 3] = 255
    vc[m.faces[::-1].ravel(), :3] = np.repeat(col[::-1], 3, axis=0)
    trimesh.Trimesh(m.vertices, m.faces, vertex_colors=vc, process=False).export(out)
    print(out, os.path.getsize(out) // 1024, "KB")


if __name__ == "__main__":
    main(*sys.argv[1:])
