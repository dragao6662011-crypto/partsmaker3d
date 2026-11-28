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
    "contorno": "Contorno",
}
MAX_UNDO = 30


class Ring:
    """Corte reto (plano) em volta de uma parte: só o anel que passa pelo ponto, não o modelo todo."""

    def __init__(self, origin, normal, faces, segments):
        self.origin = np.asarray(origin, float)
        self.normal = np.asarray(normal, float)  # = eixo da parte no ponto
        self.axis = self.normal
        self.faces = np.asarray(faces, np.int64)  # faces que o plano atravessa (o anel)
        self.segments = np.asarray(segments, float)  # (k, 2, 3): a linha reta dentro de cada face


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

    # ------------------------------------------------------------ contorno
    def _arrays(self):
        """Cópias simples dos dados da malha (no trimesh, cada acesso confere um hash: lento)."""
        if getattr(self, "_V", None) is None:
            m = self.mesh
            self._V = np.asarray(m.vertices, float)
            self._F = np.asarray(m.faces, np.int64)
            self._area = np.asarray(m.area_faces, float)
            self._diag = float(np.linalg.norm(m.extents))

    # ------------------------------------------------------------ contorno (corte reto)
    def plane_ring(self, face: int, point, width: float, axis=None) -> Ring | None:
        """Anel do corte reto pelo ponto, perpendicular à parte (perna, bota, braço...).

        ``axis``: direção já conhecida (do anel anterior, ao deslizar o mouse); se não servir
        aqui, procura de novo. Só a direção nova é um pouco mais cara.
        """
        self._arrays()
        p = np.asarray(point, float)
        width = max(float(width), 0.012 * self._diag)
        if axis is not None:
            ring = self._section(int(face), p, np.asarray(axis, float))
            if ring is not None and self._local(ring, p):
                return ring
        axis = self._best_axis(int(face), p, width)
        if axis is None:
            return None
        ring = self._section(int(face), p, axis)
        return ring if ring is not None and self._local(ring, p) else None

    def _local(self, ring: Ring, p) -> bool:
        # um anel que dá a volta no modelo inteiro não é "aquela parte"
        ext = np.ptp(ring.segments.reshape(-1, 3), axis=0)
        return float(np.linalg.norm(ext)) < 0.7 * self._diag

    def _section(self, face: int, p: np.ndarray, axis: np.ndarray) -> Ring | None:
        V, F = self._V, self._F
        axis = axis / np.linalg.norm(axis)
        # Para uma direção fixa, a projeção de cada face no eixo (mín./máx.) é calculada uma vez;
        # depois, achar as faces que o plano corta é só uma comparação (ao deslizar o mouse,
        # a direção é a mesma e cada anel sai em poucos milissegundos).
        cache = getattr(self, "_proj", None)
        if cache is None or float(cache[0] @ axis) < 1 - 1e-9:
            pv = V @ axis
            fp = pv[F]
            cache = self._proj = (axis.copy(), fp.min(axis=1), fp.max(axis=1))
        _ax, fmin, fmax = cache
        o = float(p @ axis)
        crossed = np.nonzero((fmin < o) & (fmax > o))[0]
        crossed = np.unique(np.r_[crossed, face])
        sub = self.csr[crossed][:, crossed]
        _, comp = connected_components(sub, directed=False)
        k = int(np.searchsorted(crossed, face))
        ring = crossed[comp == comp[k]]
        # a linha reta dentro de cada face: liga os dois pontos onde o plano corta as arestas
        tri = V[F[ring]]
        dd = (tri - p) @ axis
        pts = []
        for e0, e1 in ((0, 1), (1, 2), (2, 0)):
            den = dd[:, e0] - dd[:, e1]
            t = dd[:, e0] / np.where(np.abs(den) < 1e-12, 1e-12, den)
            ok = dd[:, e0] * dd[:, e1] < 0
            pts.append(np.where(ok[:, None], tri[:, e0] + (tri[:, e1] - tri[:, e0]) * t[:, None], np.nan))
        pts = np.stack(pts, axis=1)
        good = ~np.isnan(pts[:, :, 0])
        two = good.sum(axis=1) == 2
        if two.sum() < 3:
            return None
        segs = pts[two][good[two]].reshape(-1, 2, 3)
        r = Ring(p, axis, ring, segs)
        r.seg_faces = ring[two]
        return r

    def _best_axis(self, face: int, p: np.ndarray, width: float):  # noqa: C901
        """Direção da parte no ponto (o "eixo" da perna, da bota...).

        Numa parte "cilíndrica", o corte reto fechado mais curto que passa pelo ponto é o
        transversal, e as normais das faces desse corte ficam todas perpendiculares ao eixo.
        Parte de 3 palpites (as direções principais das normais em volta do ponto), refina
        cada um pelas normais do corte e fica com o corte fechado mais curto. Poucas
        avaliações, só na vizinhança do ponto: rápido mesmo em malhas grandes.
        """
        self._arrays()
        v, F, diag = self._V, self._F, self._diag
        radius = max(8.0 * width, 0.2 * diag)
        crop = np.asarray(self.tree.query_ball_point(p, r=radius), np.int64)
        while len(crop) > 120_000 and radius > 4 * width:
            radius *= 0.75
            crop = np.asarray(self.tree.query_ball_point(p, r=radius), np.int64)
        crop = np.unique(np.r_[crop, face])
        n = len(self.centers)
        inside = np.zeros(n, bool)
        inside[crop] = True
        local = -np.ones(n, np.int64)
        local[crop] = np.arange(len(crop))
        a = self.adj[inside[self.adj[:, 0]] & inside[self.adj[:, 1]]]
        la, lb = local[a[:, 0]], local[a[:, 1]]
        edge_faces = np.linalg.norm(self.centers[crop] - p, axis=1) > 0.92 * radius
        fv = v[F[crop]] - p  # (k, 3, 3)
        nrm = self.normals[crop]
        w = self._area[crop]
        f0 = int(local[face])
        k = len(crop)

        def ring(dvec):
            d = fv @ dvec  # (k, 3)
            crossed = (d.min(axis=1) < 0) & (d.max(axis=1) > 0)
            crossed[f0] = True
            mask = crossed[la] & crossed[lb]
            g = coo_matrix((np.ones(int(mask.sum())), (la[mask], lb[mask])), shape=(k, k))
            _, comp = connected_components(g, directed=False)
            r = comp == comp[f0]
            if (r & edge_faces).any() or r.sum() < 6:
                return np.inf, None  # não fecha dentro da vizinhança
            return float(w[r].sum()), r  # área das faces cortadas ~ comprimento do corte

        def from_normals(mask):
            nn = nrm[mask]
            cov = (nn * w[mask, None]).T @ nn
            return np.linalg.eigh(cov)[1][:, 0]

        near = np.linalg.norm(self.centers[crop] - p, axis=1) <= max(2.0 * width, 1e-9)
        if near.sum() < 6:
            near = np.argsort(np.linalg.norm(self.centers[crop] - p, axis=1))[:64]
            nm = np.zeros(k, bool)
            nm[near] = True
            near = nm
        nn = nrm[near]
        # o corte tem de atravessar a superfície no ponto: o eixo fica perpendicular à normal dali
        n0 = (nn * w[near, None]).sum(axis=0)
        n0 = n0 / max(np.linalg.norm(n0), 1e-12)
        guesses = []
        for gdir in np.linalg.eigh((nn * w[near, None]).T @ nn)[1].T:
            gdir = gdir - (gdir @ n0) * n0
            if np.linalg.norm(gdir) > 0.3:
                guesses.append(gdir / np.linalg.norm(gdir))
        t1 = np.cross(n0, [1.0, 0, 0] if abs(n0[0]) < 0.9 else [0, 1.0, 0])
        t1 /= np.linalg.norm(t1)
        t2 = np.cross(n0, t1)
        guesses += [t1, t2, (t1 + t2) / np.sqrt(2), (t1 - t2) / np.sqrt(2)]
        best, best_len = None, np.inf
        for gdir in guesses:
            dvec = gdir / np.linalg.norm(gdir)
            ln, r = ring(dvec)
            for _ in range(3):  # refina pelo eixo das normais do próprio corte
                if r is None:
                    break
                nd = from_normals(r)
                nd = nd if nd @ dvec >= 0 else -nd
                if abs(float(nd @ dvec)) > 0.9995:
                    break
                ln2, r2 = ring(nd)
                if ln2 >= ln:
                    break
                dvec, ln, r = nd, ln2, r2
            if ln < best_len:
                best, best_len = dvec, ln
        if best is None:
            # nenhum palpite fechou: busca mais larga (raro)
            i = np.arange(12) + 0.5
            phi = np.arccos(1 - i / 12)
            th = np.pi * (1 + 5 ** 0.5) * i
            for dvec in np.c_[np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)]:
                if abs(float(dvec @ n0)) > 0.7:
                    continue
                ln, _r = ring(dvec)
                if ln < best_len:
                    best, best_len = dvec, ln
        return best

    def fill_planes(self, r1: Ring, r2: Ring | None = None, face: int | None = None):
        """Faces entre dois cortes retos, ou de um corte até a ponta do lado de ``face``.

        Devolve (faces, mensagem, planos). ``planos``: (origem, normal apontando para a região,
        rótulo do outro lado) de cada corte, para a separação cortar exatamente ali.
        """
        self._arrays()
        rings = [r1] + ([r2] if r2 is not None else [])
        n = len(self.centers)
        blocked = np.zeros(n, bool)
        for r in rings:
            blocked[r.faces] = True
        a = self.adj[~blocked[self.adj[:, 0]] & ~blocked[self.adj[:, 1]]]
        g = coo_matrix((np.ones(len(a)), (a[:, 0], a[:, 1])), shape=(n, n))
        _, comp = connected_components(g, directed=False)
        area = np.bincount(comp, weights=self._area)
        sides = []
        for r in rings:
            nb = self.csr[r.faces].indices
            nb = nb[~blocked[nb]]
            sides.append(set(comp[nb].tolist()))
        none = np.zeros(0, np.int64)
        if len(sides[0]) < 2:
            return none, "O corte não separa a peça aqui; clique num ponto onde ele dê a volta só nesta parte.", []
        if r2 is not None:
            if len(sides[1]) < 2:
                return none, "O segundo corte não separa a peça; tente outro ponto.", []
            both = sides[0] & sides[1]
            if not both:
                return none, "Os dois cortes não limitam uma região; tente de novo.", []
            k = min(both, key=lambda x: area[x])
        else:
            if face is None or blocked[int(face)]:
                return none, "Clique um pouco mais longe da linha, do lado que quer pintar.", []
            k = int(comp[int(face)])
            if k not in sides[0]:
                return none, "Clique do lado do corte que você quer pintar.", []
        if area[k] > 0.6 * area.sum():
            return none, "Isso pintaria quase o modelo todo; confira os cortes.", []
        region = comp == k
        out = [np.nonzero(region)[0]]
        planes = []
        labels = self.seg.labels
        for r in rings:
            nrm = r.normal / np.linalg.norm(r.normal)
            dc = (self.centers - r.origin) @ nrm
            sign = 1.0 if dc[region].mean() >= 0 else -1.0
            # faces do anel do lado da região (a borda fica no plano, dos dois lados igual)
            out.append(r.faces[dc[r.faces] * sign >= 0])
            nb = self.csr[r.faces].indices
            nb = nb[~blocked[nb] & ~region[nb]]
            other = int(np.bincount(np.maximum(labels[nb], 0)).argmax()) if len(nb) else -1
            planes.append((r.origin, nrm * sign, other))
        return np.unique(np.concatenate(out)), "", planes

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
