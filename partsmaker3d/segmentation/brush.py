"""Ferramentas de pintura das partes (sem interface: recebem pontos/faces e devolvem faces).

* Pincel: pinta as faces dentro do raio, ligadas à face clicada (não vaza para o
  outro lado de uma parte fina, como a orelha ou uma mecha de cabelo).
* Pincel inteligente: igual, mas para nas dobras da malha (ângulo maior que o limite),
  bom para seguir a borda do cabelo, da roupa ou do sapato.
* Balde: preenche a região conectada da mesma cor até as dobras.
* Retângulo e laço: pintam as faces viradas para a câmera dentro da área desenhada na tela.
* Apagar: as faces voltam a ser das partes vizinhas.
"""
from __future__ import annotations

from collections import deque

import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .labels import Segmentation, fill_unassigned

TOOLS = {
    "pincel": "Pincel",
    "inteligente": "Pincel inteligente",
    "balde": "Balde",
    "retangulo": "Retângulo",
    "laco": "Laço",
}
MAX_UNDO = 30


class Painter:
    def __init__(self, mesh: trimesh.Trimesh, seg: Segmentation):
        self.mesh = mesh
        self.seg = seg
        n = len(mesh.faces)
        adj = mesh.face_adjacency
        ang = mesh.face_adjacency_angles  # radianos
        rows = np.concatenate([adj[:, 0], adj[:, 1]])
        cols = np.concatenate([adj[:, 1], adj[:, 0]])
        data = np.degrees(np.concatenate([ang, ang])) + 1e-3  # graus; +1e-3: ângulo 0 não some da matriz
        self.csr = coo_matrix((data, (rows, cols)), shape=(n, n)).tocsr()
        self.adj = adj
        self.adj_angles = ang
        self.centers = mesh.triangles_center
        self.normals = mesh.face_normals
        self.tree = cKDTree(self.centers)
        self.undo_stack: list[np.ndarray] = []
        self.redo_stack: list[np.ndarray] = []

    # ------------------------------------------------------------ histórico
    def begin_stroke(self) -> None:
        self.undo_stack.append(self.seg.labels.copy())
        if len(self.undo_stack) > MAX_UNDO:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        self.redo_stack.append(self.seg.labels.copy())
        self.seg.labels = self.undo_stack.pop()
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        self.undo_stack.append(self.seg.labels.copy())
        self.seg.labels = self.redo_stack.pop()
        return True

    # ---------------------------------------------------------- seleções
    def _bfs(self, seed: int, allowed: set, max_angle: float | None) -> set:
        indptr, indices, data = self.csr.indptr, self.csr.indices, self.csr.data
        seen = {seed}
        q = deque([seed])
        while q:
            f = q.popleft()
            for k in range(indptr[f], indptr[f + 1]):
                g = indices[k]
                if g in seen or g not in allowed:
                    continue
                if max_angle is not None and data[k] > max_angle:
                    continue
                seen.add(g)
                q.append(g)
        return seen

    def brush_faces(self, face: int, point, radius: float, max_angle: float | None = None) -> np.ndarray:
        return self.brush_path([face], [point], radius, max_angle)

    def brush_path(self, faces, points, radius: float, max_angle: float | None = None) -> np.ndarray:
        """Faces dentro do raio de qualquer ponto do caminho, ligadas a uma das faces clicadas.

        Um só cálculo para o caminho inteiro (movimento rápido do mouse), em vez de um
        por ponto: o custo não cresce com o número de pontos.
        """
        pts = np.asarray(points, float).reshape(-1, 3)
        seeds = np.unique(np.asarray(faces, dtype=np.int64))
        lists = self.tree.query_ball_point(pts, r=float(radius))
        near = np.unique(np.concatenate([np.asarray(x, np.int64) for x in lists] + [seeds]))
        if len(near) <= 256:
            allowed = set(near.tolist())
            out = set()
            for f in seeds.tolist():
                if f not in out:
                    out |= self._bfs(int(f), allowed, max_angle)
            return np.fromiter(out, dtype=np.int64)
        # muitas faces: componentes conectados vetorizados (rápido mesmo com pincel grande)
        sub = self.csr[near][:, near].tocsr()
        if max_angle is not None:
            sub.data[sub.data > max_angle] = 0
            sub.eliminate_zeros()
        _, comp = connected_components(sub, directed=False)
        keep = np.unique(comp[np.searchsorted(near, seeds)])
        return near[np.isin(comp, keep)]

    def bucket_faces(self, face: int, max_angle: float) -> np.ndarray:
        lab = self.seg.labels
        same = lab[self.adj[:, 0]] == lab[self.adj[:, 1]]
        keep = same & (np.degrees(self.adj_angles) <= max_angle)
        e = self.adj[keep]
        n = len(lab)
        g = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n))
        _, comp = connected_components(g, directed=False)
        return np.nonzero(comp == comp[face])[0]

    def polygon_faces(self, polygon_display, world_to_display, camera_position, parallel_dir=None) -> np.ndarray:
        """Faces viradas para a câmera cujo centro (na tela) cai dentro do polígono."""
        from matplotlib.path import Path
        pts = world_to_display(self.centers)
        if parallel_dir is not None:
            facing = self.normals @ (-np.asarray(parallel_dir, float)) > 0
        else:
            facing = np.einsum("ij,ij->i", self.normals, np.asarray(camera_position, float) - self.centers) > 0
        poly = np.asarray(polygon_display, float)
        if len(poly) < 3:
            return np.zeros(0, dtype=np.int64)
        lo, hi = poly.min(axis=0), poly.max(axis=0)
        box = facing & (pts[:, 0] >= lo[0]) & (pts[:, 0] <= hi[0]) & (pts[:, 1] >= lo[1]) & (pts[:, 1] <= hi[1])
        cand = np.nonzero(box)[0]
        if len(cand) == 0:
            return cand
        inside = Path(poly).contains_points(pts[cand])
        return cand[inside]

    # ------------------------------------------------------------ aplicar
    def paint(self, faces: np.ndarray, label: int) -> np.ndarray:
        """Pinta (label >= 0) ou apaga (label < 0). Devolve as faces que mudaram."""
        faces = np.asarray(faces, dtype=np.int64)
        if len(faces) == 0:
            return faces
        lab = self.seg.labels
        if label >= 0:
            changed = faces[lab[faces] != label]
            lab[changed] = label
            return changed
        before = lab.copy()
        lab[faces] = -1
        fill_unassigned(lab, self.csr)
        return np.nonzero(lab != before)[0]
