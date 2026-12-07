"""Separação automática por componentes desconectados.

IMPORTANTE: isto apenas separa partes que já são geometricamente
independentes no arquivo (não compartilham nenhuma aresta). Não é
reconhecimento de cabeça/braços/pernas: regiões conectadas por uma única
malha continuam juntas e precisam de corte (Etapa 2).
"""
from __future__ import annotations

import numpy as np
import trimesh

from ..core.mesh_validation import component_labels


def split_components(mesh: trimesh.Trimesh) -> list[trimesh.Trimesh]:
    """Divide a malha em componentes conectados, do maior para o menor."""
    if len(mesh.faces) == 0:
        return []
    labels = component_labels(mesh)
    count = int(labels.max()) + 1
    if count == 1:
        return [mesh]
    # cada componente custa só o próprio tamanho (malhas de IA podem ter centenas de migalhas)
    order = np.argsort(labels, kind="stable")
    starts = np.r_[0, np.nonzero(np.diff(labels[order]))[0] + 1, len(order)]
    V = np.asarray(mesh.vertices)
    F = np.asarray(mesh.faces)
    pieces = []
    for i in range(len(starts) - 1):
        faces = F[order[starts[i]:starts[i + 1]]]
        used, inv = np.unique(faces, return_inverse=True)
        pieces.append(trimesh.Trimesh(vertices=V[used].copy(), faces=inv.reshape(-1, 3),
                                      process=False, validate=False))
    pieces.sort(key=lambda m: len(m.faces), reverse=True)
    return pieces


def count_components(mesh: trimesh.Trimesh) -> int:
    if len(mesh.faces) == 0:
        return 0
    return int(component_labels(mesh).max()) + 1
