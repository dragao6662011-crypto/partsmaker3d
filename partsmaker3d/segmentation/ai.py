"""Reconhecimento das partes com IA (MobileSAM), olhando o modelo de vários ângulos.

* ``AiViews.select(face)``: clique-semente. A IA marca a região clicada numa foto, e a
  seleção é levada para as outras fotos (frente, lados, costas) para pegar também o
  lado que não aparecia. Clicar de novo no mesmo lugar troca o tamanho (parte menor/maior).
* ``AiViews.refine(seg)``: ajusta as bordas das partes sugeridas pela geometria às bordas
  que a IA enxerga nas fotos (onde o cabelo termina, onde a manga encontra a mão...).

Tudo roda no processador; as fotos e a "leitura" de cada uma (~0,5 s por foto) são
feitas uma vez só, em segundo plano, e reaproveitadas a cada clique.
"""
from __future__ import annotations

import numpy as np
import trimesh

from .labels import Segmentation
from .views import View, render_views

DEBUG = False
SPREAD_IOU = 0.25
KEEP_RATIO = 0.6
NEAR = 0.03
MIN_PIXELS = 150  # região pequena demais numa foto: não vale a pena perguntar à IA


def _spread_points(ys, xs, k):
    """Até k pixels bem espalhados (o primeiro é o mais "no meio" da região)."""
    pts = np.column_stack([xs, ys]).astype(float)
    if len(pts) == 0:
        return pts
    c = pts.mean(axis=0)
    first = int(np.argmin(((pts - c) ** 2).sum(1)))
    chosen = [first]
    d = ((pts - pts[first]) ** 2).sum(1)
    for _ in range(k - 1):
        i = int(np.argmax(d))
        if d[i] <= 0:
            break
        chosen.append(i)
        d = np.minimum(d, ((pts - pts[i]) ** 2).sum(1))
    return pts[chosen]


def _erode(mask, r):
    from scipy.ndimage import binary_erosion
    if r <= 0:
        return mask
    er = binary_erosion(mask, iterations=r)
    return er if er.sum() >= max(20, mask.sum() * 0.05) else mask


def fill_labels(labels: np.ndarray, adj: np.ndarray) -> np.ndarray:
    """Faces sem rótulo (-1) recebem o rótulo que mais aparece em volta do seu trecho.

    Cada trecho conectado de faces sem rótulo é decidido de uma vez (rápido mesmo com
    milhões de faces): pega o rótulo mais comum entre as vizinhas da borda dele.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    lab = labels.copy()
    miss = lab < 0
    if not miss.any() or miss.all():
        return lab
    n = len(lab)
    a, b = adj[:, 0], adj[:, 1]
    both = miss[a] & miss[b]
    g = coo_matrix((np.ones(int(both.sum())), (a[both], b[both])), shape=(n, n))
    _, comp = connected_components(g, directed=False)
    cross = miss[a] != miss[b]
    hole = np.where(miss[a[cross]], a[cross], b[cross])
    known = np.where(miss[a[cross]], b[cross], a[cross])
    if len(hole) == 0:
        return lab
    pairs = np.column_stack([comp[hole], lab[known]])
    uniq, cnt = np.unique(pairs, axis=0, return_counts=True)
    order = np.lexsort((-cnt, uniq[:, 0]))  # por trecho, o mais votado primeiro
    uniq = uniq[order]
    first = np.r_[True, uniq[1:, 0] != uniq[:-1, 0]]
    best = np.full(comp.max() + 1, -1, np.int64)
    best[uniq[first, 0]] = uniq[first, 1]
    lab[miss] = best[comp[miss]]
    return lab


def _components_keep(sel: np.ndarray, adj: np.ndarray, seed_faces) -> np.ndarray:
    """Só os pedaços da seleção ligados às faces-semente."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n = len(sel)
    e = adj[sel[adj[:, 0]] & sel[adj[:, 1]]]
    g = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n))
    _, comp = connected_components(g, directed=False)
    seeds = np.asarray(seed_faces, np.int64)
    seeds = seeds[sel[seeds]]
    if len(seeds) == 0:
        return sel
    keep = np.isin(comp, np.unique(comp[seeds]))
    return sel & keep


class AiViews:
    def __init__(self, mesh: trimesh.Trimesh, sam=None, size: int = 1024, progress=None, cancel=None):
        from .sam import Sam
        self.mesh = mesh
        self.nf = len(mesh.faces)
        self.adj = np.asarray(mesh.face_adjacency, np.int64)
        self.sam = sam or Sam.shared()
        self.views: list[View] = render_views(mesh, size)
        self.face_px = []  # pixels de cada face em cada foto
        self.emb = []
        for i, v in enumerate(self.views):
            if cancel is not None and cancel():
                raise RuntimeError("cancelado")
            f = v.face_id[v.face_id >= 0]
            self.face_px.append(np.bincount(f, minlength=self.nf).astype(np.uint16))
            self.emb.append(self.sam.embed(v.image))
            if progress is not None:
                progress(i + 1, len(self.views))
        self._last = None  # (face, nível, faces) do último clique

    # ------------------------------------------------------------ utilitários
    def _faces_in(self, k: int, mask: np.ndarray):
        v = self.views[k]
        f = v.face_id[mask]
        f = f[f >= 0]
        inside = np.bincount(f, minlength=self.nf)
        return inside, self.face_px[k]

    def _region_pixels(self, k: int, faces_bool: np.ndarray) -> np.ndarray:
        fid = self.views[k].face_id
        m = fid >= 0
        out = np.zeros(fid.shape, bool)
        out[m] = faces_bool[fid[m]]
        return out

    def _ask(self, k: int, region: np.ndarray, n_points: int = 4, negative: np.ndarray | None = None,
             known: np.ndarray | None = None):
        """Pergunta à IA pela região (pixels) e devolve a máscara que melhor bate com ela."""
        er = _erode(region, max(2, int(np.sqrt(region.sum()) * 0.08)))
        ys, xs = np.nonzero(er)
        pts = _spread_points(ys, xs, n_points)
        labels = [1] * len(pts)
        if negative is not None and negative.sum() >= MIN_PIXELS:
            ern = _erode(negative, max(2, int(np.sqrt(negative.sum()) * 0.08)))
            ny, nx = np.nonzero(ern)
            neg = _spread_points(ny, nx, 3)
            pts = np.vstack([pts, neg])
            labels += [0] * len(neg)
        masks, _, _ = self.sam.masks(self.emb[k], pts, labels)
        fg = self.views[k].face_id >= 0
        # só conta onde já se sabe a resposta: a IA pode avançar sobre o que ainda não foi visto
        known = fg if known is None else known
        best, best_iou = None, -1.0
        for m in masks:
            m = m & fg
            inter = (m & region).sum()
            union = ((m | region) & known).sum()
            iou = inter / union if union else 0.0
            if iou > best_iou:
                best, best_iou = m, iou
        return best, best_iou

    # ------------------------------------------------------------ clique-semente
    def select(self, face: int, cycle: bool = True, view_dir=None) -> np.ndarray:
        """Faces da parte clicada. Clicar de novo na mesma região troca o tamanho.

        ``view_dir``: para onde a câmera da tela olha. A IA usa a foto mais parecida com o que
        a pessoa está vendo (de frente, a calça aparece inteira; de lado, só uma perna)."""
        level = 0
        if cycle and self._last is not None and self._last[2][face]:
            level = self._last[1] + 1
        centers = self.mesh.triangles_center
        p = centers[face]
        # fotos em que o ponto clicado aparece bem (e de frente), da melhor para a pior
        cands = []
        for k, v in enumerate(self.views):
            xy = v.project(p[None])[0]
            c, r = int(round(xy[0])), int(round(xy[1]))
            if not (0 <= c < v.size and 0 <= r < v.size):
                continue
            win = v.face_id[max(r - 3, 0):r + 4, max(c - 3, 0):c + 4].ravel()
            if face not in win:
                if not (win >= 0).any() or np.linalg.norm(centers[win[win >= 0]] - p, axis=1).min() > \
                        3 * np.sqrt(self.mesh.area_faces[face] + 1e-12):
                    continue
            n = self.mesh.face_normals[face]
            score = float(-(n @ v.direction))
            if score <= 0.15:
                continue
            if view_dir is not None:
                vd = np.asarray(view_dir, float)
                score = 1.0 + float(vd @ v.direction) / max(np.linalg.norm(vd), 1e-12) + 0.3 * score
            cands.append((score, k))
        options, best_k = [], None
        for _, k in sorted(cands, reverse=True)[:3]:
            v = self.views[k]
            masks, iou, _ = self.sam.masks(self.emb[k], v.project(p[None]), [1])
            fg = v.face_id >= 0
            for m in masks[1:]:  # as 3 respostas (menor, média, maior)
                m = m & fg
                if m.sum() < 20 or m.sum() > 0.6 * fg.sum():  # o boneco inteiro não é uma parte
                    continue
                if not any((m ^ o).sum() < 0.05 * m.sum() for o in options):
                    options.append(m)
            if options:  # vista de cima, por exemplo, só mostra "o boneco todo": tenta a próxima
                best_k = k
                break
        if not options:
            return np.zeros(0, np.int64)
        options.sort(key=lambda m: m.sum())
        # níveis: cada resposta da IA e, se a menor for de um lado só (uma perna, um sapato),
        # ela junto com a do outro lado (a calça inteira, o par de sapatos)
        levels = [(0, False)]
        cx = float(self.mesh.bounds[:, 0].mean())
        width = float(np.ptp(self.mesh.bounds[:, 0]))
        if abs(p[0] - cx) > 0.06 * width:
            levels.append((0, True))
        levels += [(i, False) for i in range(1, len(options))]
        level = level % len(levels)
        oi, mirror = levels[level]
        sel = self._spread_mask(best_k, options[oi], face)
        if mirror:
            sel = sel | self._mirror(sel)
        self._last = (face, level, sel)
        return np.nonzero(sel)[0]

    def _mirror(self, sel: np.ndarray) -> np.ndarray:
        """Faces do outro lado do boneco (espelho esquerda/direita) que correspondem à seleção."""
        from scipy.spatial import cKDTree
        c = self.mesh.triangles_center
        idx = np.nonzero(sel)[0]
        if len(idx) == 0:
            return sel
        if len(idx) > 30000:
            idx = idx[np.linspace(0, len(idx) - 1, 30000).astype(np.int64)]
        cx = float(self.mesh.bounds[:, 0].mean())
        m = c[idx].copy()
        m[:, 0] = 2 * cx - m[:, 0]
        diag = float(np.linalg.norm(self.mesh.extents))
        d, _ = cKDTree(m).query(c, distance_upper_bound=0.015 * diag, workers=-1)
        out = np.isfinite(d)
        return out

    def _spread_mask(self, k0: int, mask0: np.ndarray, face: int) -> np.ndarray:
        """Leva a máscara de uma foto para as outras e decide face a face por votos."""
        inside, total = self._faces_in(k0, mask0)
        yes = np.zeros(self.nf)
        no = np.zeros(self.nf)
        seen = total > 0
        yes[seen] += 2 * inside[seen] / total[seen]
        no[seen] += 2 * (1 - inside[seen] / total[seen])
        d0 = self.views[k0].direction
        order = sorted((k for k in range(len(self.views)) if k != k0),
                       key=lambda k: -float(self.views[k].direction @ d0))
        from scipy.spatial import cKDTree
        centers = self.mesh.triangles_center
        diag = float(np.linalg.norm(self.mesh.extents))
        # região esperada em cada foto: faces visíveis ali que ficam bem perto (em 3D) do que a
        # IA marcou na foto principal. Assim o lado de trás da calça é achado pelo lado da frente,
        # sem ir crescendo de foto em foto (o que deixava a seleção vazar para o boneco todo).
        seed = yes > no
        idx = np.nonzero(seed)[0]
        if len(idx) > 20000:
            idx = idx[np.linspace(0, len(idx) - 1, 20000).astype(np.int64)]
        tree = cKDTree(centers[idx]) if len(idx) else None
        for k in order:
            if tree is None:
                break
            vis = np.nonzero(self.face_px[k] > 0)[0]
            dist, _ = tree.query(centers[vis], distance_upper_bound=NEAR * diag, workers=-1)
            near = np.zeros(self.nf, bool)
            near[vis[np.isfinite(dist)]] = True
            cur = seed
            region = self._region_pixels(k, near | cur)
            if region.sum() < MIN_PIXELS:
                continue
            m, iou = self._ask(k, region, negative=self._region_pixels(k, (no > yes) & ~near),
                               known=self._region_pixels(k, (yes + no) > 0))
            if DEBUG:
                print("  view", k, "region", int(region.sum()), "iou", round(float(iou), 2), "mask", 0 if m is None else int(m.sum()))
            if m is None or iou < SPREAD_IOU:
                continue
            ins, tot = self._faces_in(k, m)
            s = tot > 0
            frac = ins[s] / tot[s]
            w = min(1.0, float(iou) / 0.6)  # resposta que bate pouco com o esperado vale menos
            yes[s] += w * frac
            no[s] += w * (1 - frac)
        tot = yes + no
        r = np.divide(yes, tot, out=np.zeros(self.nf), where=tot > 0)
        lab = np.where(tot > 0, (r >= KEEP_RATIO).astype(np.int64), -1)
        lab = fill_labels(lab, self.adj)
        lab = _drop_islands(lab, self.adj, self.mesh.area_faces)
        sel = lab == 1
        sel[face] = True
        return _components_keep(sel, self.adj, [face])

    # ------------------------------------------------------------ ajuste das partes sugeridas
    def refine(self, seg: Segmentation) -> Segmentation:
        labels = seg.labels
        n_parts = len(seg.parts)
        score = np.zeros((n_parts, self.nf), np.float32)
        count = np.zeros((n_parts, self.nf), np.float32)
        for k, v in enumerate(self.views):
            for p in range(n_parts):
                part = labels == p
                region = self._region_pixels(k, part)
                if region.sum() < MIN_PIXELS:
                    continue
                m, iou = self._ask(k, region, negative=None)
                if m is None or iou < 0.6:
                    continue
                ins, tot = self._faces_in(k, m)
                s = tot > 0
                score[p, s] += ins[s] / tot[s]
                count[p, s] += 1
        frac = np.divide(score, count, out=np.zeros_like(score), where=count > 0)
        best = frac.argmax(axis=0)
        bval = frac.max(axis=0)
        cur = frac[np.clip(labels, 0, n_parts - 1), np.arange(self.nf)]
        # só muda quando as fotos concordam: a parte nova quase sempre pega a face e a
        # atual quase nunca (num trecho liso, sem borda visível, nada muda)
        asked = count[np.clip(labels, 0, n_parts - 1), np.arange(self.nf)] >= 2
        bcount = count[best, np.arange(self.nf)]
        change = (labels >= 0) & asked & (bcount >= 2) & (best != labels) & (bval >= 0.75) & (cur <= 0.35)
        new = labels.copy()
        new[change] = best[change]
        # pedacinhos soltos voltam para a vizinha
        new = _drop_islands(new, self.adj, self.mesh.area_faces)
        out = seg.copy()
        out.labels = new.astype(labels.dtype)
        moved = int(change.sum())
        if moved:
            out.notes.append("As bordas das partes foram ajustadas pela IA ao que aparece no modelo.")
        return out


def _drop_islands(labels: np.ndarray, adj: np.ndarray, area: np.ndarray, keep_ratio: float = 0.1) -> np.ndarray:
    """Para cada parte, só o maior pedaço (e os grandes) ficam; o resto vira da vizinha."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n = len(labels)
    same = labels[adj[:, 0]] == labels[adj[:, 1]]
    e = adj[same]
    g = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n))
    nc, comp = connected_components(g, directed=False)
    carea = np.bincount(comp, weights=area, minlength=nc)
    clabel = np.zeros(nc, np.int64)
    clabel[comp] = labels
    out = labels.copy()
    for lab in np.unique(labels[labels >= 0]):
        cs = np.nonzero(clabel == lab)[0]
        if len(cs) <= 1:
            continue
        big = carea[cs].max()
        small = cs[carea[cs] < keep_ratio * big]
        out[np.isin(comp, small)] = -1
    return fill_labels(out, adj)


# ---------------------------------------------------------------- primeira sugestão feita pela IA
# Peças como o Fernando monta seus bonecos: cabeça (com cabelo), corpo (com os braços e o que
# eles seguram), pernas (calça e sapatos juntos) e base. Braços separados ficam para o Clique IA.
GROUPS = {"Braço direito": "Corpo", "Braço esquerdo": "Corpo",
          "Perna direita": "Pernas", "Perna esquerda": "Pernas"}


def group_parts(geo: Segmentation) -> Segmentation:
    """Junta braços ao corpo e as duas pernas numa peça só (as faces não mudam de lugar)."""
    from .labels import NAME_COLORS, PartLabel
    names = [GROUPS.get(p.name, p.name) for p in geo.parts]
    order: list[str] = []
    for nm in names:
        if nm not in order:
            order.append(nm)
    remap = np.array([order.index(nm) for nm in names] + [-1], np.int64)
    labels = remap[np.where(geo.labels >= 0, geo.labels, len(names))].astype(geo.labels.dtype)
    out = Segmentation(labels, [], list(geo.hints), [])
    old = {p.name: p.color for p in geo.parts}
    for nm in order:
        out.parts.append(PartLabel(nm, NAME_COLORS.get(nm) or old.get(nm) or (0.6, 0.6, 0.6)))
    if "Pernas" in order:
        out.parts[order.index("Pernas")].color = NAME_COLORS["Perna esquerda"]
    out.notes = [n for n in geo.notes if not n.startswith(("Braço", "As pernas"))]
    return out


def ai_suggest(ai: "AiViews", geo: Segmentation) -> Segmentation:
    """Primeira sugestão: peças agrupadas pela geometria e bordas ajustadas pela IA."""
    seg = ai.refine(group_parts(geo))
    seg.notes.insert(0, "A IA conferiu as bordas olhando o modelo de 11 ângulos. Para separar mais "
                        "(um braço, o cabelo, um objeto), use o Clique IA com uma cor nova.")
    seg.notes = [n for n in seg.notes if not n.startswith("As bordas das partes foram")]
    return seg
