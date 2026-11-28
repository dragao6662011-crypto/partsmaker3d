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
    pieces = []
    for k in range(count):
        faces = mesh.faces[labels == k]
        sub = trimesh.Trimesh(vertices=mesh.vertices.copy(), faces=faces, process=False, validate=False)
        sub.remove_unreferenced_vertices()
        pieces.append(sub)
    pieces.sort(key=lambda m: len(m.faces), reverse=True)
    return pieces


def count_components(mesh: trimesh.Trimesh) -> int:
    if len(mesh.faces) == 0:
        return 0
    return int(component_labels(mesh).max()) + 1
