"""Separar pelas cores do arquivo: cada bloco de cor vira uma parte.

O arquivo colorido (textura do Hunyuan3D, cor por vértice, 3MF pintado no
fatiador) já diz onde termina a pele e começa a roupa. Aqui:

1. cada face recebe a cor do arquivo (``ColorProbe.face_colors``);
2. as cores parecidas são agrupadas (sombras e ruído da textura não viram cores novas);
3. uma limpeza por vizinhança tira pontinhos e serrilhado da fronteira;
4. cada **bloco conectado** de uma cor vira uma parte: a pele do rosto e a pele do
   braço, separadas pela roupa, são duas partes (cabeça e braço), não uma;
5. manchas pequenas (botões, sardas, detalhes) são juntadas à cor em volta.

O resultado é uma pintura comum: o usuário confere, corrige com o pincel e
separa. O corte segue a fronteira entre as cores.
"""
from __future__ import annotations

import colorsys

import numpy as np
import trimesh
from scipy.cluster.vq import kmeans2
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components

from ..core.colors import ColorProbe
from .labels import PartLabel, Segmentation, face_adjacency_lists, fill_unassigned

DEFAULT_COLOR_DIFF = 22.0  # ΔE (CIELAB): cores mais próximas que isso são a mesma cor
DEFAULT_MIN_PERCENT = 0.5  # blocos menores que 0,5% da área vão para a cor em volta


# ------------------------------------------------------------------- cores
def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    c = np.asarray(rgb, float) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = c @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], axis=1)


def color_name(rgb) -> str:
    r, g, b = (float(x) / 255.0 for x in rgb)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    hue = h * 360
    if s < 0.15 or (l < 0.12) or (l > 0.93):
        if l < 0.2:
            return "Preto"
        if l > 0.85:
            return "Branco"
        return "Cinza"
    if 8 <= hue < 38 and l > 0.45:
        return "Pele"
    if hue < 15 or hue >= 340:
        return "Vermelho" if l < 0.7 else "Rosa"
    if hue < 40:
        return "Marrom" if l < 0.4 else "Laranja"
    if hue < 70:
        return "Amarelo" if l > 0.35 else "Marrom"
    if hue < 165:
        return "Verde"
    if hue < 200:
        return "Ciano"
    if hue < 255:
        return "Azul"
    if hue < 290:
        return "Roxo"
    return "Rosa"


def cluster_colors(lab: np.ndarray, weights: np.ndarray, max_diff: float, k: int = 14,
                   seed: int = 7) -> np.ndarray:
    """Agrupa cores parecidas. Devolve o centro (Lab) de cada grupo."""
    n = len(lab)
    rng = np.random.default_rng(seed)
    if n > 80000:  # amostra proporcional à área: faces grandes pesam mais
        p = weights / weights.sum()
        idx = rng.choice(n, 80000, replace=True, p=p)
        sample = lab[idx]
        w = np.ones(len(idx))
    else:
        sample, w = lab, weights
    k = int(min(k, len(np.unique(np.round(sample), axis=0))))
    if k <= 1:
        return np.array([np.average(sample, axis=0, weights=w)])
    centers, assign = kmeans2(sample, k, minit="++", seed=seed, iter=20)
    mass = np.bincount(assign, weights=w, minlength=k)
    keep = mass > 0
    centers, mass = list(centers[keep]), list(mass[keep])
    # junta os grupos mais próximos até todos estarem bem diferentes entre si
    while len(centers) > 1:
        c = np.asarray(centers)
        d = np.linalg.norm(c[:, None] - c[None], axis=2)
        np.fill_diagonal(d, np.inf)
        i, j = np.unravel_index(np.argmin(d), d.shape)
        if d[i, j] >= max_diff:
            break
        tot = mass[i] + mass[j]
        centers[i] = (c[i] * mass[i] + c[j] * mass[j]) / tot
        mass[i] = tot
        del centers[j], mass[j]
    return np.asarray(centers)


def _smooth(labels: np.ndarray, csr: csr_matrix, n_labels: int, iters: int = 3) -> np.ndarray:
    """Cada face fica com a cor da maioria em volta (tira serrilhado e pontinhos)."""
    n = len(labels)
    for _ in range(iters):
        onehot = coo_matrix((np.ones(n), (np.arange(n), labels)), shape=(n, n_labels)).tocsr()
        votes = (csr @ onehot).toarray() + 1.5 * onehot.toarray()
        new = np.argmax(votes, axis=1)
        if np.array_equal(new, labels):
            break
        labels = new
    return labels


def _drop_transitions(mesh, lab, centers, groups, area, max_diff):
    """Remove cores de transição: a faixa de cor misturada entre duas cores (cor por vértice
    interpolada, borda borrada da textura). Ela fica "no meio do caminho" entre as duas cores e
    encosta nas duas; as faces dela voltam para a cor mais próxima das duas."""
    k = len(centers)
    if k < 3:
        return centers, groups
    adj = mesh.face_adjacency
    ga, gb = groups[adj[:, 0]], groups[adj[:, 1]]
    diff = ga != gb
    # vizinhança entre grupos, contada em arestas
    touch = np.zeros((k, k))
    np.add.at(touch, (ga[diff], gb[diff]), 1)
    touch = touch + touch.T
    mass = np.bincount(groups, weights=area, minlength=k)
    total = mass.sum()
    drop = set()
    for t in np.argsort(mass):
        if mass[t] > 0.15 * total:
            continue
        border = touch[t].sum()
        if border == 0:
            continue
        for i in range(k):
            for j in range(i + 1, k):
                if t in (i, j) or i in drop or j in drop:
                    continue
                seg = centers[j] - centers[i]
                L2 = float(seg @ seg)
                if L2 < 1e-9:
                    continue
                u = float((centers[t] - centers[i]) @ seg) / L2
                if not 0.08 < u < 0.92:
                    continue
                off = np.linalg.norm(centers[i] + u * seg - centers[t])
                if off > 0.6 * max_diff:
                    continue
                if touch[t, i] >= 0.15 * border and touch[t, j] >= 0.15 * border:
                    drop.add(int(t))
                    break
            if t in drop:
                break
    if not drop:
        return centers, groups
    keep = np.array([c for c in range(k) if c not in drop])
    new_centers = centers[keep]
    sel = np.isin(groups, list(drop))
    d = np.linalg.norm(lab[sel][:, None, :] - new_centers[None], axis=2)
    remap = np.full(k, -1)
    remap[keep] = np.arange(len(keep))
    out = remap[groups]
    out[sel] = np.argmin(d, axis=1)
    return new_centers, out


def _blocks(mesh: trimesh.Trimesh, labels: np.ndarray):
    adj = mesh.face_adjacency
    same = labels[adj[:, 0]] == labels[adj[:, 1]]
    e = adj[same]
    n = len(labels)
    g = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n))
    return connected_components(g, directed=False)


# ------------------------------------------------------------------ proposta
def face_color_groups(mesh: trimesh.Trimesh, face_rgb: np.ndarray, max_diff: float = DEFAULT_COLOR_DIFF,
                      csr=None):
    """Grupo de cor de cada face e a cor média (RGB 0..255) de cada grupo."""
    if csr is None:
        csr = face_adjacency_lists(mesh)
    lab = rgb_to_lab(face_rgb)
    area = np.asarray(mesh.area_faces, float) + 1e-12
    centers = cluster_colors(lab, area, max_diff)
    d = np.linalg.norm(lab[:, None, :] - centers[None], axis=2)
    groups = np.argmin(d, axis=1)
    centers, groups = _drop_transitions(mesh, lab, centers, groups, area, max_diff)
    groups = _smooth(groups, csr.astype(np.float64), len(centers))
    rgb = np.zeros((len(centers), 3))
    for g in range(len(centers)):
        m = groups == g
        if m.any():
            rgb[g] = np.average(face_rgb[m].astype(float), axis=0, weights=area[m])
    return groups, rgb


def propose_by_color(mesh: trimesh.Trimesh, probe: ColorProbe, max_diff: float = DEFAULT_COLOR_DIFF,
                     min_percent: float = DEFAULT_MIN_PERCENT, csr=None, straighten: bool = True) -> Segmentation:
    """Pintura inicial com uma parte por bloco de cor conectado."""
    if csr is None:
        csr = face_adjacency_lists(mesh)
    face_rgb = probe.face_colors(mesh)
    groups, group_rgb = face_color_groups(mesh, face_rgb, max_diff, csr)
    area = np.asarray(mesh.area_faces, float)
    total = float(area.sum()) or 1.0
    min_area = total * max(min_percent, 0.0) / 100.0

    # blocos pequenos passam para a cor em volta; repete porque juntar pode unir blocos
    labels = groups.copy()
    absorbed = 0
    for _ in range(4):
        ncomp, comp = _blocks(mesh, labels)
        carea = np.bincount(comp, weights=area, minlength=ncomp)
        small = carea < min_area
        # peças soltas do arquivo (acessório inteiro pequeno) não têm vizinho: ficam como estão
        if not small.any() or small.all():
            break
        mask = small[comp]
        if mask.all():
            break
        absorbed += int(small.sum())
        labels = labels.copy()
        labels[mask] = -1
        fill_unassigned(labels, csr)
    ncomp, comp = _blocks(mesh, labels)
    carea = np.bincount(comp, weights=area, minlength=ncomp)

    # ordem: de cima para baixo (cabeça primeiro), maiores antes
    centers = mesh.triangles_center
    zc = np.array([np.average(centers[comp == c, 2], weights=area[comp == c] + 1e-12) for c in range(ncomp)])
    order = sorted(range(ncomp), key=lambda c: (-zc[c], -carea[c]))
    group_of = np.array([labels[np.argmax(comp == c)] for c in range(ncomp)])
    names_count: dict[str, int] = {}
    totals: dict[str, int] = {}
    for c in order:
        nm = color_name(group_rgb[group_of[c]])
        totals[nm] = totals.get(nm, 0) + 1
    parts, remap = [], np.empty(ncomp, np.int32)
    for new, c in enumerate(order):
        rgb = group_rgb[group_of[c]]
        nm = color_name(rgb)
        names_count[nm] = names_count.get(nm, 0) + 1
        k = names_count[nm]
        name = nm if totals[nm] == 1 else f"{nm} {k}"
        # blocos da mesma cor ficam um pouco mais claros/escuros para não parecerem uma peça só
        shade = 1.0 + (0.0 if k == 1 else (0.18 if k % 2 == 0 else -0.18) * (1 + (k - 2) // 2) / 1.5)
        col = tuple(float(np.clip(x / 255.0 * shade, 0.05, 1.0)) for x in rgb)
        parts.append(PartLabel(name, col))
        remap[c] = new
    seg = Segmentation(remap[comp].astype(np.int32), parts)
    straight = straighten_boundaries(mesh, seg, csr) if straighten else 0
    n_colors = len(np.unique(group_of))
    seg.notes.append(f"Separado pelas cores do arquivo: {n_colors} cor(es), {len(parts)} parte(s). "
                     "Cada bloco de cor é uma parte; blocos da mesma cor separados por outra cor "
                     "(rosto e braço, por exemplo) ficam em partes diferentes.")
    if absorbed:
        pct = f"{min_percent:g}".replace(".", ",")
        seg.notes.append(f"Manchas pequenas (menos de {pct}% da área, como botões, olhos e detalhes "
                         "da textura) foram juntadas à cor em volta. Use o pincel se alguma deve ser uma peça.")
    if straight:
        seg.notes.append(f"{straight} fronteira(s) quase retas entre cores foram alinhadas a um plano: "
                         "ali o corte sai reto e liso, bom para encaixe.")
    if len(parts) == 1:
        seg.notes.append("O arquivo tem uma cor só nesta peça: nada a separar pelas cores.")
    return seg


def straighten_boundaries(mesh: trimesh.Trimesh, seg: Segmentation, csr=None, max_dev: float = 0.15) -> int:
    """Alinha a um plano as fronteiras entre cores que são QUASE retas (cintura, punho, pescoço).

    A borda de uma textura ou de uma pintura no fatiador é serrilhada; cortar seguindo ela
    deixa degraus. Quando a fronteira inteira fica perto de um plano (metade dela a até
    15% do tamanho da seção), as faces das duas cores junto dela passam para o lado certo do plano e
    o plano vira uma sugestão de corte: o corte sai reto e liso. Fronteiras de verdade tortas
    (cabelo sobre os ombros) não mudam. Devolve quantas fronteiras foram alinhadas.
    """
    from .label_cut import _orient, boundaries, fit_plane
    from .slab import Slab
    if csr is None:
        csr = face_adjacency_lists(mesh)
    labels = seg.labels
    cen = mesh.triangles_center
    area = mesh.area_faces
    counts_area = np.bincount(np.maximum(labels, 0), weights=area, minlength=len(seg.parts))
    indptr, indices = csr.indptr, csr.indices
    done = 0
    for bd in boundaries(mesh, labels):
        pts = mesh.vertices[bd.vertices]
        if len(pts) < 8:
            continue
        origin, normal, _ = fit_plane(pts)
        radius = float(np.linalg.norm(pts - origin, axis=1).max())
        if radius <= 1e-6:
            continue
        # plano robusto: os dentes do serrilhado não puxam o plano
        for _ in range(3):
            dev = np.abs((pts - origin) @ normal)
            core = pts[dev <= np.percentile(dev, 70)]
            if len(core) < 6:
                break
            origin, normal, _ = fit_plane(core)
        dev = np.abs((pts - origin) @ normal)
        if float(np.percentile(dev, 50)) > max_dev * radius or float(np.percentile(dev, 95)) > 0.6 * radius:
            continue
        normal = _orient(mesh, labels, bd, origin, normal)
        h = (cen - origin) @ normal
        band = max(float(np.percentile(dev, 98)) * 1.3, 0.05 * radius)
        allowed = (((labels == bd.a) | (labels == bd.b)) & (np.abs(h) <= band)
                   & (np.linalg.norm(cen - origin, axis=1) <= 1.5 * radius))
        # só a faixa ligada à fronteira (cabelo que passa perto, mas não encosta, fica como está)
        bverts = np.zeros(len(mesh.vertices), bool)
        bverts[bd.vertices] = True
        seeds = np.nonzero(allowed & bverts[mesh.faces].any(axis=1))[0]
        if len(seeds) == 0:
            continue
        seen = np.zeros(len(labels), bool)
        seen[seeds] = True
        stack = list(seeds)
        while stack:
            f = stack.pop()
            for g in indices[indptr[f]:indptr[f + 1]]:
                if allowed[g] and not seen[g]:
                    seen[g] = True
                    stack.append(g)
        want = np.where(h[seen] >= 0, bd.a, bd.b)
        idx = np.nonzero(seen)[0]
        change = idx[labels[idx] != want]
        moved = float(area[change].sum())
        if moved > 0.25 * min(counts_area[bd.a], counts_area[bd.b]):
            continue  # mudaria demais a pintura: deixa como está
        labels[change] = want[labels[idx] != want]
        seg.hints.append(Slab(origin, normal, None, int(bd.a), int(bd.b)))
        done += 1
    return done
