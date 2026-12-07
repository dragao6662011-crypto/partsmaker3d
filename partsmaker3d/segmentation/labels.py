"""Partes pintadas: cada face da malha recebe o número de uma parte (cor)."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import trimesh
from scipy.sparse import coo_matrix

# cores fortes e bem diferentes entre si (fáceis de ver no tema escuro)
PALETTE = [
    (0.98, 0.60, 0.22), (0.30, 0.56, 0.95), (0.35, 0.80, 0.42), (0.20, 0.78, 0.86),
    (0.76, 0.45, 0.92), (0.98, 0.84, 0.28), (0.95, 0.38, 0.45), (0.62, 0.66, 0.72),
    (0.55, 0.90, 0.75), (0.93, 0.55, 0.80), (0.70, 0.55, 0.35), (0.45, 0.45, 0.95),
]
NAME_COLORS = {
    "Cabeça": PALETTE[0], "Corpo": PALETTE[1], "Braço direito": PALETTE[2], "Braço esquerdo": PALETTE[3],
    "Perna direita": PALETTE[4], "Perna esquerda": PALETTE[5], "Base": PALETTE[7],
}


@dataclass
class PartLabel:
    name: str
    color: tuple


@dataclass
class Segmentation:
    labels: np.ndarray  # int32 por face (-1 = sem parte)
    parts: list[PartLabel]
    hints: list = field(default_factory=list)  # Slab sugeridos (planos exatos da identificação automática)
    notes: list[str] = field(default_factory=list)

    def copy(self) -> "Segmentation":
        return Segmentation(self.labels.copy(), [PartLabel(p.name, p.color) for p in self.parts],
                            list(self.hints), list(self.notes))

    def next_color(self) -> tuple:
        used = {p.color for p in self.parts}
        for c in PALETTE:
            if c not in used:
                return c
        rng = np.random.default_rng(len(self.parts))
        return tuple(float(x) for x in rng.uniform(0.3, 0.95, 3))

    def add_part(self, name: str | None = None) -> int:
        names = {p.name for p in self.parts}
        if not name:
            k = 1
            while f"Parte {k}" in names:
                k += 1
            name = f"Parte {k}"
        self.parts.append(PartLabel(name, self.next_color()))
        return len(self.parts) - 1

    def remove_part(self, index: int, adjacency) -> None:
        """Remove a cor: as faces dela passam para as partes vizinhas."""
        self.labels[self.labels == index] = -1
        self.labels[self.labels > index] -= 1
        del self.parts[index]
        fill_unassigned(self.labels, adjacency)
        self.hints = [h for h in self.hints if h.a != index and h.b != index]
        for h in self.hints:
            h.a = h.a - 1 if h.a > index else h.a
            h.b = h.b - 1 if h.b > index else h.b

    def counts(self) -> np.ndarray:
        return np.bincount(self.labels[self.labels >= 0], minlength=len(self.parts))


def face_adjacency_lists(mesh: trimesh.Trimesh):
    """Matriz esparsa (CSR) de vizinhança entre faces."""
    adj = mesh.face_adjacency
    n = len(mesh.faces)
    data = np.ones(len(adj) * 2, dtype=np.int8)
    rows = np.concatenate([adj[:, 0], adj[:, 1]])
    cols = np.concatenate([adj[:, 1], adj[:, 0]])
    return coo_matrix((data, (rows, cols)), shape=(n, n)).tocsr()


def fill_unassigned(labels: np.ndarray, csr) -> None:
    """Faces sem parte (apagadas) recebem a parte da face vizinha mais próxima (busca em largura)."""
    todo = labels < 0
    if not todo.any():
        return
    if todo.all():
        labels[:] = 0
        return
    indptr, indices = csr.indptr, csr.indices
    q = deque(np.nonzero(~todo)[0].tolist())
    while q:
        f = q.popleft()
        lab = labels[f]
        for g in indices[indptr[f]:indptr[f + 1]]:
            if labels[g] < 0:
                labels[g] = lab
                q.append(g)
    labels[labels < 0] = 0  # ilhas soltas sem vizinho pintado


def grow_region(seed: int, csr, allowed: np.ndarray | None = None, stop_edge=None) -> np.ndarray:
    """Faces conectadas à semente (opcionalmente limitadas a ``allowed`` e sem cruzar ``stop_edge(f, g)``)."""
    n = csr.shape[0]
    seen = np.zeros(n, bool)
    seen[seed] = True
    out = [seed]
    q = deque([seed])
    indptr, indices = csr.indptr, csr.indices
    while q:
        f = q.popleft()
        for g in indices[indptr[f]:indptr[f + 1]]:
            if seen[g] or (allowed is not None and not allowed[g]):
                continue
            if stop_edge is not None and stop_edge(f, g):
                continue
            seen[g] = True
            out.append(g)
            q.append(g)
    return np.asarray(out, dtype=np.int64)


def paint_mesh(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Malha usada para pintar e cortar: triângulos compridos são divididos (sem mudar a forma),
    para que a pintura tenha detalhe suficiente e a fronteira entre cores fique precisa."""
    diag = float(np.linalg.norm(mesh.extents))
    max_edge = max(diag / 150.0, 0.2)
    if len(mesh.faces) == 0 or float(mesh.edges_unique_length.max()) <= max_edge * 1.5:
        return mesh
    v, f = trimesh.remesh.subdivide_to_size(mesh.vertices, mesh.faces, max_edge=max_edge, max_iter=12)
    out = trimesh.Trimesh(v, f, process=False)
    out.merge_vertices()
    if not out.is_watertight and mesh.is_watertight:
        return mesh  # segurança: nunca piorar a malha
    return out


def clean_specks(mesh: trimesh.Trimesh, labels: np.ndarray, csr, keep_ratio: float = 0.05) -> int:
    """Pontinhos soltos de uma cor (sobras do pincel) voltam para a cor em volta.

    Um pedaço de uma cor que é bem menor que o maior pedaço da mesma cor (menos de 5%)
    é considerado sobra. Partes de verdade com dois pedaços parecidos (as duas pernas
    pintadas com a mesma cor) não são afetadas. Devolve quantas faces mudaram.
    """
    from scipy.sparse.csgraph import connected_components as _cc
    adj = mesh.face_adjacency
    same = labels[adj[:, 0]] == labels[adj[:, 1]]
    e = adj[same]
    n = len(labels)
    g = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n))
    _, comp = _cc(g, directed=False)
    area = np.bincount(comp, weights=mesh.area_faces)
    changed = 0
    for lab in np.unique(labels[labels >= 0]):
        comps = np.unique(comp[labels == lab])
        if len(comps) < 2:
            continue
        big = area[comps].max()
        small = comps[area[comps] < keep_ratio * big]
        if len(small):
            mask = np.isin(comp, small) & (labels == lab)
            labels[mask] = -1
            changed += int(mask.sum())
    if changed:
        fill_unassigned(labels, csr)
    return changed

