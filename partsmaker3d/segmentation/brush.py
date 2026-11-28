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
from scipy.sparse.csgraph import connected_components, dijkstra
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


CREASE_DEG = 15.0  # dobras mais fechadas que isso "puxam" o contorno


class Contour:
    """Linha fechada sobre a superfície, dando a volta numa parte (perna, bota, braço...)."""

    def __init__(self, verts: np.ndarray, points: np.ndarray):
        self.verts = np.asarray(verts, np.int64)  # vértices em ordem (fecha no primeiro)
        self.points = np.asarray(points, float)

    def edge_keys(self, n_vertices: int) -> np.ndarray:
        a, b = self.verts, np.roll(self.verts, -1)
        lo, hi = np.minimum(a, b), np.maximum(a, b)
        return lo * (n_vertices + 1) + hi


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
        self._vgraph = None  # grafo de vértices do contorno (montado no primeiro uso)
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
    def _vertex_graph(self):
        """Arestas da malha com custo baixo nas dobras (o contorno "gruda" nelas)."""
        if self._vgraph is None:
            m = self.mesh
            nv = len(m.vertices)
            e = np.sort(m.face_adjacency_edges, axis=1)
            ang = np.degrees(self.adj_angles)
            length = np.linalg.norm(m.vertices[e[:, 0]] - m.vertices[e[:, 1]], axis=1)
            cost = length * (0.03 + np.exp(-ang / CREASE_DEG)) + 1e-9
            g = coo_matrix((np.r_[cost, cost], (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])),
                           shape=(nv, nv)).tocsr()
            keys = e[:, 0] * (nv + 1) + e[:, 1]
            vang = np.zeros(nv)
            np.maximum.at(vang, e[:, 0], ang)
            np.maximum.at(vang, e[:, 1], ang)
            self._vgraph = (g, keys, vang)
        return self._vgraph

    def contour_at(self, face: int, point, width: float, axis=None) -> Contour | None:
        """Contorno que dá a volta na parte sob o cursor e passa pelo ponto.

        A direção da parte (o "eixo" da perna, da bota...) vem das normais em volta do
        ponto. Numa faixa de largura ``width`` em volta desse corte, procura o caminho
        fechado mais barato que dá a volta, e as arestas de dobra são bem mais baratas:
        a linha acompanha a borda da bota, a barra da calça, a gola...
        """
        g, _keys, vang = self._vertex_graph()
        m = self.mesh
        v = m.vertices
        p = np.asarray(point, float)
        width = max(float(width), 0.012 * float(np.linalg.norm(m.extents)))  # faixa mínima para achar a borda
        tri = m.faces[int(face)]
        s = int(tri[np.argmin(np.linalg.norm(v[tri] - p, axis=1))])
        axis = self._best_axis(int(face), p, width) if axis is None else np.asarray(axis, float)
        if axis is None:
            return None
        # perto de uma dobra (borda da bota, barra da roupa), o contorno começa nela
        vids = np.unique(m.faces[np.asarray(self.tree.query_ball_point(p, r=float(width)), np.int64)].ravel())
        if len(vids):
            close = vids[np.abs((v[vids] - p) @ axis) <= width]
            if len(close) and vang[close].max() >= 2 * CREASE_DEG:
                top = close[vang[close] >= 0.8 * vang[close].max()]
                s = int(top[np.argmin(np.linalg.norm(v[top] - p, axis=1))])
                p = v[s]
        loop = self._trace(g, s, p, axis, p, width)
        # a primeira direção é aproximada: ajusta o plano ao contorno achado e refaz
        for _ in range(2):
            if loop is None:
                break
            pts = v[loop]
            cc = pts.mean(axis=0)
            evals, evecs = np.linalg.eigh(np.cov((pts - cc).T))
            ax2 = evecs[:, 0] * (1 if evecs[:, 0] @ axis >= 0 else -1)
            if abs(float(ax2 @ axis)) > 0.9999:
                break
            new = self._trace(g, s, p, ax2, cc, width)
            if new is None:
                break
            loop, axis = new, ax2
        if loop is None:
            return None
        c = Contour(loop, v[loop])
        c.axis = axis
        c.origin = p
        return c

    def _trace(self, g, s, p, axis, plane_pt, width):
        m = self.mesh
        v = m.vertices
        # faixa em volta do corte pelo ponto, ligada ao ponto
        d = (v - plane_pt) @ axis
        diag = float(np.linalg.norm(m.extents))
        cand = np.nonzero((np.abs(d) <= width) & (np.linalg.norm(v - p, axis=1) <= 0.6 * diag))[0]
        if s not in set(cand.tolist()):
            cand = np.unique(np.r_[cand, s])
        sub = g[cand][:, cand].tocoo()
        k, comp = connected_components(sub, directed=False)
        si = int(np.searchsorted(cand, s))
        keep = comp == comp[si]
        band = cand[keep]
        if len(band) < 8:
            return None
        remap = -np.ones(len(cand), np.int64)
        remap[keep] = np.arange(len(band))
        mask = keep[sub.row] & keep[sub.col]
        r_i, c_i, wts = remap[sub.row[mask]], remap[sub.col[mask]], sub.data[mask]
        x = v[band]
        c = x.mean(axis=0)
        radial = (p - c) - ((p - c) @ axis) * axis
        if np.linalg.norm(radial) < 1e-9:
            return None
        radial /= np.linalg.norm(radial)
        tang = np.cross(axis, radial)
        tv = (x - c) @ tang
        rv = (x - c) @ radial
        s_loc = int(remap[si])
        # corta a faixa numa "costura" que sai do ponto para fora: o caminho tem de dar a volta
        cross = (np.sign(tv[r_i]) != np.sign(tv[c_i])) & ((rv[r_i] + rv[c_i]) > 0)
        at_s = (r_i == s_loc) | (c_i == s_loc)
        ok = ~cross & ~at_s
        n = len(band)
        rows, cols, data = [r_i[ok]], [c_i[ok]], [wts[ok]]
        # as arestas que saem do ponto: as do lado + ficam no ponto, as do lado - vão para a "cópia"
        es = np.nonzero(r_i == s_loc)[0]  # cada aresta do ponto uma vez (o grafo é simétrico)
        other = c_i[es]
        plus = tv[other] >= 0
        node = np.where(plus, s_loc, n)
        rows += [node, other]
        cols += [other, node]
        data += [wts[es], wts[es]]
        gg = coo_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))),
                        shape=(n + 1, n + 1)).tocsr()
        dist, pred = dijkstra(gg, directed=True, indices=s_loc, return_predecessors=True)
        if not np.isfinite(dist[n]):
            return None  # não dá a volta (o ponto não está numa parte "cilíndrica")
        path = []
        cur = n
        while cur != s_loc and cur >= 0:
            path.append(cur)
            cur = pred[cur]
        if cur != s_loc:
            return None
        path = path[1:][::-1]  # tira a cópia do ponto; começa logo depois do ponto
        loop = np.r_[s, band[np.asarray(path, np.int64)]] if path else np.array([s])
        if len(loop) < 3 or len(np.unique(loop)) != len(loop):
            return None
        return loop

    def _best_axis(self, face: int, p: np.ndarray, width: float):
        """Direção da parte no ponto: a do corte plano FECHADO mais curto que passa por ele.

        (Numa perna, o corte reto mais curto que dá a volta é o transversal.) Só olha a
        vizinhança do ponto, então é rápido mesmo em malhas grandes.
        """
        m = self.mesh
        v = m.vertices
        diag = float(np.linalg.norm(m.extents))
        radius = max(8.0 * width, 0.2 * diag)
        crop = np.asarray(self.tree.query_ball_point(p, r=radius), np.int64)
        while len(crop) > 250_000 and radius > 4 * width:
            radius *= 0.7
            crop = np.asarray(self.tree.query_ball_point(p, r=radius), np.int64)
        if face not in set(crop.tolist()):
            crop = np.unique(np.r_[crop, face])
        n = len(self.centers)
        inside = np.zeros(n, bool)
        inside[crop] = True
        local = -np.ones(n, np.int64)
        local[crop] = np.arange(len(crop))
        a = self.adj[inside[self.adj[:, 0]] & inside[self.adj[:, 1]]]
        la, lb = local[a[:, 0]], local[a[:, 1]]
        edge_faces = np.linalg.norm(self.centers[crop] - p, axis=1) > 0.92 * radius
        fv = v[m.faces[crop]]  # (k, 3, 3)
        f0 = int(local[face])
        def ring_length(dvec):
            d = (fv - p) @ dvec  # (k, 3)
            crossed = (d.min(axis=1) < 0) & (d.max(axis=1) > 0)
            crossed[f0] = True
            mask = crossed[la] & crossed[lb]
            g = coo_matrix((np.ones(int(mask.sum())), (la[mask], lb[mask])), shape=(len(crop), len(crop)))
            _, comp = connected_components(g, directed=False)
            ring = comp == comp[f0]
            if (ring & edge_faces).any():
                return np.inf  # não fecha dentro da vizinhança
            dd, pp = d[ring], fv[ring]
            pts = []
            for e0, e1 in ((0, 1), (1, 2), (2, 0)):
                den = dd[:, e0] - dd[:, e1]
                t = dd[:, e0] / np.where(np.abs(den) < 1e-12, 1e-12, den)
                ok = dd[:, e0] * dd[:, e1] < 0
                pts.append(np.where(ok[:, None], pp[:, e0] + (pp[:, e1] - pp[:, e0]) * t[:, None], np.nan))
            pts = np.stack(pts, axis=1)
            good = ~np.isnan(pts[:, :, 0])
            two = good.sum(axis=1) == 2
            if not two.any():
                return np.inf
            q = pts[two][good[two]].reshape(-1, 2, 3)
            return float(np.linalg.norm(q[:, 0] - q[:, 1], axis=1).sum()) or np.inf

        def fib(k):
            i = np.arange(k) + 0.5
            phi = np.arccos(1 - i / k)
            th = np.pi * (1 + 5 ** 0.5) * i
            return np.c_[np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)]

        # busca grossa na meia esfera e depois refina em volta da melhor direção
        best, best_len = None, np.inf
        for dvec in fib(20):
            ln = ring_length(dvec)
            if ln < best_len:
                best, best_len = dvec, ln
        if best is None:
            return None
        u = np.cross(best, [1.0, 0, 0] if abs(best[0]) < 0.9 else [0, 1.0, 0])
        u /= np.linalg.norm(u)
        w2 = np.cross(best, u)
        for ang in (0.2, 0.1):
            cands = [best + ang * (np.cos(t) * u + np.sin(t) * w2) for t in np.linspace(0, 2 * np.pi, 6, endpoint=False)]
            for dvec in cands:
                dvec = dvec / np.linalg.norm(dvec)
                ln = ring_length(dvec)
                if ln < best_len:
                    best, best_len = dvec, ln
        return best

    def _regions(self, contours: list[Contour]):
        """Pedaços da superfície separados pelos contornos (componentes de faces)."""
        _g, _keys, _vn = self._vertex_graph()
        nv = len(self.mesh.vertices)
        e = np.sort(self.mesh.face_adjacency_edges, axis=1)
        akeys = e[:, 0] * (nv + 1) + e[:, 1]
        seam = np.concatenate([c.edge_keys(nv) for c in contours])
        blocked = np.isin(akeys, seam)
        a = self.adj[~blocked]
        n = len(self.centers)
        g = coo_matrix((np.ones(len(a)), (a[:, 0], a[:, 1])), shape=(n, n))
        _, comp = connected_components(g, directed=False)
        sides = []
        for c in contours:
            hit = np.isin(akeys, c.edge_keys(nv))
            sides.append(set(comp[self.adj[hit].ravel()].tolist()))
        return comp, sides

    def fill_between(self, c1: Contour, c2: Contour | None = None, face: int | None = None):
        """Faces entre dois contornos, ou do contorno até a ponta do lado de ``face``.

        Devolve (faces, mensagem). Sem faces quando o contorno não fecha ou a escolha
        pintaria quase o modelo todo.
        """
        contours = [c1] + ([c2] if c2 is not None else [])
        comp, sides = self._regions(contours)
        area = np.bincount(comp, weights=self.mesh.area_faces)
        if len(sides[0]) < 2:
            return np.zeros(0, np.int64), "O primeiro contorno não separa a peça; clique num ponto onde ele dê a volta inteira."
        if c2 is not None:
            if len(sides[1]) < 2:
                return np.zeros(0, np.int64), "O segundo contorno não separa a peça; tente outro ponto."
            both = sides[0] & sides[1]
            if not both:
                return np.zeros(0, np.int64), "Os dois contornos não limitam uma região; tente de novo."
            k = min(both, key=lambda x: area[x])
        else:
            k = int(comp[int(face)])
            if k not in sides[0]:
                return np.zeros(0, np.int64), "Clique do lado do contorno que você quer pintar."
        if area[k] > 0.6 * area.sum():
            return np.zeros(0, np.int64), "Isso pintaria quase o modelo todo; confira os contornos."
        return np.nonzero(comp == k)[0], ""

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
